import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { isDeepStrictEqual } from "node:util";

const [dependencies, executablePath] = process.argv.slice(2);
const { chromium } = createRequire(resolve(dependencies, "package.json"))("playwright");
const { origin, bootstrap, scenarioId, stepId, operation, kind, payload, expectedError } =
  JSON.parse(readFileSync(0, "utf8"));
assert.equal(new URL(origin).hostname, "127.0.0.1");
assert.equal(new URL(origin).protocol, "http:");
let phase = "browser-pairing";
const browser = await chromium.launch({executablePath,headless:true});
try {
  const context = await browser.newContext({viewport:{width:1440,height:900}});
  const session = await context.request.post(origin+"/api/auth/browser-session", {
    data:{credential:bootstrap},maxRedirects:0,
  });
  assert.equal(session.status(),200);
  assert.equal((await session.json()).authenticated,true);
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  const button = (container, name) => container.getByRole("button",{name,exact:true});
  const physical = {staged:false,confirmed:false,visibleReceipt:false};
  let match;
  const pending = new Map();
  page.on("websocket", socket => {
    const outgoing = new Map();
    function frames(packet) {
      try {
        const parsed = JSON.parse(String(packet.payload));
        return Array.isArray(parsed) ? parsed : [parsed];
      } catch { return []; }
    }
    socket.on("framesent", event => {
      for (const msg of frames(event)) {
        if (msg._tag !== "Request" || msg.tag !== "sobol.office"+kind || msg.payload?.operation !== operation) continue;
        const wanted = kind === "Query" ? payload : {...payload,requestId:physical.uiRequestId};
        if (!isDeepStrictEqual(msg.payload.input,wanted)) continue;
        outgoing.set(msg.id,scenarioId==="E2E-02" && stepId==="S15" && operation==="branches.list"
          ? {id:msg.id,tag:msg.tag,operation:msg.payload.operation,input:msg.payload.input} : true);
      }
    });
    socket.on("framereceived", event => {
      for (const msg of frames(event)) {
        if (msg._tag !== "Exit" || !outgoing.has(msg.requestId)) continue;
        const sent=outgoing.get(msg.requestId);
        if (sent!==true) physical.wireExchange={request:sent,response:{requestId:msg.requestId,exitTag:msg.exit._tag}};
        outgoing.delete(msg.requestId);
        if (match) match(msg.exit);
        else pending.set("matching",msg.exit);
      }
    });
  });
  async function observe(action) {
    const response = new Promise((resolve,reject) => {
      const timeout=setTimeout(()=>reject(Error("missing matching physical response")),15000);
      match = exit => {clearTimeout(timeout);resolve(exit);};
      if (pending.has("matching")) match(pending.get("matching"));
    });
    const [exit] = await Promise.all([response,action()]);
    if (exit._tag === "Success") return exit.value;
    if (!expectedError) throw Error("physical product rejected the request");
    const errors=[];
    function collect(value) {
      if (!value || typeof value !== "object") return;
      if (typeof value.code === "string") errors.push(value.code);
      for (const child of Object.values(value)) collect(child);
    }
    collect(exit.cause);
    const code=errors.find(v=>v===expectedError);
    assert(code,"physical response lacked the required typed error");
    return {error:{code},errorSurface:"office-protocol"};
  }
  async function openBoard(scope,{cut,view="table"}={}) {
    phase="open-office";
    const url=new URL(scope?"/office/"+encodeURIComponent(scope.organizationId):"/office",origin);
    if (scope) {
      url.searchParams.set("branch",scope.branchId);
      if (scope.rootId) url.searchParams.set("root",scope.rootId);
      url.searchParams.set("view",view);
    }
    if (cut!==undefined) url.searchParams.set("cut",String(cut));
    await page.goto(url.href);
    if (scope?.extent==="self") {
      const extent=page.getByLabel("Охват области",{exact:true});
      await extent.selectOption("self");
      await page.waitForURL(location=>location.searchParams.get("extent")==="self");
      assert.equal(await extent.inputValue(),"self");
    }
  }
  async function stage(container=page) {
    phase="stage-"+operation;
    await button(container,"Проверить команду").click();
    const confirmation = container.locator("section.so-confirm");
    phase="staged-heading-"+operation;
    await confirmation.getByRole("heading",{name:operation,exact:true}).waitFor();
    const scope=payload.scope;
    const visibleScope=scope?[scope.organizationId,scope.branchId,scope.rootId??"Вся организация",scope.extent].join(" / "):"Новая организация";
    phase="staged-scope-"+operation;
    const details=confirmation.getByText("Реквизиты команды",{exact:true});
    await details.click();
    await confirmation.getByText(visibleScope,{exact:true}).waitFor();
    phase="staged-expectation-"+operation;
    const expected=await confirmation.getByText(/^Ожидаемое состояние ·/).innerText();
    assert.deepEqual(JSON.parse(expected.replace(/^Ожидаемое состояние · /,"")),payload.expected);
    await details.click();
    phase="staged-arguments-"+operation;
    await confirmation.getByText("Параметры",{exact:true}).click();
    assert.deepEqual(JSON.parse(await confirmation.locator("pre").innerText()),payload.args);
    physical.uiRequestId=(await confirmation.locator("code").innerText()).trim();
    assert.match(physical.uiRequestId,/^[0-9a-f-]{36}$/);
    physical.staged=true;
    phase="confirm-"+operation;
    const result=await observe(()=>button(confirmation,"Подтвердить").click());
    physical.confirmed=true;
    if (result.requestId) {
      assert.equal(result.requestId,physical.uiRequestId);
      const receipt=page.getByRole("status",{name:"Квитанция"}).filter({hasText:result.requestId}).first();
      await receipt.waitFor();
      const rendered=await receipt.locator("dl").innerText();
      assert(rendered.includes(result.intentDigest)&&rendered.includes(result.operationId));
      assert(Buffer.byteLength(rendered)<=4096);
      physical.visibleReceipt=true;
      physical.renderedReceipt=rendered;
      physical.renderedSha256=createHash("sha256").update(rendered).digest("hex");
    } else {
      assert(expectedError);
      await page.getByRole("alert").filter({hasText:expectedError}).first().waitFor();
      physical.visibleRefusal=true;
    }
    return result;
  }
  const input={page,browser,context,origin,scenarioId,stepId,operation,payload,physical,openBoard,stage,observeQuery:observe};
  let result;
  if (operation==="checkpoint.create") {
    await openBoard(payload.scope,{cut:payload.args.fromReadPoint.commitSeq});
    await button(page,"Ветви").click();
    await button(page,"Создать точку выбранного среза").click();
    await page.getByLabel("label",{exact:true}).fill(payload.args.label);
    result=await stage();
  } else if (["scope.pause","scope.resume"].includes(operation)) {
    await openBoard(payload.scope);
    await button(page,"Управление").click();
    await page.getByLabel("Операция",{exact:true}).selectOption(operation);
    await page.getByLabel("Причина",{exact:true}).fill(payload.args.reason);
    result=await stage();
  } else {
    const handler = scenarioId==="E2E-01"
      ? (await import("./scenario_office_repair.mjs")).repairOfficeCommand
      : scenarioId==="E2E-03"
        ? (await import("./scenario_office_transfer.mjs")).transferOfficeCommand
        : (await import("./scenario_office_experiment.mjs")).experimentOfficeCommand;
    result=await handler(input);
  }
  process.stdout.write(JSON.stringify({physical,result})+"\n");
} catch {
  console.error("OFFICE_STAGE "+phase);
  process.exitCode=1;
} finally {
  await browser.close();
}
