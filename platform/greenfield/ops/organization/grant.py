"""Issue one immutable native OpenCode provider launch grant to an explicit new order and budget."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
from urllib.parse import urlsplit

LOCAL_MODEL = "qwen3-vl-2b-instruct-q4km"

def identity(value):
    return hashlib.sha256(value.encode()).hexdigest()

def protected(path, *, directory=False):
    st=path.lstat()
    if ((not stat.S_ISDIR(st.st_mode) if directory else not stat.S_ISREG(st.st_mode))
            or st.st_uid!=os.getuid() or st.st_mode & 0o077):
        raise ValueError("owner-only launch directory and files required")
    return path

def issue(directory, model, intent, receipt=None, *, home_delivery=None):
    directory=Path(directory)
    if not directory.is_absolute():
        raise ValueError("private launch directory must be absolute")
    directory.mkdir(mode=0o700,exist_ok=True)
    protected(directory,directory=True)
    required = {"workOrderId", "providerInstanceId", "generation", "commandId", "threadId", "workerId",
                "criteriaDigest", "artifactDigest", "maxModelAttempts", "fixtureUrl", "allowedCommands"}
    optional = {"browserUrl", "planEnabled", "visibleTranscript", "completionEnabled"}
    if not isinstance(intent, dict) or not required <= intent.keys() <= required | optional:
        raise ValueError("fresh intent has missing or unknown fields")
    def matches(key, pattern):
        return isinstance(intent[key], str) and re.fullmatch(pattern, intent[key]) is not None
    ids = ("providerInstanceId", "threadId", "commandId")
    if (not matches("workOrderId", r"s5\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{2,54}")
            or not all(matches(key, r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}") for key in ids)
            or (model not in ("inert", "inert-alt") and not (model == LOCAL_MODEL and os.environ.get("SOBOL_LOCAL_MODEL") == LOCAL_MODEL))):
        raise ValueError("unsupported branch order, provider or model")
    provider = intent["providerInstanceId"]
    commands = intent["allowedCommands"]
    if (type(intent["generation"]) is not int or not 1 <= intent["generation"] <= 2**53-1
            or type(intent["maxModelAttempts"]) is not int or not 1 <= intent["maxModelAttempts"] <= 1000
            or not isinstance(commands, list) or len(commands) > 32
            or any(not isinstance(c,str) or not 1 <= len(c) <= 2048 or "\x00" in c for c in commands)
            or not all(matches(k, r"[0-9a-f]{64}") for k in ("criteriaDigest", "artifactDigest", "workerId"))
            or intent.get("planEnabled", True) is not True or intent.get("visibleTranscript", True) is not True):
        raise ValueError("invalid worker, command list or budget")
    if "completionEnabled" in intent and (intent["completionEnabled"] is not True or intent.get("planEnabled") is not True):
        raise ValueError("completion requires explicit plan and completion grants")
    for key, suffix in (("fixtureUrl", "/v1/chat/completions"), ("browserUrl", "/")):
        if key in intent and (not matches(key, r"http://127\.0\.0\.1:[1-9][0-9]{0,4}" + suffix)
                              or not urlsplit(intent[key]).port):
            raise ValueError("unsupported loopback endpoint")
    if receipt is not None and (not isinstance(receipt,dict) or receipt.get("schema")!="sobol.workspace-materialization.v1" or
          any(receipt.get(k)!=intent[k] for k in ("workOrderId","workerId","generation"))):
        raise ValueError("workspace receipt scope mismatch")
    key=identity(provider)
    runtime=directory/(key+".runtime")
    runtime.mkdir(mode=0o700,exist_ok=True)
    protected(runtime,directory=True)
    target=directory/(key+".json")
    with tempfile.NamedTemporaryFile(dir=directory,mode="w",encoding="utf8") as tmp:
        token=secrets.token_hex(32)
        envelope={"schema":"sobol.provider-launch.v1","model":model,"intent":{**intent,"credentialDigest":identity(token)},
                  "workerToken":token,"workspaceReceipt":receipt}
        if home_delivery is not None:
            if ((home_delivery.get("order"), home_delivery.get("provider"), home_delivery.get("generation")) !=
                    (intent["workOrderId"], provider, intent["generation"])):
                raise ValueError("home delivery scope mismatch")
            envelope["homeDelivery"] = home_delivery
        encoded = json.dumps(envelope, ensure_ascii=False).encode("utf8")
        if len(encoded) > 65536:
            raise ValueError("private launch grant exceeds native size limit")
        tmp.write(encoded.decode("utf8"))
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name,target)
        except FileExistsError:
            old=json.loads(protected(target).read_text())
            expected={**envelope,"workerToken":old.get("workerToken")}
            if not isinstance(expected["workerToken"],str) or not re.fullmatch(r"[0-9a-f]{64}",expected["workerToken"]):
                raise ValueError("invalid prior grant")
            expected["intent"]={**intent,"credentialDigest":identity(expected["workerToken"])}
            if old!=expected:
                raise ValueError("provider instance already has a different immutable grant")
        # Close the temporary hard link before the T3 profile is enabled.
    parent_fd=os.open(directory,os.O_DIRECTORY|os.O_RDONLY)
    try:
        os.fsync(parent_fd)
    finally:
        os.close(parent_fd)
    return {"provider":provider,"order":intent["workOrderId"],"thread":intent["threadId"],
            "worker":intent["workerId"],"maxModelAttempts":intent["maxModelAttempts"],"model":model}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory",type=Path)
    p.add_argument("model",choices=("inert","inert-alt",LOCAL_MODEL))
    p.add_argument("fresh_intent",type=Path)
    p.add_argument("--workspace-receipt",type=Path)
    a=p.parse_args()
    record=issue(a.directory,a.model,json.loads(a.fresh_intent.read_bytes()),
                 json.loads(protected(a.workspace_receipt).read_bytes()) if a.workspace_receipt else None)
    print(json.dumps(record,sort_keys=True))
