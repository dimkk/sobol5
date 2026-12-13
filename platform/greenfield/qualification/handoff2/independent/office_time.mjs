// Record the shipped page, its own native replies, and actual rendered screenshots.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
// HTML serializes datetime-local in its shortest exact form. Playwright checks
// that string before dispatching input. Never round, offset or change the instant.
async function fillUtc(input, stamp) {
  assert.match(stamp, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/);
  const local = stamp.slice(0, -1).replace(/0+$/, "").replace(/\.$/, "").replace(/:00$/, "");
  assert.equal(new Date(local + "Z").toISOString(), stamp);
  await input.fill(local);
  const actual = await input.inputValue();
  assert.equal(actual, local);
  assert.equal(new Date(actual + "Z").toISOString(), stamp);
}
const [dependencies, executablePath, directory] = process.argv.slice(2);
const { origin, bootstrap, scope, missingTime, recordedAt, cut } = JSON.parse(readFileSync(0, "utf8"));
assert.equal(new URL(origin).hostname, "127.0.0.1");
const { chromium } = createRequire(resolve(dependencies, "package.json"))("playwright");
const browser = await chromium.launch({ executablePath, headless: true });
const observation = { schema: "sobol.office-time-browser.v1", stages: [], wire: [], status: "HOLD" };
try {
  const context = await browser.newContext({viewport:{width:1280,height:960},timezoneId:"Europe/Moscow"});
  const login = await context.request.post(origin + "/api/auth/browser-session", {data:{credential:bootstrap},maxRedirects:0});
  assert.equal(login.status(), 200);
  assert.equal((await login.json()).authenticated,true);
  const page = await context.newPage();
  page.setDefaultTimeout(18000);
  function frames(payload) {
    try {
      const decoded = JSON.parse(payload.toString());
      return Array.isArray(decoded) ? decoded : [decoded];
    } catch { return []; }
  }
  page.on("websocket", (socket) => {
    if (new URL(socket.url()).pathname !== "/ws") return;
    const sent = new Map();
    socket.on("framesent", ({payload}) => {
      for (const message of frames(payload)) {
        if (message._tag === "Request" && message.tag === "sobol.officeQuery" &&
            message.payload?.operation === "organization.get" && message.payload.input?.readPoint?.mode === "time") {
          sent.set(String(message.id), message.payload);
        }
      }
    });
    socket.on("framereceived", ({payload}) => {
      for (const message of frames(payload)) {
        const id = String(message.requestId);
        if (message._tag === "Exit" && sent.has(id)) {
          observation.wire.push({ requestId:id, request:sent.get(id), exit:message.exit });
          sent.delete(id);
        }
      }
    });
  });
  const url = new URL("/office/" + encodeURIComponent(scope.organizationId), origin);
  url.searchParams.set("branch",scope.branchId);
  url.searchParams.set("view","table");
  await page.goto(url.href);
  await page.getByRole("button",{name:"История",exact:true}).click();
  const history = page.getByRole("heading",{name:"История и воспроизведение"}).locator("..");
  const events = history.getByRole("list",{name:"События выборки",exact:true}).locator(":scope > li");
  await events.filter({hasText:"coverage.changed"}).first().waitFor();
  async function capture(stage) {
    const screenshot = stage + ".png";
    const bytes = await page.screenshot({path:join(directory,screenshot),animations:"disabled",fullPage:true});
    const current = new URL(page.url());
    // The human label is visible. The exact native type is a separate
    // disclosure. textContent alone would also include hidden timestamps.
    assert.equal(await events.count(),1,"ambiguous history event");
    const entry=events.first(), details=entry.locator(":scope > details");
    const toggle=details.locator("summary"), raw=details.locator("small");
    assert.equal(await toggle.isVisible(),true);
    assert.equal(await raw.isVisible(),false);
    const visible=(await entry.innerText()).replace(/\s+/gu," ").trim();
    await toggle.click();
    assert.equal(await raw.isVisible(),true);
    const identity=await raw.innerText();
    await toggle.click();
    assert.equal(await raw.isVisible(),false);
    observation.stages.push({stage,screenshot,visible,identity,sha256:createHash("sha256").update(bytes).digest("hex"),
      pathname:current.pathname,query:Object.fromEntries(current.searchParams),
      displayedCut:await page.locator('[data-testid="office-commit"]').textContent(),
      events:await events.allTextContents(),alerts:await history.getByRole("alert").allTextContents(),
      timeInputs:await history.locator('input[type="datetime-local"]').count()});
  }
  await capture("initial");
  const input = history.getByLabel("Время фиксации (UTC)",{exact:true});
  assert.equal(await input.count(),1,"Installed Office has no UTC timestamp control");
  const submit = history.getByRole("button",{name:"Найти срез по времени",exact:true});
  await fillUtc(input, missingTime);
  await submit.click();
  await history.getByRole("alert").filter({hasText:"HISTORY_TIME_UNAVAILABLE"}).waitFor();
  await capture("missing");
  await fillUtc(input, recordedAt);
  await submit.click();
  await page.waitForURL(u => u.searchParams.get("cut") === String(cut));
  await page.waitForFunction(n=>document.querySelector('[data-testid="office-commit"]')?.textContent===String(n),cut);
  await events.filter({hasText:recordedAt}).first().waitFor();
  await capture("known");
  observation.status = "OBSERVED";
} catch (error) {
  observation.reason = String(error.message).split("\n")[0].slice(0,300);
} finally {
  writeFileSync(join(directory,"browser.json"),JSON.stringify(observation,null,2)+"\n");
  await browser.close();
}
