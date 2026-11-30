import { createRequire } from "node:module";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { spawn } from "node:child_process";
import { join } from "node:path";
import { createInterface } from "node:readline";

const [dir, ownerUi, executable] = process.argv.slice(2);
const { chromium } = createRequire(join(ownerUi, "package.json"))("playwright");
const { uuid, width, height, sourceSha256 } = JSON.parse(readFileSync(join(dir, "input.json")));
const hash = bytes => createHash("sha256").update(bytes).digest("hex");
const source = join(dir, "fixture.mjs");
if (hash(readFileSync(source)) !== sourceSha256 || !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(uuid)) {
  throw Error("Unexpected frozen fixture or player identity");
}
const server = spawn(process.execPath, [source, join(dir, "state.json"), "0"], { stdio: ["pipe", "pipe", "ignore"] });
const reader = createInterface({ input: server.stdout });
let browser;
try {
  const { value: port } = await reader[Symbol.asyncIterator]().next();
  if (!/^[1-9][0-9]{0,4}$/.test(port)) throw Error("Frozen fixture failed to listen");
  const origin = "http://127.0.0.1:" + port;
  browser = await chromium.launch({ headless: true, executablePath: executable });
  const context = await browser.newContext({ viewport: {width, height}, deviceScaleFactor: 1, serviceWorkers: "block" });
  await context.route("**/*", route => {
    const url = new URL(route.request().url());
    return url.origin === origin && route.request().method() === "GET" && ["/", "/state"].includes(url.pathname)
      ? route.continue() : route.abort();
  });
  await context.addInitScript(value => { localStorage.player = value; }, uuid);
  const page = await context.newPage();
  await page.goto(origin, {timeout: 10000});
  const status = page.locator("#status");
  const text = "Player " + uuid + " | Players 0 | Hits 0";
  await status.filter({ hasText: text }).waitFor({ timeout: 10000 });
  if (await status.innerText() !== text || await page.evaluate(() => localStorage.player) !== uuid) throw Error("Different original state");
  const original = await page.screenshot();
  const stable = "00000000-0000-4000-8000-000000000001";
  await status.evaluate((node, value) => { node.textContent = value; }, text.replace(uuid, stable));
  const normalized = await page.screenshot();
  await status.evaluate((node, value) => { node.textContent = value; }, text);
  const restored = await page.screenshot();
  if (!original.equals(restored)) throw Error("Preview restoration changed the original");
  for (const [name, bytes] of Object.entries({original, normalized, restored})) writeFileSync(join(dir, name + ".png"), bytes);
  process.stdout.write(JSON.stringify({ player: uuid, canonicalPlayer: stable, originalText: text, browserVersion: browser.version() }));
} finally {
  reader.close();
  server.stdin.end();
  server.kill();
  if (browser) await browser.close();
}
