"""Independently assess an immutable workspace and sign the native review tuple."""
import argparse
import base64
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "acceptance"))
from freeze import canonical, publish_once, sha
from verify import load_inputs, openssl

CRITERIA = {"version": 1, "criteria": [{"id": "sobol.workspace-checksum-health.v1"}]}


def observation(entries):
    def regular(name, maximum):
        item = entries.get(name)
        if not isinstance(item, dict) or set(item) != {"type", "executable", "base64"} or item["type"] != "file":
            raise ValueError("health scope requires an ordinary file")
        content = base64.b64decode(item["base64"], validate=True)
        if len(content) > maximum:
            raise ValueError("file exceeds qualified health profile")
        return content
    payload = sha(regular("payload.bin", 1 << 20))
    observed = None
    if "payload.sha256" in entries:
        checksum = regular("payload.sha256", 1024)
        if re.fullmatch(rb"[0-9a-f]{64}\n", checksum) and not entries["payload.sha256"]["executable"]:
            observed = checksum[:-1].decode("ascii")
    protected = {p: v for p, v in entries.items() if p != "payload.sha256"}
    return {"format": "sobol.workspace-checksum-health.v1", "payloadSha256": payload,
            "protectedSha256": sha(canonical(protected)), "observedSha256": observed}


def evaluate(store, binding):
    entries = load_inputs(store, binding, CRITERIA)
    if len(canonical({"format": "sobol.snapshot.v1", "entries": entries})) > 262144:
        raise ValueError("frozen workspace exceeds the native child input profile")
    data = observation(entries)
    state = "accepted" if data["payloadSha256"] == data["observedSha256"] else "repair"
    return {"format": "sobol.verdict.v1", "binding": binding, "decision": state, "evidence": data}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("issue", "check"))
    for field in ("store", "tuple", "key", "receipt"):
        p.add_argument(field, type=Path)
    a = p.parse_args()
    body = evaluate(a.store, json.loads(a.tuple.read_bytes()))
    if a.action == "issue":
        signature = openssl(canonical(body), a.key)
        publish_once(a.receipt, canonical({"body": body, "signature": base64.b64encode(signature).decode("ascii")}))
    else:
        record = json.loads(a.receipt.read_bytes())
        openssl(canonical(body), a.key, base64.b64decode(record["signature"], validate=True))
        if body != record["body"]:
            raise ValueError("independent health evidence differs")
    print(body["decision"])


if __name__ == "__main__":
    main()
