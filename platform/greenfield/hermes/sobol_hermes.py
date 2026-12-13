"""Managed Hermes ACP profile. The agent loop and ACP event projection are upstream Hermes.

T3 supplies a fresh Office capability as transport metadata on each prompt. The
agent sees only admitted tools and their results. No general shell, independent
scheduler, provider credentials or user plugins are loaded into this process.
"""
import asyncio
import contextlib
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import re
import socket
import stat
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
SHIM_DIGEST = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
PROFILE_BYTES = (ROOT / "profile.json").read_bytes()
PROFILE = json.loads(PROFILE_BYTES)
# Only the trusted launcher can select a registered alternative. Its digest
# covers the base endpoint and limits plus the extra model and effort.
INSTANCE = "sobol-hermes"
if __name__ == "__main__" and sys.argv[1:]:
    release = json.loads((ROOT / "release.json").read_bytes())
    base = hashlib.sha256(PROFILE_BYTES).hexdigest()
    if len(sys.argv) != 2 or release["profile"] != base:
        raise SystemExit("Invalid Hermes installation")
    for item in release.get("profiles", []):
        pin = json.dumps([base, item["model"], item["effort"]], separators=(",", ":")).encode()
        if sys.argv[1] == "sobol-hermes-" + hashlib.sha256(pin).hexdigest()[:16]:
            PROFILE_BYTES = pin
            INSTANCE = sys.argv[1]
            PROFILE.update(model=item["model"], effort=item["effort"])
            break
    else:
        raise SystemExit("Unknown Hermes profile")
MODEL = PROFILE["model"]
ROUTE = PROFILE["endpoint"]
if not MODEL or not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/v1/chat/completions", ROUTE or ""):
    raise SystemExit("Configure the local Hermes inference route before starting this provider")
os.umask(0o077)
os.environ.clear()
HOME = tempfile.TemporaryDirectory(prefix="t3-hermes-")
os.environ.update(HOME=HOME.name, HERMES_HOME=HOME.name, LANG="C.UTF-8")
os.chdir(HOME.name)
logging.disable(logging.CRITICAL)

# In this fixed runtime, incidental Python clients (including auxiliary clients)
# cannot connect or fork a process. Only post() can open a socket. This guard is
# deliberately not a substitute for OS-level isolation of untrusted Python code.
_gate = threading.local()


def guard(event, args):
    if event in {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "socket.sendto"}:
        raise PermissionError("Managed runtime cannot spawn helpers or send datagrams")
    if event in {"socket.connect", "socket.getaddrinfo"}:
        target = args[1][:2] if event == "socket.connect" else args[:2]
        if target != getattr(_gate, "target", None):
            raise PermissionError("No direct network access in a managed turn")


sys.addaudithook(guard)
import acp
from acp import schema
import httpx
from acp_adapter.server import HermesACPAgent
from acp_adapter.session import SessionManager
from run_agent import AIAgent
from tools.registry import registry


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def require(ok):
    if not ok:
        raise ValueError("Managed Hermes request refused")


@contextlib.contextmanager
def post(url, wire, headers, timeout, turn=None):
    target = urlsplit(url)
    require(target.scheme == "http" and target.hostname in {"127.0.0.1", "::1"} and
            target.port and not target.username and not target.password and not target.query and not target.fragment)
    conn = http.client.HTTPConnection(target.hostname, target.port, timeout=timeout)
    try:
        try:
            _gate.target = (target.hostname, target.port)
            conn.connect()
        finally:
            _gate.target = None
        # A dropped connection never results in a transparent second POST.
        conn.auto_open = False
        if turn:
            turn.socket = conn.sock
            turn.live()
        conn.request("POST", target.path, body=wire, headers={"Content-Type": "application/json", **headers})
        with conn.getresponse() as response:
            yield response
    finally:
        if turn:
            turn.socket = None
        conn.close()


def verified_tool_receipt(response, expected):
    # Only the writer's exact negative receipt permits another attempt. Generic
    # refusals, ambiguous responses and lost acknowledgements terminate the turn.
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs))
        return obj

    require(response.status in (200, 403) and response.headers.get_content_type() == "application/json")
    raw = response.read(65537)
    require(len(raw) <= 65536 and response.length in (None, 0))
    receipt = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    require(isinstance(receipt, dict) and type(receipt.get("allowed")) is bool and
            type(receipt.get("generation")) is int)
    match = (dict(expected, allowed=False, error="tool_forbidden") if response.status == 403
             else dict(expected, allowed=True, phase="reserved"))
    require(receipt == match)
    return receipt


class Turn:
    def __init__(self, grant, session):
        require(isinstance(grant, dict) and grant.get("nativeSession") == session and
                grant["instanceId"] == INSTANCE and grant["shimDigest"] == SHIM_DIGEST and
                grant["model"] == MODEL and grant["effort"] == PROFILE["effort"] and
                grant["profileDigest"] == hashlib.sha256(PROFILE_BYTES).hexdigest())
        require(re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\]):[1-9][0-9]{0,4}/api/sobol/v1/admit", grant["endpoint"]))
        require(re.fullmatch(r"[a-f0-9]{64}", grant["bearer"]) and
                re.fullmatch(r"Bearer [a-zA-Z0-9_-]{32,128}", grant["mcpAuthorization"]))
        self.grant = grant
        self.native = dict(rootSession=session, sessionID=session, model=MODEL, turnAttempt=grant["turnAttempt"])
        self.wall = min(PROFILE["wallMs"], grant.get("maxWallMs", 600000))
        self.deadline = time.monotonic() + self.wall / 1000
        self.lock = threading.Lock()
        self.stopped = self.failed = False
        self.socket = self.mcp_session = self.plan = self.resume = None
        self.logical = {}
        self.settled = 0
        self.tools = {}

    def live(self):
        require(not self.failed and not self.stopped and time.monotonic() < self.deadline)

    def stop(self):
        self.stopped = True
        sock = self.socket
        if sock:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def admit(self, kind, *, expected_tool=None, **data):
        if kind != "office.model.settle":
            self.live()
        with post(self.grant["endpoint"], encode(dict(self.native, kind=kind, **data)),
                  {"Authorization": "Bearer " + self.grant["bearer"]}, 5) as response:
            if expected_tool is not None:
                require(kind == "office.tool.reserve")
                return verified_tool_receipt(response, expected_tool)
            require(response.status == 200)
            result = json.loads(response.read(65536))
            require(result.get("allowed") is True)
            return result

    def rpc(self, method, params):
        self.live()
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if method != "notifications/initialized":
            msg["id"] = str(uuid4())
        headers = {"Accept": "application/json, text/event-stream", "Authorization": self.grant["mcpAuthorization"]}
        if self.mcp_session:
            headers.update({"Mcp-Session-Id": self.mcp_session, "Mcp-Protocol-Version": "2025-06-18"})
        url = self.grant["endpoint"].split("/api/")[0] + "/mcp"
        with post(url, encode(msg), headers, 15, self) as response:
            if "id" not in msg:
                require(response.status in (200, 202, 204))
                return
            require(response.status == 200)
            if method == "initialize":
                self.mcp_session = response.getheader("Mcp-Session-Id")
            if response.headers.get_content_type() == "text/event-stream":
                for line in response:
                    if line.startswith(b"data:"):
                        answer = json.loads(line[5:])
                        if answer.get("id") == msg["id"]:
                            break
                else:
                    raise ValueError("Missing MCP response")
            else:
                answer = json.loads(response.read(4 << 20))
            require(answer.get("jsonrpc") == "2.0" and answer.get("id") == msg["id"] and "error" not in answer)
            return answer["result"]

    def setup(self):
        welcome = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "sobol-hermes", "version": "1"}})
        require(welcome["protocolVersion"] == "2025-06-18")
        self.rpc("notifications/initialized", {})
        allowed = set(self.grant["tools"])
        cursor = None
        for _ in range(32):
            page = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            for tool in page["tools"]:
                name = tool["name"]
                if name in allowed and re.fullmatch(r"sobol_[a-z0-9_]+", name):
                    require(name not in self.tools)
                    self.tools[name] = dict(name=name, description=tool["description"], parameters=tool["inputSchema"])
            cursor = page.get("nextCursor")
            if not cursor:
                break
        require(not cursor and self.tools and self.tools.keys() == allowed)
        if self.grant.get("managedWorkPlan"):
            self.tools["record_work_plan"] = {
                "name": "record_work_plan", "description": "Record steps and their acceptance checks.",
                "parameters": {"type": "object", "required": ["steps"], "properties": {"steps": {
                    "type": "array", "items": {"type": "object", "required": ["text", "verify"],
                    "properties": {"text": {"type": "string"}, "verify": {"type": "string"}}}}}}}
            for name, description in [("read_workspace", "Read an approved input file at the workspace root."),
                                      ("write_result", "Create an approved new text file under results/.")]:
                properties = {"filename": {"type": "string"}}
                if name == "write_result":
                    properties["content"] = {"type": "string"}
                self.tools[name] = dict(name=name, description=description, parameters={
                    "type": "object", "properties": properties, "required": list(properties), "additionalProperties": False})
        for name, tool in self.tools.items():
            registry.register(name=name, toolset="sobol_office", schema=tool, handler=self.handler(name))

    def workspace(self, name, args):
        # The workspace comes from T3's issued identity, never from a model path.
        thread = self.grant["thread"]
        require(re.fullmatch(r"[a-f0-9-]{36}", thread))
        filename = args["filename"]
        writing = name == "write_result"
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", filename))
        require(set(args) == ({"filename", "content"} if writing else {"filename"}))
        if writing:
            data = args["content"].encode()
            require(0 < len(data) <= 65536)
        invocation = str(uuid4())
        expected = dict(thread=thread, sessionID=self.native["sessionID"],
                        workOrderId=self.grant["workOrderId"], generation=self.grant["generation"],
                        turnAttempt=self.native["turnAttempt"], context=self.plan["context"],
                        invocation=invocation, actionDigest=hashlib.sha256(encode([name, filename])).hexdigest(),
                        eventId="managed-tool." + hashlib.sha256(
                            encode([thread, self.native["turnAttempt"], invocation])).hexdigest())
        receipt = self.admit("office.tool.reserve", expected_tool=expected, context=self.plan["context"],
                             invocation=invocation, tool=name, input={"filename": filename})
        if receipt["allowed"] is False:
            return {"ok": False, "error": "tool_forbidden", "eventId": receipt["eventId"]}
        self.live()
        directory = os.O_DIRECTORY | os.O_NOFOLLOW
        with contextlib.ExitStack() as stack:
            parent = os.open(ROOT.parent, directory)
            stack.callback(os.close, parent)
            for part in ["work-orders", thread]:
                parent = os.open(part, directory, dir_fd=parent)
                stack.callback(os.close, parent)
                info = os.fstat(parent)
                require(info.st_uid == os.getuid() and info.st_mode & 0o077 == 0)
            if writing:
                with contextlib.suppress(FileExistsError):
                    os.mkdir("results", 0o700, dir_fd=parent)
                folder = os.open("results", directory, dir_fd=parent)
                stack.callback(os.close, folder)
                fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
                with os.fdopen(fd, "wb") as stream:
                    require(stream.write(data) == len(data))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.fsync(folder)
            else:
                fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                stack.callback(os.close, fd)
                info = os.fstat(fd)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 65536)
                data = os.read(fd, 65537)
                require(len(data) == info.st_size and os.fstat(fd).st_ctime_ns == info.st_ctime_ns)
        reply = {"filename": filename, "digest": hashlib.sha256(data).hexdigest()}
        if not writing:
            reply["content"] = data.decode()
        return reply

    def handler(self, name):
        def invoke(args, **kwargs):
            with self.lock:
                try:
                    self.live()
                    require(name in self.tools and self.settled > 0)
                    if name in {"write_result", "read_workspace"}:
                        reply = self.workspace(name, args)
                    elif name == "record_work_plan":
                        reply = self.admit("office.plan.record", context=self.plan["context"],
                                           expectedDigest=self.plan["digest"], expectedRevision=self.plan["revision"],
                                           callID=kwargs.get("tool_call_id") or str(uuid4()), plan=args)
                    else:
                        result = self.rpc("tools/call", {"name": name, "arguments": args})
                        reply = result.get("structuredContent", result.get("content"))
                        if (name == "sobol_scope_resume" and isinstance(reply, dict) and not result.get("isError")
                                and reply.get("schemaVersion") == "sobol.office-mcp.v1" and reply.get("error") is None
                                and reply.get("status") in {"accepted", "succeeded"}
                                and reply.get("audit", {}).get("operation") == "scope.resume"
                                and reply.get("audit", {}).get("channel") == "mcp"
                                and args.get("requestId") == reply.get("requestId")):
                            self.resume = (reply["operationId"], kwargs.get("tool_call_id"))
                    return encode(reply).decode()
                except Exception:
                    self.failed = True
                    self.agent.hard_interrupt()
                    return '{"ok":false,"error":"Office did not confirm the action"}'
        return invoke

    def ack(self, kind, attempt, **usage):
        result = self.admit("office.model." + kind, **attempt, **usage)
        expected = {key: attempt[key] for key in ("attemptID", "logicalID", "bodyDigest")}
        expected.update({key: self.grant[key] for key in ("workOrderId", "generation", "turnAttempt")})
        require(result == dict(allowed=True, **expected))

    def prepare(self, request):
        self.live()
        require(request.method == "POST" and str(request.url) == ROUTE)
        body = json.loads(request.read())
        require(body["model"] == MODEL and body.get("n", 1) == 1 and body.get("messages"))
        require(all(tool["function"]["name"] in self.tools for tool in body.get("tools", [])))
        body.pop("max_completion_tokens", None)
        body["max_tokens"] = PROFILE["maxOutput"]
        if PROFILE["effort"] != "none":
            body["reasoning_effort"] = PROFILE["effort"]
        else:
            body.pop("reasoning_effort", None)
        if body.get("stream"):
            body["stream_options"] = {"include_usage": True}
        extra = {}
        if self.grant.get("managedWorkPlan"):
            context = str(uuid4())
            captured = self.admit("office.plan.capture", context=context)
            require(captured["enabled"] and captured["context"] == context)
            self.plan = {key: captured[key] for key in ("context", "revision", "digest")}
            extra["planContext"] = self.plan
            body["messages"].insert(0, {"role": "system", "content": "Current work plan " +
                encode({key: captured[key] for key in ("revision", "steps", "requiresPlan")}).decode()})
        if self.resume:
            operation, call_id = self.resume
            self.resume = None
            if call_id and any(m.get("role") == "tool" and m.get("tool_call_id") == call_id for m in body["messages"]):
                extra["completedOfficeOperations"] = [operation]
        wire = encode(body)
        digest = hashlib.sha256(wire).hexdigest()
        attempt = dict(attemptID=str(uuid4()), logicalID=self.logical.setdefault(digest, str(uuid4())),
                       bodyDigest=digest, endpoint=ROUTE, requestKind="primary", maxInputTokens=PROFILE["maxInput"],
                       maxOutputTokens=PROFILE["maxOutput"], maxWallMs=self.wall, **extra)
        return wire, attempt, body.get("stream", False)

    def settle(self, attempt, usage):
        counts = {"inputTokens": usage["prompt_tokens"], "outputTokens": usage["completion_tokens"]}
        require(all(type(value) is int and 0 <= value <= attempt["max" + key[0].upper() + key[1:]]
                    for key, value in counts.items()))
        try:
            self.ack("settle", attempt, **counts)
        except (OSError, http.client.HTTPException):
            # Reconcile the original reservation. Never repeat the physical POST.
            self.ack("settle", attempt, **counts)
        self.settled += 1


class MeteredStream(httpx.SyncByteStream):
    def __init__(self, turn, request):
        self.turn, self.request = turn, request

    def __iter__(self):
        t = self.turn
        with t.lock:
            initial = t.settled
            try:
                wire, attempt, streaming = t.prepare(self.request)
                t.ack("reserve", attempt)
                with post(ROUTE, wire, {}, t.wall / 1000, t) as response:
                    require(response.status == 200)
                    if not streaming:
                        data = json.loads(response.read(8 << 20))
                        require(data["model"] == MODEL)
                        t.settle(attempt, data["usage"])
                        check_tools(data["choices"][0]["message"].get("tool_calls", []), t.tools)
                        yield encode(data)
                        return
                    require(response.headers.get_content_type() == "text/event-stream")
                    usage, names, terminal = None, {}, False
                    for line in response:
                        t.live()
                        if not line.startswith(b"data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == b"[DONE]":
                            require(terminal and usage)
                            t.settle(attempt, usage)
                            require(all(n in t.tools for n in names.values()))
                            yield b"data: [DONE]\n\n"
                            return
                        chunk = json.loads(payload)
                        require(chunk.get("model") == MODEL and "error" not in chunk)
                        if chunk.get("usage") is not None:
                            require(usage is None)
                            usage = chunk["usage"]
                        for choice in chunk["choices"]:
                            require(not terminal and choice["index"] == 0)
                            terminal = choice.get("finish_reason") is not None
                            for call in choice["delta"].get("tool_calls", []):
                                idx = call["index"]
                                names[idx] = names.get(idx, "") + (call["function"].get("name") or "")
                        yield b"data: " + payload + b"\n\n"
                    raise ValueError("No terminal model receipt")
            except Exception:
                t.failed = True
                raise
            finally:
                # The SDK normally closes the stream as soon as [DONE] arrives.
                if t.failed or t.settled == initial:
                    t.failed = True
                    t.agent.hard_interrupt()


def check_tools(calls, tools):
    require(all(call["function"]["name"] in tools for call in calls))


class Transport(httpx.BaseTransport):
    def __init__(self, agent):
        self.agent = agent

    def handle_request(self, request):
        t = self.agent.turn
        t.live()
        streaming = json.loads(request.read()).get("stream")
        content_type = "text/event-stream" if streaming else "application/json"
        return httpx.Response(200, headers={"Content-Type": content_type}, stream=MeteredStream(t, request))


class ManagedAgent(AIAgent):
    turn = None

    def _build_keepalive_http_client(self, *args, **kwargs):
        return httpx.Client(transport=Transport(self), trust_env=False, follow_redirects=False)


class ManagedSessions(SessionManager):
    def _make_agent(self, *, session_id, **kwargs):
        return ManagedAgent(session_id=session_id, model=MODEL, base_url=ROUTE.removesuffix("/chat/completions"),
                            api_key="local", provider="custom", api_mode="chat_completions",
                            platform="acp", quiet_mode=True, enabled_toolsets=["sobol_office"],
                            max_iterations=PROFILE["maxIterations"], max_tokens=PROFILE["maxOutput"],
                            skip_context_files=True, skip_memory=True, skip_background_review=True,
                            run_budget_seconds=PROFILE["wallMs"] / 1000, cwd=HOME.name)

    def _get_db(self):
        return None

    def _persist(self, state):
        # T3 owns the transcript. Only visible conversation text is retained for native resume.
        if not state.history:
            return
        path = self._path(state.session_id)
        visible = [{"role": m["role"], "content": m["content"]} for m in state.history
                   if m.get("role") in {"user", "assistant"} and isinstance(m.get("content"), str)]
        tmp = path.with_suffix("." + str(uuid4()))
        tmp.write_bytes(encode({"thread": state.agent.thread, "profile": state.agent.profile,
                                "shim": SHIM_DIGEST, "visible": visible}))
        tmp.replace(path)

    def _path(self, session_id):
        require(re.fullmatch(r"[a-f0-9-]{36}", session_id))
        directory = ROOT / "sessions"
        directory.mkdir(mode=0o700, exist_ok=True)
        if INSTANCE != "sobol-hermes":
            directory = directory / INSTANCE
            directory.mkdir(mode=0o700, exist_ok=True)
        return directory / (session_id + ".json")

    def _restore(self, session_id):
        path = self._path(session_id)
        if not path.exists():
            return None
        saved = json.loads(path.read_bytes())
        require(saved.get("shim") == SHIM_DIGEST and saved.get("profile") == hashlib.sha256(PROFILE_BYTES).hexdigest())
        agent = self._make_agent(session_id=session_id)
        agent.thread, agent.profile = saved["thread"], saved["profile"]
        return self._install_state(session_id, agent, HOME.name, MODEL, saved["visible"], persist=False)


class ManagedACP(HermesACPAgent):
    active = None

    async def initialize(self, **kwargs):
        return schema.InitializeResponse(protocol_version=acp.PROTOCOL_VERSION,
            agent_info=schema.Implementation(name="hermes-agent", version="1.0.3"),
            agent_capabilities=schema.AgentCapabilities(load_session=True), auth_methods=[])

    async def _attach_session_mcp(self, *args, **kwargs):
        # T3 hands out only the current thread's MCP capability after writer admission.
        return None

    async def _session_response_fields(self, state, replay_verb=None):
        if replay_verb:
            await self._replay_session_history(state)
        return {"models": schema.SessionModelState(current_model_id=MODEL,
                available_models=[schema.ModelInfo(model_id=MODEL, name=MODEL)])}

    async def set_session_model(self, model_id, session_id, **kwargs):
        require(model_id == MODEL)
        return schema.SetSessionModelResponse()

    def _wire_turn_callbacks(self, state, *args):
        callbacks = super()._wire_turn_callbacks(state, *args)
        state.agent.reasoning_callback = None
        return callbacks

    async def cancel(self, session_id, **kwargs):
        if self.active and self.active.native["sessionID"] == session_id:
            self.active.stop()
        return await super().cancel(session_id, **kwargs)

    async def _finish_turn(self, state, session_id, conn, result, *args):
        if self.active.failed or result.get("failed") or result.get("failure_reason") or not self.active.settled:
            self.active.failed = True
            result = {"final_response": "", "messages": state.history, "interrupted": True}
        return await super()._finish_turn(state, session_id, conn, result, *args)

    async def prompt(self, prompt, session_id, **kwargs):
        if self.active is not None:
            raise acp.RequestError(-32001, "Another managed turn is active")
        try:
            turn = self.active = Turn(kwargs.get("sobol"), session_id)
            state = self.session_manager.get_session(session_id)
            require(state is not None and all(isinstance(item, schema.TextContentBlock) for item in prompt))
            agent = state.agent
            require(getattr(agent, "thread", turn.grant["thread"]) == turn.grant["thread"])
            require(getattr(agent, "profile", turn.grant["profileDigest"]) == turn.grant["profileDigest"])
            agent.thread, agent.profile = turn.grant["thread"], turn.grant["profileDigest"]
            await asyncio.to_thread(turn.setup)
            turn.agent = agent
            agent.turn = turn
            agent.tools = [{"type": "function", "function": definition} for definition in turn.tools.values()]
            agent.valid_tool_names = set(turn.tools)
            response = await self._run_prompt(prompt, session_id, literal=True)
            if turn.stopped:
                return schema.PromptResponse(stop_reason="cancelled")
            require(not turn.failed and turn.settled > 0)
            return response
        except Exception:
            raise acp.RequestError(-32002, "Hermes turn refused or awaiting reconciliation") from None
        finally:
            if self.active:
                self.active.stop()
            self.active = None


async def main():
    # Keep upstream diagnostics and provider error text out of the ACP byte stream.
    writer, reader = await acp.stdio_streams(limit=8 << 20)
    with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
        await acp.run_agent(ManagedACP(ManagedSessions()), input_stream=reader, output_stream=writer)


if __name__ == "__main__":
    asyncio.run(main())
