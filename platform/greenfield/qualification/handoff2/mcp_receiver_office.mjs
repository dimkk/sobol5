// Drive the installed Office route and keep the browser's original document and live feed.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { createInterface } from "node:readline";

const [deps, executablePath] = process.argv.slice(2);
const require = createRequire(resolve(deps, "package.json"));
const { chromium } = require("playwright");
const input = createInterface({ input: process.stdin })[Symbol.asyncIterator]();
async function receive() {
  const { value, done } = await input.next();
  assert(!done);
  return JSON.parse(value);
}
const send = (result) => process.stdout.write(JSON.stringify(result) + "\n");
const { origin, bootstrap, scope } = await receive();
const url = new URL("/office/" + encodeURIComponent(scope.organizationId), origin);
assert.equal(url.hostname, "127.0.0.1");
url.searchParams.set("branch", scope.branchId);
url.searchParams.set("view", "table");
const browser = await chromium.launch({ executablePath, headless: true,
  args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
try {
  const context = await browser.newContext();
  const session = await context.request.post(origin + "/api/auth/browser-session", {data:{credential:bootstrap}, maxRedirects:0});
  assert.equal(session.status(), 200);
  assert.equal((await session.json()).authenticated, true);
  const page = await context.newPage();
  const frames = [];
  const visit = (value) => {
    if (!value || typeof value !== "object") return;
    if (value.schemaVersion === "sobol.office-mcp.v1" && value.kind === "events") {
      frames.push(value);
      return;
    }
    for (const child of Object.values(value)) visit(child);
  };
  page.on("websocket", (socket) => socket.on("framereceived", ({ payload }) => {
    try { visit(JSON.parse(payload.toString())); } catch { /* unrelated native binary frame */ }
  }));
  await page.goto(url.href);
  const commit = page.getByTestId("office-commit");
  await commit.waitFor();
  const document = await page.evaluate(() => { window.__receiverDocumentId = crypto.randomUUID(); return window.__receiverDocumentId; });
  send({ ready: true, initialCommit: Number(await commit.textContent()), document });
  for (;;) {
    const frame = await receive();
    if (frame.stop) break;
    if (frame.observe) {
      const {seq, title} = frame.observe;
      await page.waitForFunction(seq => Number(globalThis.document.querySelector('[data-testid="office-commit"]')?.textContent) >= seq,
                                 seq, {timeout:20000});
      if (title) await page.getByRole("table").getByRole("button", {name:title, exact:true}).waitFor();
      const exact = frames.find((message) => message.deliveredThroughCommitSeq >= seq && message.readPoint.commitSeq >= seq);
      assert(exact, "no native Office event frame covers this mutation");
      const identity = await page.evaluate(() => window.__receiverDocumentId);
      assert.equal(identity, document);
      send({document:identity, visibleSeq:Number(await commit.textContent()), title:title ?? null, frame:exact});
    } else if (frame.update) {
      const button = (name) => page.getByRole("button", {name, exact:true});
      await button("Управление").click();
      await page.getByLabel("Операция", {exact:true}).selectOption("workOrder.update");
      await page.getByLabel("Поручение", {exact:true}).fill(frame.update.id);
      await page.getByRole("checkbox", {name:"Указать Заголовок", exact:true}).check();
      await page.getByLabel("Заголовок", {exact:true}).fill(frame.update.title);
      await button("Проверить команду").click();
      const confirmation = button("Подтвердить");
      try {
        await confirmation.waitFor({ timeout: 10000 });
      } catch (error) {
        const form = await page.locator("form").evaluateAll(forms => forms.map(form => ({
          text: form.innerText.slice(0, 2000),
          fields: [...form.querySelectorAll("input,select")].map(input => ({
            label: [...input.labels].map(label => label.innerText).join(" "), value: input.value,
            checked: input.checked, validation: input.validationMessage,
          })),
        })));
        send({ formRejected: { form, alerts: await page.getByRole("alert").allTextContents() } });
        throw error;
      }
      await confirmation.click();
      const status = page.getByRole("status", {name:"Квитанция",exact:true});
      await status.getByRole("heading", {name:"Квитанция · succeeded",exact:true}).waitFor();
      const fields = await status.locator("dt").evaluateAll(nodes => Object.fromEntries(
        nodes.map(node => [node.textContent, node.nextElementSibling?.textContent])));
      assert.equal(fields["Канал"], "office");
      const identity = await page.evaluate(() => window.__receiverDocumentId);
      assert.equal(identity, document);
      send({document:identity, channel:"office", requestId:fields["Запрос"], operationId:fields["Операция"],
            commitSeq:Number(fields["Фиксация"]), intentDigest:fields["Отпечаток"]});
    } else {
      throw Error("unknown independent Office observation");
    }
  }
} finally {
  await browser.close();
  process.stdin.destroy();
}
