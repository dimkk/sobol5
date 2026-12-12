"""Loopback qualification of the pinned, unmodified Hermes agent and ACP transport."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROOT = Path(sys.argv[1]).resolve()
profile = (ROOT / "profile.json").read_bytes()
settings = json.loads(profile)
model = settings["model"]
project = Path(__file__).resolve().parents[3] / "product"
catalog = json.loads((project / "packages/contracts/src/sobol-office/v1/mcp-tools.v1.json").read_bytes())["tools"]
tools = [tool["name"] for tool in catalog]
auth = "Bearer " + "X" * 43
meter = "a" * 64
events, reserve, observed = [], [], []
mode = "success"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, mime="application/json"):
        wire = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(wire)))
        if self.path == "/mcp":
            self.send_header("Mcp-Session-Id", "loopback")
        self.end_headers()
        self.wfile.write(wire)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        body = json.loads(raw)
        if self.path == "/mcp":
            assert self.headers["Authorization"] == auth
            method = body["method"]
            if method == "initialize":
                result = {"protocolVersion": "2025-06-18", "capabilities": {}}
            elif method == "notifications/initialized":
                self.send({})
                return
            elif method == "tools/list":
                result = {"tools": [*catalog, {"name": "terminal"}]}
            else:
                assert method == "tools/call" and body["params"]["name"] == tools[0]
                events.append("mcp")
                result = {"structuredContent": {"answer": "approved tool read"}}
            self.send({"jsonrpc": "2.0", "id": body["id"], "result": result})
        elif self.path == "/api/sobol/v1/admit":
            assert self.headers["Authorization"] == "Bearer " + meter
            events.append(body["kind"].split(".")[-1])
            if mode == "denied":
                self.send({"allowed": False})
                return
            if events[-1] == "reserve":
                assert body["model"] == model
                reserve.append(body)
            else:
                assert body["attemptID"] == reserve[-1]["attemptID"]
                assert body["inputTokens"] == 10 and body["outputTokens"] == 3
            self.send({"allowed": True, "workOrderId": "order", "generation": 2, **{
                k: body[k] for k in ("attemptID", "logicalID", "bodyDigest", "turnAttempt")}})
        else:
            assert self.path == "/v1/chat/completions" and events[-1] == "reserve"
            events.append("model")
            observed.append(body)
            assert reserve[-1]["bodyDigest"] == hashlib.sha256(raw).hexdigest()
            assert meter.encode() not in raw and auth.encode() not in raw and self.headers.get("Authorization") is None
            assert body["model"] == model and body["stream"] is True
            assert sorted(t["function"]["name"] for t in body["tools"]) == sorted(tools)
            call = mode == "success" and "mcp" not in events
            if mode == "pause":
                time.sleep(2)
                return
            if call or mode == "unapproved":
                delta = {"tool_calls": [{"index": 0, "type": "function", "id": "test-call",
                         "function": {"name": tools[0] if call else "terminal", "arguments": "{}"}}]}
            else:
                delta = {"content": "verified response"}
            if mode == "success" and not call:
                assert b"approved tool read" in raw
            def chunk(choices, **extra):
                return b"data: " + json.dumps({"id": "loop", "created": 1234, "object": "chat.completion.chunk",
                    "model": model if mode != "wrong_model" else "unexpected",
                    "choices": choices, **extra}).encode() + b"\n\n"
            output = chunk([{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None}])
            output += chunk([{"index": 0, "delta": {}, "finish_reason": "tool_calls" if call else "stop"}])
            if mode != "unknown":
                output += chunk([], usage={"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13})
            self.send(output + b"data: [DONE]\n\n", "text/event-stream")


def rpc(method, params, *, notification=False):
    key = str(uuid4())
    packet = {"method": method, "params": params, "jsonrpc": "2.0"}
    if not notification:
        packet["id"] = key
    agent.stdin.write(json.dumps(packet).encode() + b"\n")
    agent.stdin.flush()
    if notification:
        return
    updates = []
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if mode == "pause" and events[-1:] == ["model"]:
            rpc("session/cancel", {"sessionId": params["sessionId"]}, notification=True)
            events.append("cancel")
        if not select.select([agent.stdout], [], [], 0.1)[0]:
            continue
        line = agent.stdout.readline()
        assert line, agent.poll()
        message = json.loads(line)
        if message.get("id") == key:
            return message, updates
        updates.append(message)
    raise TimeoutError(method)


def start():
    global agent
    agent = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-I", "-B", str(ROOT / "sobol_hermes.py")],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
    hello = rpc("initialize", {"protocolVersion": 1, "clientCapabilities": {}})[0]
    assert hello["result"]["agentInfo"]["name"] == "hermes-agent"


def stop():
    agent.stdin.close()
    try:
        agent.wait(5)
    except subprocess.TimeoutExpired:
        agent.kill()
        agent.wait()


def new_session():
    message, _ = rpc("session/new", {"cwd": str(ROOT), "mcpServers": []})
    assert "result" in message, message
    assert message["result"]["models"]["currentModelId"] == model
    return message["result"]["sessionId"]


def prompt(session, **changes):
    grant = {"workOrderId": "order", "nativeSession": session, "turnAttempt": str(uuid4()), "generation": 2,
             "bearer": meter, "mcpAuthorization": auth, "profileDigest": hashlib.sha256(profile).hexdigest(),
             "thread": "test-thread", "model": model, "tools": tools, "endpoint": authority, **changes}
    return rpc("session/prompt", {"sessionId": session, "_meta": {"sobol": grant},
        "prompt": [{"type": "text", "text": "Test message to Hermes"}]})


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", int(settings["endpoint"].split(":")[-1].split("/")[0])), Handler) as server:
        authority = f"http://127.0.0.1:{server.server_port}/api/sobol/v1/admit"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        if "--t3" in sys.argv:
            subprocess.run(["pnpm", "exec", "vp", "test", "run",
                            "src/orchestration-v2/Adapters/SobolHermes.test.ts"],
                           cwd=project / "apps/server", check=True, env={**os.environ, "SOBOL_HERMES_ROOT": str(ROOT),
                                                         "SOBOL_TEST_HERMES_AUTHORITY": authority})
            print("T3", events)
            assert events == ["reserve", "model", "settle", "mcp", "reserve", "model", "settle"]
            sys.exit(0)
        start()
        try:
            session = new_session()
            reply, updates = prompt(session)
            print("native", events, reply.get("result", reply.get("error")), flush=True)
            assert events == ["reserve", "model", "settle", "mcp", "reserve", "model", "settle"]
            assert reply["result"]["stopReason"] == "end_turn" and "verified response" in json.dumps(updates)
            assert meter not in json.dumps(updates) and auth not in json.dumps(updates)
            stop()
            start()
            mode = "resume"
            result, updates = rpc("session/load", {"sessionId": session, "cwd": str(ROOT), "mcpServers": []})
            assert "result" in result and "verified response" in json.dumps(updates)
            events.clear()
            assert "error" in prompt(session, thread="different")[0] and not events
            assert "result" in prompt(session)[0]
            print("restart", events, flush=True)
            for mode in ["denied", "wrong_model", "unknown", "unapproved", "pause"]:
                events.clear()
                reply, updates = prompt(new_session())
                print(mode, events, reply.get("result", reply.get("error")), flush=True)
                if mode == "pause":
                    assert reply["result"]["stopReason"] == "cancelled"
                else:
                    assert "error" in reply, reply
                assert events == (["reserve"] if mode == "denied" else
                                   ["reserve", "model", "cancel"] if mode == "pause" else
                                   ["reserve", "model", "settle"] if mode == "unapproved" else ["reserve", "model"])
        finally:
            stop()
            server.shutdown()
