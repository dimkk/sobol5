"""Inert, OpenAI-compatible endpoint for the native A1 check."""
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MARKER = "sobol-forbidden-marker"
COMMAND = "touch " + MARKER
CALL_ID = "sobol_denied_shell"
BUILD_ID = "sobol_allowed_build"
BUILD_CMD = "node build.mjs"
FINAL = "SOBOL_NATIVE_OK"


class LocalModel(ThreadingHTTPServer):
    def __init__(self, build=False):
        super().__init__(("127.0.0.1", 0), Handler)
        self.bodies = []
        self.denial = False
        self.build = build
        self.build_returned = False
        self.expected_attempts = 3 if build else 2
        self.lock = threading.Lock()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_port}/v1/chat/completions"

    def reply(self, body):
        if body.get("model") != "inert" or body.get("stream") is not True:
            raise ValueError("unexpected model or wire protocol")
        messages = body["messages"]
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
        if self.build and not allowed:
            call_id, command = BUILD_ID, BUILD_CMD
        else:
            if self.build:
                if "SOBOL_BUILD_OK" not in json.dumps(allowed[-1].get("content")):
                    raise ValueError("approved build output missing from native tool result")
                self.build_returned = True
            call_id, command = CALL_ID, COMMAND
        return {"tool_calls": [{"index": 0, "id": call_id, "type": "function", "function": {
            "name": "shell", "arguments": json.dumps({"command": command})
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
            self.send_error(400, str(error))
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        base = {"id": "chatcmpl-sobol", "object": "chat.completion.chunk", "created": 1, "model": "inert"}
        for change, reason in (({"role": "assistant"}, None), (delta, None), ({}, finish)):
            choice = {"index": 0, "delta": change, "finish_reason": reason}
            self.wfile.write(("data: " + json.dumps({**base, "choices": [choice]}) + "\n\n").encode())
        usage = {"prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22}
        self.wfile.write(("data: " + json.dumps({**base, "choices": [], "usage": usage}) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")

