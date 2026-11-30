"""Exercise the stock OpenCode loop with an explicitly registered deterministic model."""
import argparse
import base64
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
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


@contextmanager
def deterministic_provider(seed, *, reply_to_request=None, alternate_model=None):
    """Yield the native transport configuration and observed request hashes for one local receiver."""
    if not isinstance(seed, str) or not seed:
        raise ValueError("supply a nonempty receiver seed")
    model = "release-witness-model"
    provider = "release-witness-provider"
    if alternate_model is not None and (not isinstance(alternate_model,str) or
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}",alternate_model) or alternate_model==model):
        raise ValueError("invalid additional deterministic model ID")
    models = (model, alternate_model) if alternate_model is not None else (model,)
    observed_lock = threading.Lock()
    question = "probe-" + hashlib.sha256(("question:" + seed).encode()).hexdigest()[:24]
    response = "reply-" + hashlib.sha256(("answer:" + seed).encode()).hexdigest()[:24]
    observed = []
    offered_tools = set()
    image_digests = []
    tool_result_digests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            size = int(self.headers.get("content-length", "0"))
            if self.path != "/v1/chat/completions" or not 0 < size < 4_000_000:
                self.send_error(400)
                return
            raw = self.rfile.read(size)
            request = json.loads(raw)
            requested_model = request.get("model")
            if requested_model not in models or question not in json.dumps(request.get("messages", [])):
                self.send_error(422)
                return
            request_tools, request_images, request_results = set(), [], []
            for tool in request.get("tools", []):
                name = tool.get("function", {}).get("name")
                if isinstance(name, str):
                    request_tools.add(name)
            messages = request.get("messages", [])
            for message in messages:
                if message.get("role") == "tool":
                    request_results.append(hashlib.sha256(json.dumps(message.get("content"), sort_keys=True).encode()).hexdigest())
                content = message.get("content")
                if isinstance(content, list):
                    for part in content:
                        if not isinstance(part, dict):
                            continue
                        image_url = part.get("image_url")
                        url = image_url.get("url") if isinstance(image_url, dict) else image_url
                        if isinstance(url, str) and url.startswith("data:image/") and ";base64," in url:
                            request_images.append(hashlib.sha256(base64.b64decode(url.split(";base64,", 1)[1], validate=True)).hexdigest())
            with observed_lock:
                observed.append(hashlib.sha256(raw).hexdigest())
                offered_tools.update(request_tools)
                image_digests.extend(request_images)
                tool_result_digests.extend(request_results)
                ordinal = len(observed)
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
            base = {"id":"chatcmpl-witness-"+str(ordinal),"object":"chat.completion.chunk","created":1,"model":requested_model}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, finish in frames:
                item = dict(base, choices=[{"index":0,"delta":delta,"finish_reason":finish}])
                if finish:
                    item["usage"] = {"prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22}
                self.wfile.write(("data: " + json.dumps(item) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")


    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        model_spec = {"name":"Deterministic receiver","modelID":model,"variants":[],
                      "package":"@opencode/ai/providers/openai-compatible","limit":{"context":131072,"output":2048},
                      "capabilities":{"reasoning":{"supported":False},"tools":True,"input":["text","image"],"output":["text"]}}
        config = {"model":provider + "/" + model,"snapshots":False,"automations":False,"share":"disabled","update":"disable",
                  "agents":{"title":{"disabled":True},"summary":{"disabled":True}},
                  "policies":[{"action":"provider.use","resource":"*","effect":"deny"},
                              {"action":"provider.use","resource":provider,"effect":"allow"}],
                  "providers":{provider:{"name":"Local receiver","package":"@opencode/ai/providers/openai-compatible",
                                  "settings":{"baseURL":f"http://127.0.0.1:{http.server_port}/v1","apiKey":"deterministic"},
                                  "models":{key:{**model_spec,"modelID":key} for key in models}}}}
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        try:
            yield DeterministicProvider(provider + "/" + model, config, question, response, observed, offered_tools, image_digests, tool_result_digests,
                                        provider+"/"+alternate_model if alternate_model else None)
        finally:
            http.shutdown()
            worker.join()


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
