import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { dirname, resolve } from "node:path";
import { createInterface } from "node:readline";
import { stdin, stdout } from "node:process";

const [dependencies, executablePath, screenshotPath] = process.argv.slice(2);
const require = createRequire(resolve(dependencies, "package.json"));
const { chromium } = require("playwright");
const lines = createInterface({ input: stdin })[Symbol.asyncIterator]();
async function receive() {
  const { value, done } = await lines.next();
  assert(!done, "qualification host closed the browser protocol");
  return JSON.parse(value);
}

function send(data) {
  stdout.write(JSON.stringify(data) + "\n");
}

async function ownerRpc(page, tag, payload) {
  return page.evaluate(({ tag, payload }) => new Promise((resolve, reject) => {
    const url = new URL("/ws?orchestrationProtocol=2", location.href);
    url.protocol = "ws:";
    const socket = new WebSocket(url);
    const timer = setTimeout(() => { socket.close(); reject(new Error("native owner RPC timed out")); }, 12000);
    socket.onopen = () => socket.send(JSON.stringify({ _tag: "Request", id: "1", tag, payload, headers: [] }));
    socket.onerror = () => { clearTimeout(timer); reject(new Error("native owner websocket failed")); };
    socket.onmessage = async ({ data }) => {
      const parsed = JSON.parse(typeof data === "string" ? data : await data.text());
      const reply = (Array.isArray(parsed) ? parsed : [parsed]).find(r => r._tag === "Exit" && r.requestId === "1");
      if (!reply) return;
      clearTimeout(timer);
      socket.close();
      resolve(reply.exit);
    };
  }), { tag, payload });
}

const browser = await chromium.launch({
  executablePath, headless: true,
  args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
});
let phase = "browser-owner-pairing";
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const { origin, bootstrap, bootstrapOnly, restored, rpcOnly, visualDecision, historicalReplay, primaryOffice } = await receive();
  const session = await context.request.post(origin + "/api/auth/browser-session", {
    data: { credential: bootstrap }, maxRedirects: 0,
  });
  assert.equal(session.status(), 200, "native bootstrap could not open an owner browser session");
  assert.equal((await session.json()).authenticated, true);
  const page = await context.newPage();
  const button = (name) => page.getByRole("button", { name, exact: true });
  const click = (name) => button(name).click();
  const status = page.getByRole("status", { name: "Квитанция", exact: true });
  async function receipt() {
    await status.getByRole("heading", { name: "Квитанция · succeeded", exact: true }).waitFor();
    const fields = await status.locator("dt").evaluateAll((nodes) =>
      Object.fromEntries(nodes.map((node) => [node.textContent, node.nextElementSibling?.textContent])));
    assert.match(fields["Запрос"], /^[0-9a-f-]{36}$/i);
    assert(Number.isSafeInteger(Number(fields["Фиксация"])) && Number(fields["Фиксация"]) > 0);
    return { requestId: fields["Запрос"], operationId: fields["Операция"],
      commitSeq: Number(fields["Фиксация"]), digest: fields["Отпечаток"] };
  }
  if (primaryOffice) {
    const {observeOffice}=await import("./independent/office_primary.mjs");
    await observeOffice({browser,context,page,origin,bootstrap,outputDirectory:dirname(screenshotPath),ownerRpc});
    send({primaryOffice:true});
  } else if (historicalReplay) {
    phase = "historical-research-replay";
    await page.goto(origin + "/api/auth/session");
    const { captureHistoricalReplay } = await import("./office_historical_replay.mjs");
    const evidence=await captureHistoricalReplay({browser,context,origin,...historicalReplay,
      outputDirectory:dirname(screenshotPath)+"/historical-replay",
      onSelection:historicalReplay.reportSelection?selection=>send({historicalSelection:selection}):undefined,
      ownerRpc:async(tag,payload)=>{
        const exit=await ownerRpc(page,tag,payload);
        assert.equal(exit._tag,"Success");
        return exit.value;
      }});
    send({ replay:evidence });
  } else if (visualDecision) {
    phase = "independent-signed-transfer-view";
    const { captureOfficeDecision } = await import("./office_visual_decision.mjs");
    const evidence = await captureOfficeDecision({browser, context, origin, ...visualDecision,
                  outputDirectory:dirname(screenshotPath) + "/signed-transfer-views"});
    send({ visual:evidence });
  } else if (rpcOnly) {
    phase = "native-office-owner-read";
    await page.goto(origin + "/api/auth/session");
    send({ ready: true });
    for (;;) {
      const frame = await receive();
      if (frame.stop) break;
      const exit = await ownerRpc(page, frame.tag, frame.payload);
      send({ exit });
    }
  } else if (restored) {
    phase = "restored-fixed-cut-rendering";
    const url = new URL("/office/" + encodeURIComponent(restored.scope.organizationId), origin);
    url.searchParams.set("branch", restored.scope.branchId);
    url.searchParams.set("cut", String(restored.commitSeq));
    url.searchParams.set("view", "space");
    await page.goto(url.href);
    const scene = page.getByRole("region", { name: "Пространство Claw3D" });
    const canvas = scene.locator("canvas");
    await canvas.waitFor({ state: "visible" });
    await click("Повернуть вправо");
    const webgl = await canvas.evaluate(element => {
      const gl = element.getContext("webgl2");
      return gl && !gl.isContextLost() && gl.drawingBufferWidth > 0 && gl.drawingBufferHeight > 0
        ? {width:gl.drawingBufferWidth,height:gl.drawingBufferHeight} : null;
    });
    assert(webgl, "restored Claw3D did not retain its actual WebGL2 drawing buffer");
    assert([1,2].includes(restored.repeat));
    const {createHash} = await import("node:crypto");
    const {copyFile,mkdir} = await import("node:fs/promises");
    const {join} = await import("node:path");
    const hash = bytes => createHash("sha256").update(bytes).digest("hex");
    const directory = join(dirname(screenshotPath),"restored-replay");
    await mkdir(directory,{recursive:true});
    const spacePng = await page.screenshot({path:join(directory,"r"+restored.repeat+"-space.png")});
    await click("Таблица");
    const rows = page.getByRole("table").getByRole("row");
    const more = button("Показать ещё");
    while (await more.isVisible() && await rows.count() <= restored.entities.length) {
      const previous = await rows.count();
      await more.click();
      await rows.nth(previous).waitFor();
    }
    await rows.nth(restored.entities.length).waitFor();
    const rendered = await page.getByRole("table").locator("tbody tr").evaluateAll(elements => elements.map(row => ({
      id:row.querySelector("td:first-child small")?.textContent,
      title:row.querySelector("td:first-child button")?.textContent
    })));
    const order = (a,b) => a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    assert.deepEqual(rendered.sort(order),[...restored.entities].sort(order),
      "2D restored snapshot differs from the same fixed native cut");
    assert.equal(await page.getByTestId("office-commit").innerText(), String(restored.commitSeq));
    const tablePng = await page.screenshot({path:join(directory,"r"+restored.repeat+"-table.png")});
    // Keep the original single-host receipt image as well as both repeat-specific views.
    await copyFile(join(directory,"r"+restored.repeat+"-table.png"),screenshotPath);
    send({readPoint:restored.commitSeq, renderedRows:rendered.length, tableRowsSha256:hash(JSON.stringify(rendered)),
      realWebGl:true, webgl, repeat:restored.repeat, spacePngSha256:hash(spacePng), tablePngSha256:hash(tablePng)});
  } else {
    phase = "open-install-and-create-organization";
    await page.goto(origin + "/office");
    await page.getByRole("heading", { name: "Соболь Office", exact: true }).waitFor();
    await page.getByLabel("Название", { exact: true }).fill("Engineering office 4387");
    const advisor = page.getByRole("group", { name: "Определение советника", exact: true });
    await advisor.getByLabel("Идентификатор", { exact: true }).fill("independent-advisor-4387");
    await advisor.getByLabel("SHA-256", { exact: true }).fill("sha256:" + "a".repeat(64));
    await click("Проверить команду");
    await click("Подтвердить");
    const created = await receipt();
    await click("Открыть созданную организацию");
    await page.waitForURL((url) => /^\/office\/[^/]+$/.test(url.pathname) && url.searchParams.has("branch"));
    const location = new URL(page.url());
    const scope = { organizationId: decodeURIComponent(location.pathname.split("/").pop()),
      branchId: location.searchParams.get("branch"), rootId: null, extent: "subtree" };
    phase = "webgl-to-table";
    const canvas = page.getByRole("region", { name: "Пространство Claw3D" }).locator("canvas");
    await canvas.waitFor({ state: "visible" });
    await click("Повернуть вправо");
    await page.screenshot({ path: screenshotPath });
    const glAvailable = await canvas.evaluate((element) => {
      const gl = element.getContext("webgl2");
      const loss = gl?.getExtension("WEBGL_lose_context");
      if (!loss) return false;
      loss.loseContext();
      return true;
    });
    assert(glAvailable, "installed scene did not use a working WebGL2 context");
    const table = page.getByRole("table");
    await table.waitFor({ state: "visible" });
    let profile;
    if (!bootstrapOnly) {
      const { startOfficeProfile } = await import("./office_browser_profile.mjs");
      profile = await startOfficeProfile({ browser, context, page, scope, origin, outputDirectory: dirname(screenshotPath) });
    }
    send({ scope, created, forcedWebGlLossReachedTable: true });

    if (!bootstrapOnly) {
      phase = "live-table-observes-mcp-write";
      const { orderTitle, orderId, writeSeq, startedNs, acknowledgedNs } = await receive();
      await profile.observedExternal({ writeSeq, orderId, startedNs, acknowledgedNs });
      // Keep the tab untouched. An MCP write must appear through its regular live feed.
      await table.getByRole("button", { name: orderTitle, exact: true }).waitFor();
      assert((await table.innerText()).includes(orderId), "Office row identifies a different order");
      const seq = page.getByTestId("office-commit");
      assert(Number(await seq.innerText()) >= writeSeq, "Office rendered an order ahead of its read point");
      phase = "fixed-cut-hides-later-order";
      await click("История");
      await page.getByLabel("Номер фиксации", { exact: true }).fill(String(created.commitSeq));
      await click("Открыть срез");
      await page.waitForFunction((point) =>
        document.querySelector('[data-testid="office-commit"]')?.textContent === String(point), created.commitSeq);
      await click("Обзор");
      await click("Таблица");
      await table.waitFor();
      assert.equal(await table.getByRole("button", { name: orderTitle, exact: true }).count(), 0);
      await click("История");
      await click("Вернуться в Live");
      await click("Обзор");
      await click("Таблица");
      await table.getByRole("button", { name: orderTitle, exact: true }).waitFor();
      phase = "office-pause-and-receipt";
      await click("Управление");
      await page.getByLabel("Операция", { exact: true }).selectOption("scope.pause");
      await page.getByLabel("Причина", { exact: true }).fill("Independent pause at the live cut.");
      await click("Проверить команду");
      await click("Подтвердить");
      const paused = await receipt();
      assert(paused.commitSeq > writeSeq);
      const fanout = await profile.finish({ pausedSeq: paused.commitSeq });
      await profile.close();
      send({ paused, fixedCut: created.commitSeq, fanout });
    }
  }
} catch (error) {
  send({ fault: phase, errorType: error.name });
  throw error;
} finally {
  await browser.close();
  stdin.destroy();
}
