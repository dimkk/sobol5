"""Loopback qualification of the pinned, unmodified Hermes agent and ACP transport."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROOT = Path(sys.argv[1]).resolve()
profile = (ROOT / "profile.json").read_bytes()
settings = json.loads(profile)
release = (ROOT / "release.json").read_bytes()
shim = hashlib.sha256((ROOT / "sobol_hermes.py").read_bytes()).hexdigest()
instance = "sobol-hermes"
if "--secondary" in sys.argv:
    extra = json.loads(release)["profiles"][0]
    profile = json.dumps([hashlib.sha256(profile).hexdigest(), extra["model"], extra["effort"]],
                         separators=(",", ":")).encode()
    instance += "-" + hashlib.sha256(profile).hexdigest()[:16]
    settings.update(extra)
model = settings["model"]
project = Path(__file__).resolve().parents[3] / "product"
catalog = json.loads((project / "packages/contracts/src/sobol-office/v1/mcp-tools.v1.json").read_bytes())["tools"]
tools = [tool["name"] for tool in catalog]
auth = "Bearer " + "X" * 43
meter = "a" * 64
events, reserve, observed = [], [], []
mode = "success"
thread = str(uuid4())
work = ROOT.parent / "work-orders" / thread
plan = {"revision": 0, "steps": [], "digest": None}
# One native turn, with a refusal and a correction under fresh admission.
managed_calls = [
    ("record_work_plan", {"steps": [{"text": "Prepare report", "verify": "Review output"}]}),
    ("read_workspace", {"filename": "input.txt"}),
    ("write_result", {"filename": "denied.txt", "content": "must-not-write"}),
    ("write_result", {"filename": "report.txt", "content": "held-output"}),
    (tools[0], {}),
]


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def managed_probe():
    global mode
    work.parent.mkdir(mode=0o700, exist_ok=True)
    assert not work.parent.is_symlink() and work.parent.stat().st_mode & 0o077 == 0
    work.mkdir(mode=0o700)
    try:
        (work / "input.txt").write_text("held-input")
        mode = "managed" if "--t3" in sys.argv else "mismatched"
        events.clear()
        observed.clear()
        if mode == "managed":
            subprocess.run(["pnpm", "exec", "vp", "test", "run",
                            "src/orchestration-v2/Adapters/SobolHermes.test.ts"],
                           cwd=project / "apps/server", check=True, env={
                **os.environ, "SOBOL_HERMES_ROOT": str(ROOT), "SOBOL_TEST_THREAD": thread,
                "SOBOL_TEST_HERMES_INSTANCE": instance,
                "SOBOL_HERMES_RELEASE_SHA256": hashlib.sha256(release).hexdigest(),
                "SOBOL_TEST_HERMES_AUTHORITY": authority})
            assert (work / "results/report.txt").read_text() == "held-output"
        else:
            reply, _ = prompt(new_session(), thread=thread, managedWorkPlan=True)
            assert "error" in reply and not (work / "results").exists()
        assert not (work / "results/denied.txt").exists()
        print(mode, events, flush=True)
        actions = ["record", "read_workspace", "refusal"]
        if mode == "managed":
            actions += ["write_result", "mcp", None]
        expected = []
        for action in actions:
            expected.extend(["capture", "reserve", "model", "settle"])
            if action:
                expected.append(action)
        assert events == expected
    finally:
        shutil.rmtree(work)



class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, mime="application/json", status=200):
        wire = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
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
            if body["kind"] == "office.plan.capture":
                self.send(dict(allowed=True, enabled=True, requiresPlan=not plan["steps"],
                               context=body["context"], **plan))
                return
            if body["kind"] == "office.plan.record":
                assert body["expectedRevision"] == 0 and body["expectedDigest"] is None
                plan.update(revision=1, steps=body["plan"]["steps"], digest=digest(body["plan"]))
                self.send(dict(allowed=True, enabled=True, context=body["context"], revision=1,
                               digest=plan["digest"], callID=body["callID"]))
                return
            if body["kind"] == "office.tool.reserve":
                events[-1] = body["tool"]
                assert plan["revision"] == 1 and body["context"] == reserve[-1]["planContext"]["context"]
                filename = body["input"]["filename"]
                receipt = dict(thread=thread, workOrderId="order", generation=2, turnAttempt=body["turnAttempt"],
                               sessionID=body["sessionID"], context=body["context"], invocation=body["invocation"],
                               actionDigest=digest([body["tool"], filename]),
                               eventId="managed-tool." + digest([thread, body["turnAttempt"], body["invocation"]]))
                if filename == "denied.txt":
                    events[-1] = "refusal"
                    if mode == "mismatched":
                        receipt["turnAttempt"] = "another"
                    self.send(dict(receipt, allowed=False, error="tool_forbidden"), status=403)
                else:
                    self.send(dict(receipt, allowed=True, phase="reserved"))
                return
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
            assert body.get("reasoning_effort", "none") == settings["effort"]
            managed = mode in ("managed", "mismatched")
            expected = set(tools)
            if managed:
                expected.update(name for name, _ in managed_calls)
            assert sorted(t["function"]["name"] for t in body["tools"]) == sorted(expected)
            call = None
            if managed and len(observed) <= len(managed_calls):
                call = managed_calls[len(observed) - 1]
            elif mode == "success" and "mcp" not in events:
                call = (tools[0], {})
            elif mode == "unapproved":
                call = ("terminal", {})
            elif mode == "pause":
                time.sleep(2)
                return
            if call:
                delta = {"tool_calls": [{"index": 0, "type": "function", "id": "test-call-" + str(len(observed)),
                         "function": {"name": call[0], "arguments": json.dumps(call[1])}}]}
            else:
                delta = {"content": "verified response"}
            if mode in ("success", "managed") and not call:
                assert b"approved tool read" in raw
            if managed and len(observed) == 3:
                assert b"held-input" in raw
            if managed and len(observed) == 4:
                assert b"tool_forbidden" in raw and not (work / "results").exists()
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


def start(selected=instance):
    global agent
    args = [] if selected == "sobol-hermes" else [selected]
    agent = subprocess.Popen([str(ROOT / ".venv/bin/python"), "-I", "-B", str(ROOT / "sobol_hermes.py"), *args],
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
             "instanceId": instance, "shimDigest": shim,
             "thread": "test-thread", "model": model, "effort": settings["effort"], "tools": tools, "endpoint": authority, **changes}
    return rpc("session/prompt", {"sessionId": session, "_meta": {"sobol": grant},
        "prompt": [{"type": "text", "text": "Test message to Hermes"}]})


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", int(settings["endpoint"].split(":")[-1].split("/")[0])), Handler) as server:
        authority = f"http://127.0.0.1:{server.server_port}/api/sobol/v1/admit"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        if "--t3" in sys.argv:
            managed_probe()
            sys.exit(0)
        subprocess.run([ROOT / ".venv/bin/python", "-I", "-B", Path(__file__).with_name("qualify_receipts.py"),
                        ROOT], check=True)
        start()
        try:
            session = new_session()
            reply, updates = prompt(session)
            print("native", events, reply.get("result", reply.get("error")), flush=True)
            assert events == ["reserve", "model", "settle", "mcp", "reserve", "model", "settle"]
            assert reply["result"]["stopReason"] == "end_turn" and "verified response" in json.dumps(updates)
            assert meter not in json.dumps(updates) and auth not in json.dumps(updates)
            stop()
            if instance != "sobol-hermes":
                start("sobol-hermes")
                events.clear()
                _, replay = rpc("session/load", {"sessionId": session, "cwd": str(ROOT), "mcpServers": []})
                assert "verified response" not in json.dumps(replay)
                assert "error" in prompt(session)[0] and not events
                stop()
            start()
            mode = "resume"
            result, updates = rpc("session/load", {"sessionId": session, "cwd": str(ROOT), "mcpServers": []})
            assert "result" in result and "verified response" in json.dumps(updates)
            events.clear()
            for change in ({"thread": "different"}, {"effort": "invalid"}, {"profileDigest": "0" * 64},
                           {"shimDigest": "0" * 64}, {"instanceId": "unregistered"}):
                assert "error" in prompt(session, **change)[0] and not events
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
            managed_probe()
        finally:
            stop()
            server.shutdown()
