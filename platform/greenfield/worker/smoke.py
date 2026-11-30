#!/usr/bin/env python3
"""Disposable native Podman/Playwright MCP preflight. Emits a JSON receipt on success."""
import base64
from contextlib import ExitStack, contextmanager
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import tempfile
import time
import uuid

import worker


HERE = Path(__file__).resolve().parent
CLI = [sys.executable, str(HERE / "worker.py")]


def run(*args, **kwargs):
    result = subprocess.run([*CLI, *args], capture_output=True, text=True, timeout=660, **kwargs)
    if result.returncode:
        raise RuntimeError(f"worker {args[0]} failed ({result.returncode}): {result.stderr.strip()}")
    return result.stdout.strip()


def line(p, timeout=35):
    # Each JSON-RPC request waits for its own response. No pipelining.
    if not select.select([p.stdout], [], [], timeout)[0]:
        raise TimeoutError("fixture subprocess output timed out")
    data = p.stdout.readline()
    if not data:
        raise RuntimeError(f"fixture subprocess closed stdout (exit {p.poll()})")
    return data


@contextmanager
def child(argv):
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        yield p
    finally:
        p.stdin.close()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            raise
        finally:
            p.stdout.close()


class MCP:
    def __init__(self, process):
        self.p = process
        self.request_id = 0
        self.request("initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "sobol-fixture", "version": "1"},
        })
        self.send({"method": "notifications/initialized"})
        names = {x["name"] for x in self.request("tools/list", {})["tools"]}
        if not {"browser_mouse_click_xy", "browser_take_screenshot"} <= names:
            raise RuntimeError("required browser tools missing")

    def send(self, body):
        print(json.dumps({"jsonrpc": "2.0", **body}), file=self.p.stdin, flush=True)

    def request(self, method, params):
        self.request_id += 1
        self.send({"id": self.request_id, "method": method, "params": params})
        while True:
            msg = json.loads(line(self.p))
            if msg.get("id") != self.request_id:
                continue
            if "error" in msg:
                raise RuntimeError(f"{method}: {msg['error']}")
            return msg["result"]

    def call(self, name, **arguments):
        r = self.request("tools/call", {"name": name, "arguments": arguments})
        if r.get("isError"):
            raise RuntimeError(f"{name}: {r.get('content')}")
        return r["content"]

    def observe(self, players, hits):
        expected = f"Players {players} | Hits {hits}"
        self.call("browser_wait_for", text=expected)
        contents = self.call("browser_snapshot")
        match = re.search(r"Player ([0-9a-f-]{36}) \| " + re.escape(expected),
                          "\n".join(x["text"] for x in contents if x["type"] == "text"))
        if not match:
            raise RuntimeError("player identity or shared state missing from snapshot")
        return match[1]

    def screenshot(self):
        started = time.monotonic()
        results = self.call("browser_take_screenshot", type="png", scale="css")
        elapsed = round(time.monotonic() - started, 3)
        image = next(x for x in results if x["type"] == "image" and x["mimeType"] == "image/png")
        payload = base64.b64decode(image["data"], validate=True)
        if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("MCP image payload is not a PNG")
        return {"bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest(),
                "toolSeconds": elapsed}


# Checks refer exclusively to synthetic sentinels and standard namespace metadata.
CHECK = """
const fs = require('node:fs'), net = require('node:net'), assert = require('node:assert/strict');
const [dummyPath, dummyPort] = process.argv.slice(1);
assert.equal(process.env.SOBOL_FIXTURE_TOKEN, undefined);
assert.equal(process.getuid(), 1000);
assert.deepEqual(fs.readdirSync('/sys/class/net'), ['lo']);
assert.match(fs.readFileSync('/proc/self/status','utf8'), /^NoNewPrivs:\\s+1$/m);
assert.match(fs.readFileSync('/proc/self/status','utf8'), /^CapEff:\\s+0+$/m);
try {
  assert(!fs.readFileSync('/proc/1/environ','utf8').includes('SOBOL_FIXTURE_TOKEN='));
} catch (e) { if (e.code !== 'EACCES' && e.code !== 'EPERM') throw e; }
for (const path of [dummyPath, '/run/podman/podman.sock', '/var/run/docker.sock'])
  assert.equal(fs.existsSync(path), false);
assert.throws(() => fs.writeFileSync('/app/sobol-write-probe','x'), e => ['EROFS','EACCES'].includes(e.code));
const socket = net.connect(Number(dummyPort), '127.0.0.1');
socket.on('connect', () => { throw new Error('worker contacted the host control fixture') });
socket.setTimeout(4000, () => { throw new Error('isolation probe timed out') });
socket.on('error', e => { if (e.code !== 'ECONNREFUSED') throw e; });
"""


def main():
    if not __debug__:
        raise RuntimeError("run preflight without Python optimization")
    order = "fixture-" + uuid.uuid4().hex
    os.environ["SOBOL_FIXTURE_TOKEN"] = uuid.uuid4().hex
    before = time.monotonic()
    image = run("prepare")
    prepared = time.monotonic()
    ref = run("start", order, "1", image)
    started = time.monotonic()
    bind = [ref, order, "1"]
    command = [*CLI, "exec", *bind, "--"]
    results = {"fixture": "worker-observation-v1", "workerId": ref, "image": image,
               "prepareSeconds": round(prepared - before, 3), "startSeconds": round(started - prepared, 3)}
    try:
        assert run("start", order, "1", image) == ref
        results["reconcileSeconds"] = round(time.monotonic() - started, 3)
        for invalid in ([ref, order, "2"], ["0" * 64, order, "1"]):
            failed = subprocess.run([*CLI, "exec", *invalid, "--", "/bin/true"], capture_output=True, timeout=40)
            assert failed.returncode == 78, "invalid binding must block"
        with tempfile.NamedTemporaryFile() as sentinel, http.server.HTTPServer(
                ("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as control:
            # A listening host socket is sufficient to distinguish host loopback.
            sentinel.write(os.environ["SOBOL_FIXTURE_TOKEN"].encode())
            sentinel.flush()
            run("exec", *bind, "--", "node", "-e", CHECK, sentinel.name, str(control.server_port))
        results["isolation"] = "PASS"
        run("exec", *bind, "--", "/bin/sh", "-c", "cat > /workspace/fixture.mjs",
            input=(HERE / "fixtures/shared-canvas.mjs").read_text())
        app = [*command, "node", "/workspace/fixture.mjs", "/state/hits.json"]
        with ExitStack() as stack:
            browsers = [MCP(stack.enter_context(child([*CLI, "browser", *bind]))) for _ in range(2)]
            with child([*app, "0"]) as server:
                port = int(line(server))
                url = f"http://127.0.0.1:{port}/"
                for browser in browsers:
                    browser.call("browser_navigate", url=url)
                stats = json.loads(worker.engine("stats", "--no-stream", "--format", "json", ref).stdout)
                results["memoryWithTwoBrowsers"] = stats[0]["mem_usage"]
                ids = [b.observe(0, 0) for b in browsers]
                assert ids[0] != ids[1], "browser storage is shared"
                shot_before = browsers[0].screenshot()
                for n, browser in enumerate(browsers, 1):
                    browser.call("browser_mouse_click_xy", x=40, y=40)
                    assert browser.observe(n, n) == ids[n-1]
                browsers[0].call("browser_navigate", url=url)
                assert browsers[0].observe(2, 2) == ids[0]
                shot_after = browsers[0].screenshot()
                assert shot_before["sha256"] != shot_after["sha256"]
            with child([*app, str(port)]) as restarted:
                assert int(line(restarted)) == port
                for n, browser in enumerate(browsers):
                    browser.call("browser_navigate", url=url)
                    assert browser.observe(2, 2) == ids[n]
            results.update({"observedPlayerIds": ids, "sharedHitsAfterRestart": 2,
                            "mcpImages": [shot_before, shot_after]})
        results["podman"] = worker.engine("version", "--format", "{{.Client.Version}}").stdout.strip()
        results["node"] = run("exec", *bind, "--", "node", "--version")
        results["imageBytes"] = worker.inspect("image", image)["Size"]
        results["wallSeconds"] = round(time.monotonic() - before, 3)
    finally:
        run("retire", *bind)
        # Only this preflight's newly generated random binding can reach here.
        name, labels = worker.binding(order, "1")
        for volume in (name + "-work", name + "-state"):
            assert worker.labels_match(worker.inspect("volume", volume)["Labels"], labels)
            worker.engine("volume", "rm", volume)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
