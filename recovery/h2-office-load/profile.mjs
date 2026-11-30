import assert from "node:assert/strict";
import {randomUUID} from "node:crypto";
import {readFileSync, writeFileSync} from "node:fs";
import {createRequire} from "node:module";
import {join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {pathToFileURL} from "node:url";

const [sourceRoot, driverRoot, chrome, output, source, generation, tree] = process.argv.slice(2);
const {seedOffice} = await import(pathToFileURL(join(sourceRoot, "office_browser_profile.mjs")));
const {chromium} = createRequire(join(driverRoot, "package.json"))("playwright");
const {origin, bootstrap} = JSON.parse(readFileSync(0, "utf8"));
assert.equal(new URL(origin).hostname, "127.0.0.1");
const session = await fetch(origin + "/api/auth/browser-session", {
  method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify({credential: bootstrap}),
});
assert.equal(session.status, 200);
const cookie = session.headers.getSetCookie().map(v => v.split(";")[0]).join("; ");
assert(cookie);
const address = new URL("/ws?orchestrationProtocol=2", origin);
address.protocol = "ws:";
async function connect() {
  const socket = new WebSocket(address, {headers: {Cookie: cookie, Origin: origin}});
  const pending = new Map(), frames = [];
  let sequence = 0, terminated = false;
  await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = () => reject(Error("handshake")); });
  function send(value) { socket.send(JSON.stringify(value)); }
  socket.onmessage = async ({data}) => {
    const raw = JSON.parse(typeof data === "string" ? data : await data.text());
    for (const frame of Array.isArray(raw) ? raw : [raw]) {
      if (frame._tag === "Chunk") {
        for (const item of frame.values) frames.push({kind: item.kind, head: item.deliveredThroughCommitSeq ?? item.headCommitSeq});
        send({_tag: "Ack", requestId: frame.requestId});
      }
      if (frame._tag === "Exit") {
        const id = String(frame.requestId), call = pending.get(id);
        if (!call) { if (frame.exit?._tag === "Failure") terminated = true; continue; }
        pending.delete(id); clearTimeout(call.timer);
        if (frame.exit?._tag === "Success") call.resolve(frame.exit.value);
        else call.reject(Error("native " + call.tag + " failed"));
      }
    }
  };
  function rpc(tag, payload) {
    const id = String(++sequence);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error("timeout " + tag)), 15000);
      pending.set(id, {resolve, reject, timer, tag}); send({_tag: "Request", id, tag, payload, headers: []});
    });
  }
  async function observe(scope, head) {
    send({_tag: "Request", id: String(++sequence), tag: "sobol.officeObserve", payload: {scope, afterCommitSeq: head}, headers: []});
    for (let i = 0; i < 120 && !frames.length && !terminated; i++) await delay(25);
    assert(frames.length && !terminated, "no authenticated stream frame");
  }
  return {rpc, observe, frames, close: () => socket.close()};
}
function stats(values) {
  const sorted = values.toSorted((a,b) => a-b);
  return Object.fromEntries([["samples", values.length], ...[0.5, 0.95, 0.99].map(q => ["p" + Math.round(100*q), sorted[Math.ceil(sorted.length*q)-1]])]);
}
const owner = await connect();
const nativeOnly = process.env.SOBOL_PROFILE_NATIVE_ONLY === "1";
const browser = nativeOnly ? null : await chromium.launch({headless: true, executablePath: chrome, args: ["--use-gl=angle","--use-angle=swiftshader","--enable-unsafe-swiftshader"]});
const result = {source, generation, tree, scope:"installed-native-controlled-subscriptions", seed:4387,
  nativeOnly, permanentIdentities:4, outputUnit:"milliseconds", phases:[]};
try {
  const fixture = await seedOffice(owner.rpc, null, 4);
  const scope = {...fixture.scope, rootId: fixture.advisor, extent:"self"};
  let expected = fixture.last, head = fixture.lastCommitSeq;
  async function write() {
    const requestId = randomUUID(), start = performance.now();
    const reply = await owner.rpc("sobol.officeCommand", {operation:"scope.pause", input:{scope, expected, requestId, args:{reason:"Qualification matched latency"}}});
    const latency = performance.now() - start;
    assert.equal(reply.status,"succeeded"); assert.equal(reply.requestId,requestId); head = reply.commitSeq;
    return {latency, reply};
  }
  const first = await write();
  const branches = await owner.rpc("sobol.officeQuery", {operation:"branches.list", input:{scope:fixture.scope, args:{}, readPoint:{mode:"live"}, page:{limit:200}}});
  const current = branches.data.items.find(v => v.id === scope.branchId);
  expected = {branchRevision:first.reply.branchRevision, activationGeneration:current.activationGeneration, policyRevision:current.policyRevision};
  assert.equal((await write()).reply.branchRevision, expected.branchRevision);
  for (const count of (nativeOnly ? [0,5,1,5,0] : [0,5,1,5,0,5,0])) {
    const name = ["headless-before","idle-native-sockets","one-native-stream","five-native-streams","headless-between","five-live-office-tabs","headless-after"][result.phases.length];
    const connections = [], pages = [];
    if (name === "five-live-office-tabs") {
      for (let k=0; k<count; k++) {
        const context = await browser.newContext({viewport:{width:1280,height:720}});
        const res = await context.request.post(origin + "/api/auth/browser-session", {data:{credential:bootstrap}});
        assert.equal(res.status(),200);
        const page = await context.newPage();
        if(k===4) await (await context.newCDPSession(page)).send("Emulation.setCPUThrottlingRate",{rate:6});
        const target = new URL("/office/"+encodeURIComponent(scope.organizationId),origin);
        target.searchParams.set("branch",scope.branchId); target.searchParams.set("root",scope.rootId); target.searchParams.set("view","table");
        await page.goto(target.href); await page.getByRole("table").first().waitFor(); pages.push({context,page});
      }
    } else {
      for (let k=0; k<count; k++) {
        const client = await connect(); connections.push(client);
        if (name.endsWith("stream") || name.endsWith("streams")) await client.observe(scope,head);
      }
    }
    for (let k=0; k<10; k++) await write();
    const values=[];
    for (let k=0; k<80; k++) values.push((await write()).latency);
    const active = connections.filter(c => c.frames.length);
    for(let i=0; i<120 && active.some(c=>!c.frames.some(f=>f.head>=head)); i++) await delay(25);
    assert(active.every(c=>c.frames.some(f=>f.head>=head)),"stream failed to deliver final commit");
    for (const {page} of pages) await page.waitForFunction(seq=>Number(document.querySelector('[data-testid="office-commit"]')?.textContent)>=seq,head,{timeout:10000});
    const measured={name,writer:stats(values),samples:values,streamFrames:active.map(c=>c.frames.length),domClientsAtFinalCommit:pages.length};
    result.phases.push(measured);writeFileSync(output,JSON.stringify(result,null,2)+"\n");console.log(name, JSON.stringify(measured.writer));
    for(const c of connections)c.close();
    await Promise.all(pages.map(p=>p.context.close()));
    await delay(400);
  }
} finally {owner.close();await browser?.close();}
