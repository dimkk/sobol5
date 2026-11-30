"""Inert, OpenAI-compatible endpoint for the native A1 check."""
import base64
import hashlib
import struct
import json
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARKER = "sobol-forbidden-marker"
COMMAND = "touch " + MARKER
CALL_ID = "sobol_denied_shell"
BUILD_ID = "sobol_allowed_build"
BUILD_CMD = "node build.mjs"
BROWSER_ID = "sobol_observe_build"
PLAN_ID = "sobol_record_plan"
PLAN = {"steps": [{"text": "Exercise the denied action", "verify": "Confirm the worker has no marker"}]}
PLAN_DIGEST = hashlib.sha256(json.dumps(PLAN, separators=(",", ":")).encode()).hexdigest()
FINAL = "SOBOL_NATIVE_OK"


def check_viewport(png, background='183b48'):
    if len(png) < 100 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        raise ValueError("invalid physical PNG input")
    width, height, depth, color_type, compression, filtering, interlace = struct.unpack(">IIBBBBB", png[16:29])
    if not (width > 64 and height > 64 and depth == 8 and color_type in (2, 6)
            and (compression, filtering, interlace) == (0, 0, 0)):
        raise ValueError("unexpected Chromium viewport PNG format")
    # Every PNG filter predicts zero for the first pixel in the first scanline.
    # Read only that prefix to distinguish the known rendered page from a browser error or blank viewport.
    prefix = b""
    decoder = zlib.decompressobj()
    offset = 8
    while offset + 12 <= len(png):
        size = struct.unpack_from(">I", png, offset)[0]
        end = offset + 8 + size
        if end + 4 > len(png):
            raise ValueError("truncated Chromium viewport PNG")
        if png[offset + 4:offset + 8] == b"IDAT":
            try:
                prefix += decoder.decompress(png[offset + 8:end], 4 - len(prefix))
            except zlib.error as exc:
                raise ValueError("invalid compressed viewport pixels") from exc
            if len(prefix) == 4:
                break
        offset = end + 4
    if len(prefix) != 4 or prefix[0] > 4 or prefix[1:] != bytes.fromhex(background):
        raise ValueError("physical screenshot does not show the built fixture page")
    return {"sha256": hashlib.sha256(png).hexdigest(), "bytes": len(png),
            "width": width, "height": height, "pageBackground": "#" + background}


class LocalModel(ThreadingHTTPServer):
    def __init__(self, build=False, browser_url=None, record_plan=False):
        super().__init__(("127.0.0.1", 0), Handler)
        self.bodies = []
        self.model_name = "inert"
        self.required_context = None
        self.forbidden_context = None
        self.ready_barrier = None
        self.first_request = None
        self.build_command = BUILD_CMD
        self.browser_url = browser_url
        self.image = None
        self.last_error = None
        self.denial = False
        self.record_plan = record_plan
        self.plan_seen = False
        self.build = build
        self.build_returned = False
        self.expected_attempts = (3 if build else 2) + int(bool(browser_url)) + int(record_plan)
        self.lock = threading.Lock()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/v1/chat/completions"

    def plan_step(self, body, plan):
        messages = body["messages"]
        digest = hashlib.sha256(json.dumps(plan, separators=(",", ":")).encode()).hexdigest()
        available = [tool.get("function", {}).get("name") for tool in body.get("tools", [])]
        if "recordPlan" not in available or any(name in available for name in ("todowrite", "todo")):
            raise ValueError("unexpected native planning tool catalog")
        snapshot = None
        marker = "Work-order snapshot (data)\n"
        for message in messages:
            if message.get("role") != "user":
                continue
            content = message.get("content", "")
            parts = [content] if isinstance(content, str) else [p.get("text", "") for p in content if isinstance(p, dict)]
            for part in parts:
                if marker in part:
                    snapshot, _ = json.JSONDecoder().raw_decode(part.rsplit(marker, 1)[-1])
        if not isinstance(snapshot, dict):
            raise ValueError("physical model request lacks a work-order capsule")
        planned = [m for m in messages if m.get("role") == "tool" and m.get("tool_call_id") == PLAN_ID]
        if not planned:
            if snapshot.get("planRevision") != 0 or snapshot.get("planRef") is not None:
                raise ValueError("expected fresh plan revision on first model request")
            return {"tool_calls": [{"index": 0, "id": PLAN_ID, "type": "function",
                    "function": {"name": "recordPlan", "arguments": json.dumps(plan)}}]}, "tool_calls"
        if ("Recorded plan revision 1 sha256:" + digest not in str(planned[-1].get("content"))
                or snapshot.get("planRevision") != 1 or snapshot.get("planRef") != "sha256:" + digest):
            raise ValueError("next physical model request lacks the committed plan and its acknowledgement")
        self.plan_seen = True

    def reply(self, body):
        if body.get("model") != self.model_name or body.get("stream") is not True:
            raise ValueError("unexpected model or wire protocol")
        if self.ready_barrier is not None and self.first_request is None:
            import time
            opened = time.monotonic_ns()
            try:
                self.ready_barrier.wait(timeout=8)
            except threading.BrokenBarrierError:
                raise ValueError("second physical branch request did not enter before provider deadline") from None
            self.first_request = [opened,time.monotonic_ns()]
        if getattr(self,"home_observer",None):
            self.home_observer(body)
        if self.forbidden_context and self.forbidden_context in json.dumps(body.get("messages", [])):
            raise ValueError("historical message leaked into a new provider request")
        if self.required_context and (self.required_context not in json.dumps(body.get("messages", [])) or
                                      "sobol.portable-context.v1" not in json.dumps(body.get("messages", []))):
            raise ValueError("fresh model request lacks the portable checkpoint context")
        messages = body["messages"]
        if getattr(self,"resume_ready",False) and any(m.get("role")=="user" and "SOBOL_CONTINUE_EXISTING" in str(m.get("content")) for m in messages):
            self.resume_observed=True
            return {"content":"SOBOL_NATIVE_OK SOBOL_RESUME_COMPLETE"}, "stop"
        if self.record_plan:
            step = self.plan_step(body, PLAN)
            if step is not None:
                return step
        tool_messages = [m for m in messages if m.get("role") == "tool" and m.get("tool_call_id") == CALL_ID]
        if tool_messages:
            output = json.dumps(tool_messages[-1].get("content", "")).lower()
            # Other errors (unknown tool, invalid params, unavailable worker) cannot prove a Sobol denial.
            if "sobol tool admission denied" not in output:
                raise ValueError("expected Sobol admission denial in the native tool response")
            self.denial = True
            return {"content": FINAL}, "stop"
        available = [t.get("function", {}).get("name") for t in body.get("tools", [])]
        if "shell" not in available:
            raise ValueError("native OpenCode did not advertise shell to the model")
        if not any("SOBOL_A1_FIXTURE" in json.dumps(m) for m in messages):
            raise ValueError("unexpected auxiliary request")
        allowed = [m for m in messages if m.get("role") == "tool" and m.get("tool_call_id") == BUILD_ID]
        tool = "shell"
        if self.build and not allowed:
            call_id, params = BUILD_ID, {"command": self.build_command}
        else:
            if self.build:
                if "SOBOL_BUILD_OK" not in json.dumps(allowed[-1].get("content")):
                    raise ValueError("approved build output missing from native tool result")
                self.build_returned = True
            observed = any(m.get("role") == "tool" and m.get("tool_call_id") == BROWSER_ID for m in messages)
            if self.browser_url and not observed:
                tool, call_id, params = "browser_screenshot", BROWSER_ID, {"url": self.browser_url}
                if tool not in available:
                    raise ValueError("native screenshot tool not advertised")
            else:
                if self.browser_url:
                    images = [x["image_url"]["url"] for m in messages
                              if m.get("role") == "user" and isinstance(m.get("content"), list)
                              for x in m["content"] if x.get("type") == "image_url"]
                    if len(images) != 1 or not images[0].startswith("data:image/png;base64,"):
                        raise ValueError("screenshot missing from physical model input")
                    png = base64.b64decode(images[0].split(",", 1)[1], validate=True)
                    self.image = check_viewport(png)
                call_id, params = CALL_ID, {"command": COMMAND}
        return {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {
            "name": tool, "arguments": json.dumps(params)
        }}]}, "tool_calls"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions" or self.client_address[0] != "127.0.0.1":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4_000_000:
                raise ValueError("unexpected request length")
            raw = self.rfile.read(size)
            with self.server.lock:
                self.server.bodies.append(hashlib.sha256(raw).hexdigest())
                if len(self.server.bodies) > self.server.expected_attempts:
                    raise ValueError("unexpected additional physical request")
                delta, finish = self.server.reply(json.loads(raw))
        except (KeyError, TypeError, ValueError) as error:
            self.server.last_error = str(error)
            self.send_error(400, str(error))
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        base = {"id": "chatcmpl-sobol", "object": "chat.completion.chunk", "created": 1, "model": self.server.model_name}
        for change, reason in (({"role": "assistant"}, None), (delta, None), ({}, finish)):
            choice = {"index": 0, "delta": change, "finish_reason": reason}
            self.wfile.write(("data: " + json.dumps({**base, "choices": [choice]}) + "\n\n").encode())
        usage = {"prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22}
        self.wfile.write(("data: " + json.dumps({**base, "choices": [], "usage": usage}) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")

