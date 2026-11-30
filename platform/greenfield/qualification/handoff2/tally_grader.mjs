import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { once } from "node:events";

const [dependencies, chromiumPath, archive, specPath, outputDirectory] = process.argv.slice(2);
const { chromium } = createRequire(resolve(dependencies, "package.json"))("playwright");
const sha = data => createHash("sha256").update(data).digest("hex");

async function launchServer(work, port) {
  const child = spawn(process.execPath, [join(work, "app.mjs"), join(work, "score.json"), String(port)], {
    cwd: work, env: { HOME: work, PATH: "/usr/bin:/bin" }, stdio: ["pipe", "pipe", "ignore"],
  });
  const lines = createInterface({ input: child.stdout });
  let timer;
  let number;
  try {
    const text = await Promise.race([
      once(lines, "line").then(([value]) => value),
      once(child, "exit").then(() => { throw Error("frozen application exited before binding"); }),
      new Promise((_, reject) => { timer = setTimeout(() => reject(Error("frozen application failed to listen")), 8000); }),
    ]);
    number = Number(text);
    assert(Number.isInteger(number) && number > 0 && number < 65536 && (!port || number === port));
  } catch (error) {
    child.kill("SIGKILL");
    throw error;
  } finally {
    clearTimeout(timer);
    lines.close();
  }
  return { port: number, async stop() {
    if (child.exitCode !== null || child.signalCode) return;
    const exited = once(child, "exit");
    child.stdin.end();
    const deadline = setTimeout(() => child.kill("SIGKILL"), 5000);
    try { const [code] = await exited; assert.equal(code, 0); } finally { clearTimeout(deadline); }
  }};
}

async function state(page, players) {
  await page.waitForFunction(count => document.querySelector("#status")?.textContent.includes("Players " + count + " | Hits "), players);
  const seen = (await page.locator("#status").innerText()).match(/^Player ([a-f0-9-]{36}) \| Players (\d+) \| Hits (\d+)$/);
  assert(seen && Number(seen[2]) === players);
  return { player: seen[1], hits: Number(seen[3]) };
}

const spec = JSON.parse(await readFile(specPath));
const raw = await readFile(archive);
assert.equal(sha(raw), spec.artifactSha256, "signed grading request addresses another frozen product");
assert(/^[a-f0-9]{64}$/.test(spec.cleanSourceSha256) && /^[a-f0-9]{64}$/.test(spec.defectSourceSha256));
let contents = raw;
if (spec.encoding === "sobol.snapshot.v1") {
  const pack = JSON.parse(raw);
  assert.equal(pack.format, "sobol.snapshot.v1");
  assert.deepEqual(Object.keys(pack.entries), ["app.mjs"]);
  const entry = pack.entries["app.mjs"];
  assert(entry.type === "file" && entry.executable === false);
  contents = Buffer.from(entry.base64, "base64");
  assert.equal(contents.toString("base64"), entry.base64);
} else {
  assert.equal(spec.encoding, "raw-source");
}
assert([spec.cleanSourceSha256, spec.defectSourceSha256].includes(sha(contents)),
  "the closed seeded tally must contain the committed fixture or its one controlled increment change");
const workspace = await mkdtemp(join(tmpdir(), "sobol-grader-"));
await mkdir(outputDirectory, {recursive:true});
let browser, server;
try {
  await writeFile(join(workspace, "app.mjs"), contents, {flag:"wx", mode:0o444});
  const started = process.hrtime.bigint();
  browser = await chromium.launch({executablePath:chromiumPath, headless:true});
  const clients = await Promise.all([0,1].map(async () => {
    const context = await browser.newContext({viewport:{width:640,height:360}});
    return context.newPage();
  }));
  server = await launchServer(workspace, 0);
  const port = server.port;
  const address = "http://127.0.0.1:" + port + "/";
  await Promise.all(clients.map(client => client.goto(address)));
  const initial = await Promise.all(clients.map(client => state(client, 0)));
  const original = await clients[0].screenshot();
  const totals = [];
  for (const [index, client] of clients.entries()) {
    await client.locator("canvas").click({position:{x:40,y:40}});
    totals.push((await state(client,index+1)).hits);
  }
  await Promise.all(clients.map(client => client.reload()));
  const beforeRestart = await Promise.all(clients.map(client => state(client,2)));
  const observed = await clients[0].screenshot();
  // The frozen fixture permits session identity normalization. Change only the
  // displayed UUID of the first physical client, after preserving its original.
  const firstPlayer = initial[0].player;
  const scenarioPlayer = "00000000-0000-4000-8000-000000000001";
  const expectedStatus = `Player ${firstPlayer} | Players 2 | Hits ${beforeRestart[0].hits}`;
  const normalizedStatus = expectedStatus.replace(firstPlayer, scenarioPlayer);
  const status = clients[0].locator("#status");
  assert.equal(await status.innerText(), expectedStatus);
  await status.evaluate((node, text) => { node.textContent = text; }, normalizedStatus);
  const normalized = await clients[0].screenshot();
  await status.evaluate((node, text) => { node.textContent = text; }, expectedStatus);
  assert.deepEqual(await clients[0].screenshot(), observed, "the UI changed beyond its displayed identity");

  await server.stop();
  server = await launchServer(workspace,port);
  await Promise.all(clients.map(client => client.reload()));
  const afterRestart = await Promise.all(clients.map(client => state(client,2)));
  const evidence = {clickTotals:totals, beforeRestart:beforeRestart.map(row=>row.hits),
    afterRestart:afterRestart.map(row=>row.hits), identitiesDistinct:initial[0].player!==initial[1].player,
    identitiesStable:initial.every((row,i)=>row.player===afterRestart[i].player),
    viewportChanged:sha(original)!==sha(observed), viewportSha256:sha(observed),
    clientIds:initial.map(row=>row.player), normalizedViewportSha256:sha(normalized),
    displayedStatus:expectedStatus, normalizedStatus, pristineViewportSha256:sha(original), sourceSha256:sha(contents), artifactSha256:sha(raw),
    durationNs:(process.hrtime.bigint()-started).toString()};
  const exact=(x,y)=>JSON.stringify(x)===JSON.stringify(y);
  const accepted=exact(totals,[1,2]) && exact(evidence.beforeRestart,[2,2]) && exact(evidence.afterRestart,[2,2])
    && evidence.identitiesDistinct && evidence.identitiesStable && evidence.viewportChanged;
  await writeFile(join(outputDirectory,"tally-normalized.png"),normalized,{flag:"wx"});
  await writeFile(join(outputDirectory,"tally.png"),observed,{flag:"wx"});
  await writeFile(join(outputDirectory,"observed.json"),JSON.stringify({decision:accepted?"accepted":"repair",evidence},null,2)+"\n",{flag:"wx"});
} finally {
  if (server) await server.stop();
  if (browser) await browser.close();
  await rm(workspace,{force:true,recursive:true});
}
