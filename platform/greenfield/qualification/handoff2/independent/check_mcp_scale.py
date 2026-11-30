"""Prove the detached reviewer rejects five altered copies of the installed MC-30 journal."""
import base64
import copy
import gzip
import hashlib
import json
from pathlib import Path
import sys

from review_mcp import evaluate


def controls(path):
    with gzip.open(path,"rb") as source:
        rows = json.load(source)
    positive = evaluate("MC-30",rows,None)
    refused = []
    for fault in ("traffic","fixed-cut","artifact-size","duplicate-id","git-object"):
        altered = copy.deepcopy(rows)
        if fault == "traffic":
            next(r for r in altered if r["action"] == "large-context-coverage")["modelRequestsAfter"] += 1
        elif fault == "git-object":
            next(r for r in altered if r["action"] == "native.artifact-retained")["receipt"]["inputs"][0]["oid"] = "0"*40
        else:
            op = "artifact.get" if fault == "artifact-size" else "organization.get"
            wire = next(r for r in altered if r.get("op") == op)
            rpc = json.loads(base64.b64decode(wire["bodyBase64"],validate=True))
            data = rpc["result"]["structuredContent"]
            if fault == "fixed-cut":
                data["readPoint"]["commitSeq"] += 1
            elif fault == "artifact-size":
                data["data"]["artifact"]["sizeBytes"] -= 1
            else:
                data["data"]["entities"][1] = data["data"]["entities"][0]
            body = json.dumps(rpc,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()
            wire.update(bodyBase64=base64.b64encode(body).decode(),byteLength=len(body),sha256=hashlib.sha256(body).hexdigest())
        try:
            evaluate("MC-30",altered,None)
        except ValueError as exc:
            refused.append({"fault":fault,"reason":str(exc)})
        else:
            raise AssertionError("detached reviewer accepted " + fault)
    return {"checks":positive,"refused":refused}


if __name__ == "__main__":
    print(json.dumps(controls(Path(sys.argv[1])),sort_keys=True))
