// Independent owner client for the native Office RPC. Credentials stay on stdin.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const { origin, bootstrap, tag, payload } = JSON.parse(readFileSync(0, "utf8"));
assert.equal(new URL(origin).hostname, "127.0.0.1");
assert.equal(new URL(origin).protocol, "http:");
const session = await fetch(new URL("/api/auth/browser-session", origin), {
  method: "POST", redirect: "error",
  headers: { "content-type": "application/json" }, body: JSON.stringify({ credential: bootstrap }),
});
assert.equal(session.status, 200);
assert.equal((await session.json()).authenticated, true);
const cookie = session.headers.getSetCookie().map((line) => line.split(";")[0]).join("; ");
assert(cookie);
const url = new URL("/ws?orchestrationProtocol=2", origin);
url.protocol = "ws:";
const socket = new WebSocket(url, { headers: { Cookie: cookie, Origin: origin } });
const timeout = tag === "server.refreshProviders" ? 120000 : 15000;
const timer = setTimeout(() => { throw Error("native owner RPC timeout"); }, timeout);
socket.onerror = () => { throw Error("native owner websocket error"); };
socket.onopen = () => socket.send(JSON.stringify({ _tag: "Request", id: "1", tag, payload, headers: [] }));
socket.onmessage = ({ data }) => {
  const parsed = JSON.parse(data);
  const frames = Array.isArray(parsed) ? parsed : [parsed];
  const reply = frames.find((frame) => frame._tag === "Exit" && frame.requestId === "1");
  if (!reply) return;
  clearTimeout(timer);
  console.log(JSON.stringify(reply.exit));
  socket.close();
};
