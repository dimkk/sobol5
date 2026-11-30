"""Exercise the stock OpenCode loop with an explicitly registered deterministic model."""
import argparse
import base64
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading


@dataclass
class DeterministicProvider:
    selection: str
    config: dict
    prompt: str
    response: str
    request_digests: list
    offered_tools: set
    image_digests: list
    tool_result_digests: list
    alternate_selection: str | None = None
    received: list = field(default_factory=list)


PRIMARY_PROVIDER = "release-witness-provider"
PRIMARY_MODEL = "release-witness-model"


@contextmanager
def deterministic_provider(seed, *, reply_to_request=None, alternate_model=None):
    """Start the ordinary single fixture endpoint immediately, as before."""
    if alternate_model is not None and (not isinstance(alternate_model, str) or not alternate_model or alternate_model == PRIMARY_MODEL):
        raise ValueError("the alternate deterministic model must be distinct")
    models = (PRIMARY_MODEL,) if alternate_model is None else (PRIMARY_MODEL, alternate_model)
    with _receivers(seed, [(PRIMARY_PROVIDER, models)], reply_to_request) as (config, count, witness, start):
        if alternate_model:
            witness.alternate_selection = PRIMARY_PROVIDER + "/" + alternate_model
        start()
        yield witness


@contextmanager
def deferred_providers(seed, reply_to_request=None):
    """Reserve both ports without listening. start_providers() activates the pair exactly once.

    config is the ordinary OpenCode profile for OPENCODE_CONFIG_CONTENT. provider_count()
    is the number of physical HTTP POSTs received at either port, including denied ones.
    Each selection is a model on its actual configured receiver. The ordinary installed
    T3 provider instance for both selections is opencode.
    """
    providers = [(PRIMARY_PROVIDER, (PRIMARY_MODEL,)),
                 ("release-witness-provider-secondary", ("release-witness-model-secondary",))]
    with _receivers(seed, providers, reply_to_request) as context:
        context[2].alternate_selection = providers[1][0] + "/" + providers[1][1][0]
        yield context


@contextmanager
def _receivers(seed, providers, reply_to_request):
    if not isinstance(seed, str) or not seed:
        raise ValueError("supply a nonempty receiver seed")
    sequence = threading.Lock()
    question = "probe-" + hashlib.sha256(("question:" + seed).encode()).hexdigest()[:24]
    response = "reply-" + hashlib.sha256(("answer:" + seed).encode()).hexdigest()[:24]
    observed = []
    offered_tools = set()
    image_digests = []
    tool_result_digests = []
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            with sequence:
                event = {"providerId":self.server.provider_id,"port":self.server.server_port,"ordinal":len(received)+1}
                received.append(event)
            size = int(self.headers.get("content-length", "0"))
            if self.path != "/v1/chat/completions" or not 0 < size < 4_000_000:
                self.send_error(400)
                return
            raw = self.rfile.read(size)
            event["sha256"] = hashlib.sha256(raw).hexdigest()
            request = json.loads(raw)
            if request.get("model") not in self.server.model_ids or question not in json.dumps(request.get("messages", [])):
                self.send_error(422)
                return
            for tool in request.get("tools", []):
                name = tool.get("function", {}).get("name")
                if isinstance(name, str):
                    offered_tools.add(name)
            messages = request.get("messages", [])
            for message in messages:
                if message.get("role") == "tool":
                    tool_result_digests.append(hashlib.sha256(json.dumps(message.get("content"), sort_keys=True).encode()).hexdigest())
                content = message.get("content")
                if isinstance(content, list):
                    for part in content:
                        if not isinstance(part, dict):
                            continue
                        image_url = part.get("image_url")
                        url = image_url.get("url") if isinstance(image_url, dict) else image_url
                        if isinstance(url, str) and url.startswith("data:image/") and ";base64," in url:
                            image_digests.append(hashlib.sha256(base64.b64decode(url.split(";base64,", 1)[1], validate=True)).hexdigest())
            with sequence:
                observed.append(hashlib.sha256(raw).hexdigest())
                ordinal = len(observed)
                event["acceptedOrdinal"] = ordinal
            # The receiving test can choose a single actual tool from this request
            # and await its owner-controlled gate. A default witness returns text.
            selected = reply_to_request(request, ordinal) if reply_to_request is not None else None
            if isinstance(selected, dict):
                name, arguments = selected.get("name"), selected.get("arguments")
                offered = {t.get("function", {}).get("name") for t in request.get("tools", [])}
                if name not in offered or not isinstance(arguments, dict):
                    self.send_error(422)
                    return
                call = {"index":0,"id":"call-witness-" + str(ordinal),"type":"function",
                        "function":{"name":name,"arguments":json.dumps(arguments)}}
                frames = (({"role":"assistant"}, None), ({"tool_calls":[call]}, None), ({}, "tool_calls"))
            else:
                reply = response if selected is None else selected
                if not isinstance(reply, str):
                    self.send_error(422)
                    return
                frames = (({"role":"assistant"}, None), ({"content":reply}, None), ({}, "stop"))
            base = {"id":"chatcmpl-witness","object":"chat.completion.chunk","created":1,"model":request["model"]}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, finish in frames:
                item = dict(base, choices=[{"index":0,"delta":delta,"finish_reason":finish}])
                if finish:
                    item["usage"] = {"prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22}
                self.wfile.write(("data: " + json.dumps(item) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")


    package = "@opencode/ai/providers/openai-compatible"
    model_spec = {"name":"Deterministic receiver","variants":[],"package":package,
                  "limit":{"context":131072,"output":2048},
                  "capabilities":{"reasoning":{"supported":False},"tools":True,"input":["text","image"],"output":["text"]}}
    default = providers[0][0] + "/" + providers[0][1][0]
    config = {"model":default,"snapshots":False,"automations":False,"share":"disabled","update":"disable",
              "agents":{"title":{"disabled":True},"summary":{"disabled":True}},
              "policies":[{"action":"provider.use","resource":"*","effect":"deny"}],"providers":{}}
    witness = DeterministicProvider(default, config, question, response, observed, offered_tools, image_digests, tool_result_digests,
                                    received=received)
    servers, descriptors, threads = [], [], []
    activation = threading.Lock()
    state = "reserved"

    class LocalReceiver(ThreadingHTTPServer):
        allow_reuse_address = False

    with ExitStack() as cleanup:
        for provider_id, model_ids in providers:
            http = cleanup.enter_context(LocalReceiver(("127.0.0.1", 0), Handler, bind_and_activate=False))
            http.server_bind()
            http.provider_id, http.model_ids = provider_id, model_ids
            servers.append(http)
            url = f"http://127.0.0.1:{http.server_port}/v1"
            descriptors.append({"providerId":provider_id,"model":model_ids[0],"baseUrl":url,"port":http.server_port})
            config["policies"].append({"action":"provider.use","resource":provider_id,"effect":"allow"})
            config["providers"][provider_id] = {"name":"Local receiver","package":package,
                "settings":{"baseURL":url,"apiKey":"deterministic"},
                "models":{name:{**model_spec,"modelID":name} for name in model_ids}}

        def count():
            with sequence:
                return len(received)

        def start():
            nonlocal state
            with activation:
                if state not in ("reserved", "listening"):
                    raise RuntimeError("the local receiver context is closed")
                if state == "reserved":
                    try:
                        for http in servers:
                            http.server_activate()
                            thread = threading.Thread(target=http.serve_forever, kwargs={"poll_interval":0.05}, daemon=True)
                            thread.start()
                            threads.append((http,thread))
                    except BaseException:
                        state = "failed"
                        for http,thread in threads:
                            http.shutdown()
                            thread.join()
                        threads.clear()
                        for http in servers:
                            http.server_close()
                        raise
                    state = "listening"
                return [dict(d) for d in descriptors]

        try:
            yield config, count, witness, start
        finally:
            with activation:
                state = "closed"
                for http,thread in threads:
                    http.shutdown()
                    thread.join()


def verify(binary):
    binary = Path(binary).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="sobol-native-model-") as workspace, deterministic_provider(secrets.token_hex(16)) as witness:
        env = {"PATH":os.defpath,"HOME":workspace,"CI":"1","LANG":"C.UTF-8","NO_PROXY":"127.0.0.1,localhost",
               "XDG_CONFIG_HOME":workspace+"/config","XDG_STATE_HOME":workspace+"/state","XDG_CACHE_HOME":workspace+"/cache",
               "XDG_DATA_HOME":workspace+"/data","OPENCODE_DISABLE_MODELS_FETCH":"1","OPENCODE_DISABLE_AUTOUPDATE":"1",
               "OPENCODE_DISABLE_FFF":"1","OPENCODE_CONFIG_CONTENT":json.dumps(witness.config)}
        run = subprocess.run([binary,"run","--model",witness.selection,"--format","json",witness.prompt],cwd=workspace,
                             env=env,capture_output=True,text=True,timeout=120)
        if run.returncode or witness.response not in run.stdout or len(witness.request_digests) != 1:
            raise ValueError("native OpenCode deterministic inference failed: code=%d requests=%d stdout=%s stderr=%s" %
                             (run.returncode,len(witness.request_digests),run.stdout[-1200:],run.stderr[-1200:]))
    checksum = hashlib.sha256()
    with binary.open("rb") as exe:
        for block in iter(lambda: exe.read(1<<20), b""):
            checksum.update(block)
    return {"format":"sobol.native-opencode-inference.v1","status":"PASS","executableSha256":checksum.hexdigest(),
            "selection":witness.selection,"physicalRequests":len(witness.request_digests),
            "requestSha256":witness.request_digests[0],"replyObserved":True}


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary",type=Path)
    print(json.dumps(verify(parser.parse_args().binary),sort_keys=True))
