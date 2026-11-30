"""Copy a pinned, bounded signed reviewer archive into a durable Git evidence ref."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import zipfile

REPO = "dimkk/sobol5"
BRANCH = "recovery/h2-retained-review-packages"
API = "repos/" + REPO
ROOT = Path(__file__).parent


def require(ok, text):
    if not ok:
        raise ValueError(text)


def api(path, *, data=None, accept=None):
    command = ["gh", "api"]
    if accept:
        command.extend(["-H", "Accept: " + accept])
    if data is not None:
        command.extend(["--method", "POST", "--input", "-"])
    body = subprocess.check_output([*command, API+"/"+path], input=None if data is None else json.dumps(data).encode())
    return body if accept == "application/octet-stream" else json.loads(body)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_blob(ident):
    data = api("git/blobs/"+ident)
    return base64.b64decode(data["content"])


def main():
    request = json.loads((ROOT/"request.json").read_bytes())
    ident = str(int(request["id"]))
    artifact = api("actions/artifacts/"+ident)
    require(artifact["workflow_run"]["id"] == request["run"] and artifact["workflow_run"]["head_sha"] == request["harness"]
            and artifact["digest"] == "sha256:"+request["zip"] and artifact["name"] == request["name"]
            and not artifact["expired"] and 0 < artifact["size_in_bytes"] <= 8<<20, "unexpected Actions archive")
    blob = api("actions/artifacts/"+ident+"/zip", accept="application/octet-stream")
    require(sha(blob) == request["zip"] and len(blob) == artifact["size_in_bytes"], "wrong ZIP bytes")
    pairs = {}
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        for m in z.infolist():
            require("/" not in m.filename and m.filename not in pairs and m.file_size <= 8<<20 and
                    m.filename.endswith((".json",".pub")), "invalid member")
            pairs[m.filename] = z.read(m)
    require(sum(map(len,pairs.values())) <= 12<<20, "oversized package")
    require(sha(pairs["review.json"]) == request["review"] and sha(pairs["trust.json"]) == request["trust"], "review or trust mismatch")
    review = json.loads(pairs["review.json"])
    require(review["format"]=="sobol.h2-review-package.v1" and review["subject"]==request["subject"] and review["source"]==request["product"]
            and review["trust"]=={"path":"trust.json","sha256":request["trust"]}, "unexpected frozen subject")
    signed = {**review["receipts"], **review["evidence"]}
    require(set(pairs)==set(signed)|{"trust.json","review.json","reviewer.pub"} and
            all(sha(pairs[n])==v for n,v in signed.items()), "undeclared, modified or missing member")
    trust = json.loads(pairs["trust.json"])
    authority = trust["reviewers"][review["reviewer"]]
    require(set(authority["criteria"])==set(request["mandate"]) and authority["publicKey"].encode()==pairs["reviewer.pub"],"wrong reviewer")
    outcomes = {}
    for n in review["receipts"]:
        receipt = json.loads(pairs[n])
        body = receipt["body"]
        require(body["signer"]==review["reviewer"] and body["subject"]==request["subject"] and
                body["criterion"] in authority["criteria"] and body["criterion"] not in outcomes, "incorrect receipt scope")
        outcomes[body["criterion"]]=body["outcome"]
    require(outcomes==request["outcomes"], "unexpected outcomes")
    pairs["original-action.zip"]=blob
    target="recovery/retained-review-packages/"+request["subject"][:12]+"/"+ident+"/"
    expected = os.environ["GITHUB_SHA"]
    ref=api("git/ref/heads/"+BRANCH)["object"]["sha"]
    base=api("git/commits/"+ref)
    # The archival workflow never runs code from the captured archive.
    # Race with a later request is a conservative failure; an operator can retry.
    entries=[]
    for file,content in pairs.items():
        git=api("git/blobs",data={"encoding":"base64","content":base64.b64encode(content).decode()})["sha"]
        require(read_blob(git)==content,"independent object readback differs")
        entries.append({"path":target+file,"type":"blob","mode":"100644","sha":git})
    root=api("git/trees",data={"base_tree":base["tree"]["sha"],"tree":entries})["sha"]
    if root!=base["tree"]["sha"]:
        commit=api("git/commits",data={"message":"Preserve independently re-read review "+ident+" for "+request["subject"][:12],
                                      "parents":[ref],"tree":root})["sha"]
        subprocess.check_call(["gh","api","--silent","--method","PATCH",API+"/git/refs/heads/"+BRANCH,"-f","sha="+commit,"-F","force=false"])
    else:
        commit=ref
    for e in entries:
        bypath=api("contents/"+e["path"]+"?ref="+commit)
        require(bypath["sha"]==e["sha"],"stored path changed")
    print(json.dumps({"commit":commit,"path":target,"rawArchive":request["zip"],"review":request["review"],
                      "trust":request["trust"],"outcomes":outcomes,"files":len(entries),"capture":expected},sort_keys=True))


if __name__ == "__main__":
    main()
