"""Exercise the stock OpenCode loop with an explicitly registered deterministic model."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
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


@contextmanager
def deterministic_provider(seed):
    """Yield the native transport configuration and observed request hashes for one local receiver."""
    if not isinstance(seed, str) or not seed:
        raise ValueError("supply a nonempty receiver seed")
    model = "release-witness-model"
    provider = "release-witness-provider"
    question = "probe-" + hashlib.sha256(("question:" + seed).encode()).hexdigest()[:24]
    response = "reply-" + hashlib.sha256(("answer:" + seed).encode()).hexdigest()[:24]
    observed = []
    offered_tools = set()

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
            if request.get("model") != model or question not in json.dumps(request.get("messages", [])):
                self.send_error(422)
                return
            for tool in request.get("tools", []):
                name = tool.get("function", {}).get("name")
                if isinstance(name, str):
                    offered_tools.add(name)
            observed.append(hashlib.sha256(raw).hexdigest())
            base = {"id":"chatcmpl-witness","object":"chat.completion.chunk","created":1,"model":model}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, finish in (({"role":"assistant"}, None), ({"content":response}, None), ({}, "stop")):
                item = dict(base, choices=[{"index":0,"delta":delta,"finish_reason":finish}])
                if finish:
                    item["usage"] = {"prompt_tokens": 17, "completion_tokens": 5, "total_tokens": 22}
                self.wfile.write(("data: " + json.dumps(item) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")


    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        model_spec = {"name":"Deterministic receiver","modelID":model,"variants":[],
                      "package":"@opencode/ai/providers/openai-compatible","limit":{"context":131072,"output":2048},
                      "capabilities":{"reasoning":{"supported":False},"tools":True,"input":["text"],"output":["text"]}}
        config = {"model":provider + "/" + model,"snapshots":False,"automations":False,"share":"disabled","update":"disable",
                  "agents":{"title":{"disabled":True},"summary":{"disabled":True}},
                  "policies":[{"action":"provider.use","resource":"*","effect":"deny"},
                              {"action":"provider.use","resource":provider,"effect":"allow"}],
                  "providers":{provider:{"name":"Local receiver","package":"@opencode/ai/providers/openai-compatible",
                                  "settings":{"baseURL":f"http://127.0.0.1:{http.server_port}/v1","apiKey":"deterministic"},
                                  "models":{model:model_spec}}}}
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        try:
            yield DeterministicProvider(provider + "/" + model, config, question, response, observed, offered_tools)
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
