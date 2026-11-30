"""Witness an actual stock OpenCode file tool call through the deterministic provider."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from native_inference import deterministic_provider


def verify(binary):
    binary = Path(binary).resolve(strict=True)
    seed = secrets.token_hex(16)
    expected = "received-" + hashlib.sha256(seed.encode()).hexdigest()
    offered = {}
    with tempfile.TemporaryDirectory(prefix="sobol-native-tool-") as tmp:
        root = Path(tmp)
        target = root / "results" / "answer.txt"
        target.parent.mkdir()
        def select_request(request, index):
            if index != 1:
                return None
            for declaration in request.get("tools", []):
                function = declaration["function"]
                schema = function["parameters"]
                keys = set(schema.get("properties", {}))
                offered[function["name"]] = sorted(keys)
                by_path = keys.intersection({"filePath", "path", "file_path", "filename"})
                by_content = keys.intersection({"content", "contents", "text"})
                if "write" in function["name"].lower() and len(by_path) == 1 and len(by_content) == 1:
                    return {"name": function["name"], "arguments": {by_path.pop(): str(target), by_content.pop(): expected}}
                if function["name"] == "apply_patch" and "patchText" in keys:
                    return {"name":"apply_patch", "arguments":{"patchText":"*** Begin Patch\n*** Add File: results/answer.txt\n+"+expected+"\n*** End Patch"}}
            return "No writable workspace tool was offered"
        with deterministic_provider(seed, reply_to_request=select_request) as witness:
            cfg = witness.config
            env = {"PATH":os.defpath,"HOME":tmp,"CI":"1","LANG":"C.UTF-8","NO_PROXY":"127.0.0.1,localhost",
                   "XDG_CONFIG_HOME":tmp+"/config","XDG_STATE_HOME":tmp+"/state","XDG_CACHE_HOME":tmp+"/cache",
                   "XDG_DATA_HOME":tmp+"/data","OPENCODE_DISABLE_MODELS_FETCH":"1","OPENCODE_DISABLE_AUTOUPDATE":"1",
                   "OPENCODE_DISABLE_FFF":"1","OPENCODE_CONFIG_CONTENT":json.dumps(cfg)}
            run = subprocess.run([binary,"run","--model",witness.selection,"--format","json",witness.prompt],
                                 cwd=root,env=env,capture_output=True,text=True,timeout=120)
            if run.returncode or not target.is_file() or target.read_text().strip()!=expected or len(witness.request_digests)<2:
                raise RuntimeError("Native tool witness failed: rc=%s tools=%s requests=%s stderr=%s stdout=%s" %
                    (run.returncode,offered,len(witness.request_digests),run.stderr[-800:],run.stdout[-1600:]))
            return {"physicalRequests":len(witness.request_digests),"toolResultObserved":bool(witness.tool_result_digests),
                    "sha256":hashlib.sha256(target.read_bytes()).hexdigest()}


if __name__=="__main__":
    print(json.dumps(verify(sys.argv[1]),sort_keys=True))
