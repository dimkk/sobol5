"""Retain Playwright's recorded actions and frames without credentials or response bodies."""
import hashlib
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
import zipfile


def redact(value):
    if isinstance(value,list):return [redact(v) for v in value]
    if not isinstance(value,dict):return value
    return {k:redact(v) for k,v in value.items() if k.lower() not in
            {"cookie","cookies","authorization","set-cookie","headers","extrahttpheaders","storageState".lower(),
             "httpcredentials","password","bootstrap","proxy"}}


def unpack(value):
    for key in ("s","n","b"):
        if key in value:return value[key]
    if value.get("v") in ("null","undefined"):return None
    if "a" in value:return [unpack(item) for item in value["a"]]
    if "o" in value:return {item["k"]:unpack(item["v"]) for item in value["o"]}
    raise ValueError("unexpected Playwright observation encoding")


def main(raw, secrets):
    # Auth cookies are removed structurally. Short preference flags such as "1"
    # carry no session authority and are not textual patterns in trace integers.
    secrets=[s for s in secrets if isinstance(s,str) and len(s)>=12]
    target = raw.with_name("browser.trace.zip")
    network, actions, frames, redactions = [], 0, 0, 0
    with zipfile.ZipFile(raw) as source, zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as result:
        for name in source.namelist():
            data = source.read(name)
            if name.endswith(".network"):
                for line in data.splitlines():
                    row=json.loads(line)
                    snapshot=row.get("snapshot",{})
                    req,resp=snapshot.get("request",{}),snapshot.get("response",{})
                    url=urlsplit(req.get("url",""))
                    if url.scheme in ("http","https"):
                        network.append({"scheme":url.scheme,"host":url.hostname,"port":url.port,"path":url.path,
                                        "method":req.get("method"),"status":resp.get("status")})
                continue
            if name.endswith(".trace"):
                entries=[]; witnesses={}
                for line in data.splitlines():
                    row=redact(json.loads(line))
                    if row.get("type")=="context-options":
                        for key in ("options","contextOptions"):
                            if isinstance(row.get(key),dict):
                                for field in ("storageState","extraHTTPHeaders","httpCredentials","proxy"):
                                    row[key].pop(field,None)
                    if row.get("type")=="before":
                        actions+=1
                        # Evaluate's arguments hold native setup data. The typed commands and
                        # results have their own receipt. Retain Playwright's action and timing.
                        if "evaluate" in str(row.get("method","")).lower():
                            params=row.pop("params",{})
                            expression=params.get("expression","")
                            kind=None
                            if "function sobolOfficeDomWitnessV1(" in expression:kind="dom"
                            if "new WebSocket(url)" in expression:
                                param=unpack(params["arg"]["value"])
                                if (param.get("tag")=="sobol.officeCommand" and param["payload"].get("operation")=="structure.change"
                                    and param["payload"]["input"]["args"].get("action")=="move"):kind="move"
                            if kind:
                                witnesses[row["callId"]]=kind
                                row["officeWitness"]=kind
                    if row.get("type")=="after" and "result" in row:
                        answer=row.pop("result")
                        kind=witnesses.get(row["callId"])
                        if kind and "value" in answer:
                            value=unpack(answer["value"])
                            row["officeDom" if kind=="dom" else "officeMove"]=json.loads(value) if kind=="dom" else value
                    entries.append(json.dumps(row,ensure_ascii=False,separators=(",",":")).encode())
                data=b"\n".join(entries)+b"\n"
                for key in secrets:
                    if key and key.encode() in data:
                        redactions+=data.count(key.encode())
                        data=data.replace(key.encode(),b"[REDACTED-CREDENTIAL]")
                for line in data.splitlines():json.loads(line)
            elif name.startswith("resources/") and data.startswith((b"\xff\xd8\xff",b"\x89PNG\r\n\x1a\n")):
                frames+=1
            else:
                continue
            if any(secret and secret.encode() in data for secret in secrets):
                raise ValueError("Credential appeared in the trace")
            result.writestr(name,data)
        compact=json.dumps(network,sort_keys=True,separators=(",",":")).encode()
        if any(secret and secret.encode() in compact for secret in secrets):
            raise ValueError("Credential appeared in network metadata")
        result.writestr("office-network.json",compact)
    raw.unlink()
    if not actions or not frames:
        raise ValueError("Browser trace did not record actions and frames")
    return {"name":target.name,"sha256":hashlib.sha256(target.read_bytes()).hexdigest(),
            "actions":actions,"screens":frames,"network":len(network),"credentialRedactions":redactions}


if __name__=="__main__":
    try:
        print(json.dumps(main(Path(sys.argv[1]),json.load(sys.stdin))))
    finally:
        Path(sys.argv[1]).unlink(missing_ok=True)
