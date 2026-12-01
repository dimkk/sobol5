// Read the actual rendered XHTML from a fresh Chromium process using its loopback DevTools port.
import { spawn } from "node:child_process";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const [binary, root] = process.argv.slice(2);
const profile = join(root, "chrome-profile");
const document = pathToFileURL(join(root, "conclusion.xhtml")).href;
const browser = spawn(binary, ["--headless", "--no-sandbox", "--disable-dev-shm-usage",
  "--disable-gpu", "--no-first-run", "--disable-background-networking",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost", "--remote-debugging-port=0",
  "--remote-debugging-address=127.0.0.1", "--user-data-dir=" + profile, document], { stdio: "ignore" });
const deadline = Date.now() + 20000;
async function wait(get) {
  while (Date.now() < deadline && browser.exitCode === null) {
    try {
      const found = await get();
      if (found) return found;
    } catch {}
    await delay(50);
  }
  throw Error("No rendered audit document in the local Chromium session");
}
let socket;
try {
  const port = await wait(async () => (await readFile(join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0]);
  const page = await wait(async () => (await (await fetch("http://127.0.0.1:" + port + "/json/list")).json())
    .find(item => item.type === "page" && item.url === document));
  socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  const expression = `(() => {
    if (document.URL !== ${JSON.stringify(document)} || document.readyState !== 'complete' || !document.body) return null;
    const cells = ['subject','period','ordered','declared','confirmed','percentage','gap-placement','gap-units'];
    const visible = e => e && e.getClientRects().length > 0 && getComputedStyle(e).visibility === 'visible';
    const a = document.body.querySelector('a');
    return {cells: Object.fromEntries(cells.map(k => {const e = document.getElementById(k);
      return [k, visible(e) ? e.innerText : null]})),
      link: visible(a) ? [a.getAttribute('href'),a.innerText] : null, body: document.body.innerText};
  })()`;
  let id = 0;
  const observed = await wait(() => new Promise((resolve, reject) => {
    const request = ++id;
    const inspect = event => {
      const reply = JSON.parse(event.data);
      if (reply.id !== request) return;
      socket.removeEventListener("message", inspect);
      if (reply.error || reply.result?.exceptionDetails) reject(Error("DOM evaluation failed"));
      else resolve(reply.result?.result?.value);
    };
    socket.addEventListener("message", inspect);
    socket.send(JSON.stringify({id: request, method: "Runtime.evaluate", params: {expression, returnByValue: true}}));
  }));
  process.stdout.write(JSON.stringify(observed));
} finally {
  socket?.close();
  browser.kill("SIGKILL");
}
