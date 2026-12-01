"""Save exact Actions artifacts in an unpublished evidence draft and read back every byte."""
import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path

REPO = "dimkk/sobol5"
API = f"repos/{REPO}"
REQUEST = json.loads(Path(__file__).with_name("candidate-request.json").read_text())
SOURCE = REQUEST["source"]
RUN = int(REQUEST["run"])
if not len(SOURCE) == 40 or any(c not in "0123456789abcdef" for c in SOURCE) or RUN < 1:
    raise ValueError("invalid archival subject")
TAG = f"evidence-only-h2-{SOURCE[:8]}-{RUN}"
TITLE = f"H2 raw Actions evidence · {SOURCE[:8]} · HOLD"
BODY = "Private draft for exact-byte retention. H2 qualification is incomplete. No release, installation approval, cutover, or owner acceptance."


def api(*args):
    return json.loads(subprocess.check_output(["gh", "api", *args]))


def download(endpoint, path, accept="application/vnd.github+json"):
    for attempt in range(5):
        with path.open("wb") as stream:
            result = subprocess.run(["gh", "api", "-H", "Accept: " + accept, endpoint], stdout=stream, stderr=subprocess.PIPE)
        if result.returncode == 0:
            return
        error = result.stderr.decode(errors="replace")
        transient = any(s in error for s in ("HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504", "unexpected EOF", "timeout"))
        if not transient or attempt == 4:
            raise RuntimeError(f"{endpoint}: {error.strip()}")
        time.sleep(2 ** attempt)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(value, message):
    if not value:
        raise ValueError(message)


def draft_id():
    releases = api("--paginate", "--slurp", f"{API}/releases?per_page=100")
    matches = [r for page in releases for r in page if r["tag_name"] == TAG]
    require(len(matches) <= 1, "ambiguous archive tag")
    if matches:
        release = matches[0]
    else:
        release = api("-X", "POST", f"{API}/releases", "-f", f"name={TITLE}", "-f", f"body={BODY}",
                      "-f", f"target_commitish={os.environ['GITHUB_SHA']}", "-f", f"tag_name={TAG}", "-F", "draft=true",
                      "-F", "prerelease=true", "-f", "make_latest=false")
    require(release["draft"] and release["prerelease"] and release["tag_name"] == TAG
            and release["name"] == TITLE, "unexpected evidence draft")
    capture = release["target_commitish"]
    require(len(capture) == 40 and all(c in "0123456789abcdef" for c in capture), "expected immutable capture commit")
    if capture == SOURCE:
        return release["id"]
    request = json.loads(subprocess.check_output(["gh", "api", "-H", "Accept: application/vnd.github.raw+json",
                         f"{API}/contents/recovery/h2-candidate-archive/candidate-request.json?ref={capture}"]))
    require(request["source"] == SOURCE and request["run"] == RUN, "capture commit points at another product run")
    return release["id"]


def save_asset(release_id, path, expected):
    release = api(f"{API}/releases/{release_id}")
    require(release["draft"] and release["tag_name"] == TAG, "cannot write outside the unpublished archival draft")
    matches = [a for a in release["assets"] if a["name"] == path.name]
    require(len(matches) <= 1, "ambiguous asset")
    if matches:
        asset = matches[0]
    else:
        name = urllib.parse.quote(path.name, safe="")
        asset = api("-X", "POST", "-H", "Content-Type: application/octet-stream", "--input", str(path),
                    f"https://uploads.github.com/{API}/releases/{release_id}/assets?name={name}")
    require(asset["size"] == path.stat().st_size and asset["state"] == "uploaded", f"size/state {path.name}")
    if asset.get("digest"):
        require(asset["digest"] == "sha256:" + expected, f"release digest {path.name}")
    returned = path.with_suffix(".readback")
    download(f"{API}/releases/assets/{asset['id']}", returned, "application/octet-stream")
    require(returned.stat().st_size == path.stat().st_size and digest(returned) == expected, f"readback {path.name}")
    returned.unlink()
    print(f"readback_verified {path.name} {asset['id']} sha256:{expected}", flush=True)
    return asset["id"]


def capture_snapshot():
    checkpoints={i["id"]:i for i in REQUEST.get("artifacts",[])}
    run=api(f"{API}/actions/runs/{RUN}")
    expected_workflow = REQUEST.get("workflow", "Linux candidate")
    require(run["head_sha"]==SOURCE and run["name"]==expected_workflow,"unexpected source workflow")
    pages=api("--paginate","--slurp",f"{API}/actions/runs/{RUN}/artifacts?per_page=100")
    inventory={}
    for page in pages:
        for a in page["artifacts"]:
            require(not a["expired"] and re.fullmatch(r"[A-Za-z0-9_-]{1,150}",a["name"]) and
                    re.fullmatch(r"sha256:[a-f0-9]{64}",a["digest"]),"unexpected/expired source artifact")
            item={"id":a["id"],"name":a["name"],"bytes":a["size_in_bytes"],"zip":a["digest"][7:],"sha":SOURCE,"run":RUN}
            if item["id"] in checkpoints:
                pinned=checkpoints[item["id"]]
                require(all(pinned[k]==value for k,value in item.items()),"external raw archive pin differs")
                item.update(pinned)
            inventory[item["id"]]=item
    require(set(checkpoints)<=set(inventory),"externally pinned artifact missing")
    return [inventory[k] for k in sorted(inventory)]


def inspect_native(item,path):
    with zipfile.ZipFile(path) as archive:
        delivery=json.loads(archive.read("delivery.json"))
        member="sobol-engineering-linux-x64.tar.gz"
        require(delivery["format"]=="sobol.offline-delivery.v1" and archive.getinfo(member).file_size==delivery["tarBytes"],
                "unexpected native delivery")
        native={"generation":delivery["generation"],"extractor":delivery["extractorSha256"]}
        require(all(re.fullmatch(r"[a-f0-9]{64}",v) for v in native.values()) and
                hashlib.sha256(archive.read("extract_kit.py")).hexdigest()==native["extractor"],"native extractor")
        if "delivery" in item:
            require(item["delivery"]==native,"external delivery pin mismatch")
        item["delivery"]=native
        with archive.open(member) as input_tar,tarfile.open(fileobj=input_tar,mode="r|gz") as tar:
            closures=[hashlib.sha256(tar.extractfile(n).read()).hexdigest() for n in tar if n.name=="generation/runtime.json"
                      and n.isfile() and n.size<32<<20]
        require(closures==[native["generation"]],"generation differs from actual installed tar member")
        expected=[member,delivery["tarSha256"]]
        require(item.get("payload",expected)==expected,"external runtime tar pin mismatch")
        item["payload"]=expected


def previous_readbacks(release,items,root):
    assets=api(f"{API}/releases/{release}")["assets"]
    verified={}
    for asset in assets:
        if not re.fullmatch(r"verified-inventory-[a-f0-9]{16}[.]json",asset["name"]):
            continue
        require(asset["state"]=="uploaded" and asset["size"]<8<<20,"unexpected retained inventory")
        path=root/f"prior-{asset['id']}.json"
        download(f"{API}/releases/assets/{asset['id']}",path,"application/octet-stream")
        require(path.stat().st_size==asset["size"] and asset["digest"]=="sha256:"+digest(path),"old inventory mismatch")
        data=json.loads(path.read_bytes())
        require(data["archiveDraftId"]==release,"incorrect archive history")
        for entry in data["artifacts"]:
            if entry["sha"]==SOURCE and entry["run"]==RUN:
                verified[entry["id"]]=(entry["zip"],asset["id"])
    return {i["id"]:verified[i["id"]][1] for i in items if i["id"] in verified and verified[i["id"]][0]==i["zip"]}


def describe_repair(item, archive):
    if not REQUEST.get("repairSubject") or not re.fullmatch(r"h2-installed-repair-(api|mcp|office)-[1-9][0-9]*", item["name"]):
        return
    # Retain timeout, partial, corrupt, and misbound worlds as original negative evidence.
    expected = REQUEST["repairSubject"]
    try:
        original = json.loads(archive.read("receipt.json"))
        lineage = json.loads(archive.read("reuse-source.json"))
        if not isinstance(original, dict) or not isinstance(lineage, dict):
            raise ValueError("invalid objects")
        if (not all(lineage.get(k) == expected[k] for k in ("source", "exportRun", "subject", "manifest"))
                or lineage.get("verifierSource") != SOURCE or str(lineage.get("verifierRun")) != str(RUN)
                or lineage.get("variant") != item["name"].split("-")[3]
                or original.get("runtimeSha256") != expected["runtime"] or original.get("generation") != expected["generation"]):
            raise ValueError("different receiver subject")
    except (KeyError, ValueError, UnicodeError) as fault:
        item["receiverObservation"] = {"disposition":"hold","fault":type(fault).__name__,
            "receiptPresent":"receipt.json" in archive.namelist(),"lineagePresent":"reuse-source.json" in archive.namelist()}
        for name in ("supervisor.log", "reviewer-control.log"):
            if name not in archive.namelist():
                continue
            with archive.open(name) as stream:
                log = stream.read(1024 * 1024).decode(errors="replace")
            frames = re.findall(r'File "[^"\n]*/([A-Za-z0-9_]+[.]py)", line ([0-9]+)', log)
            markers = ("offline runtime ended or timed out before grade-a",
                       "offline runtime ended or timed out before grade-b", "installed verifier returned HOLD",
                       "Operation not permitted", "Permission denied", "No such file or directory",
                       "Connection refused", "Address already in use", "timed out", "Killed")
            item["receiverObservation"][name] = {"frames":frames[-3:], "knownMessages":[m for m in markers if m in log]}
        item["receiverObservation"]["inventory"] = [s for s in archive.namelist() if re.fullmatch(r'(?:public/)?[a-z][a-z0-9-]{0,60}[.](?:json|log)', s)]
        print("verified_receiver_observation", item["name"], json.dumps(item["receiverObservation"],sort_keys=True), flush=True)
        return
    observations = original.get("completed") if isinstance(original.get("completed"), list) else original.get("verified", [])
    if not isinstance(observations, list):
        observations = []
    def safe_name(value):
        return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_.:-]{1,120}", value) else None
    phases = [safe_name(o.get("phase")) for o in observations if isinstance(o, dict)]
    approved = []
    for o in observations:
        if not isinstance(o, dict) or o.get("phase") != "installed-bounded-native-approval":
            continue
        command = o.get("matchedCommandItemId")
        exact = [x for x in o.get("exactCommandItems", []) if x.get("id") == command and x.get("providerTurnId") == o.get("providerTurnId")]
        approved.append({"expectedCommandSha256":o.get("expectedCommandSha256"),
                         "matchedParentOnSameTurn":bool(command and len(exact)==1 and o.get("approvalParentItemId")==command),
                         "exactTextMatch":o.get("exactTextMatch") is True})
    reason = original.get("reason")
    # Original text may contain caller-owned content. Print only fixed verifier messages.
    public_reasons = {
        "native approval does not identify the exact running producer attempt",
        "native approval does not identify the exact bounded fixture command",
        "installed T3 registry did not expose the selected stock deterministic model",
        "the canonical T3 work order failed following admission",
        "native attempt did not reach matching terminal run, attempt and Sobol budget settlement",
        "scoped T3 work failed before a fresh bound activation was observed",
        "work order requested an unplanned or repeated native permission",
    }
    source_line = original.get("line")
    item["receiverObservation"] = {"variant":lineage["variant"], "schema":safe_name(original.get("schema")),
        "phase":safe_name(original.get("phase")), "file":safe_name(original.get("file")),
        "line":source_line if isinstance(source_line, int) else None, "errorType":safe_name(original.get("errorType")),
        "reason":reason if reason in public_reasons else None,
        "reasonSha256":hashlib.sha256(reason.encode()).hexdigest() if isinstance(reason,str) else None,
        "verifiedPhases":[p for p in phases if p], "approvalObservations":approved}
    print("verified_receiver_observation", item["name"], json.dumps(item["receiverObservation"],sort_keys=True), flush=True)

def original_jobs():
    pins = REQUEST.get("jobOutcomes", [])
    if not pins:
        return []
    jobs = api("--paginate", "--slurp", f"{API}/actions/runs/{RUN}/attempts/1/jobs?per_page=100")
    observed = {}
    for page in jobs:
        for j in page["jobs"]:
            require(j["run_id"] == RUN and j["head_sha"] == SOURCE and j["status"] == "completed", "wrong receiver job")
            observed[j["id"]] = {"id":j["id"], "name":j["name"], "conclusion":j["conclusion"],
                                 "failedSteps":[step["name"] for step in j["steps"] if step["conclusion"] == "failure"]}
    require(len(pins) == len(observed) and all(observed.get(p["id"]) == p for p in pins), "job outcome checkpoint differs")
    return [observed[k] for k in sorted(observed)]


def main():
    items = capture_snapshot()
    job_outcomes = original_jobs()
    request_id = hashlib.sha256(json.dumps(items,sort_keys=True,separators=(",",":")).encode()).hexdigest()[:16]
    require(items and all(x["sha"] == SOURCE and x["run"] == RUN for x in items), "mixed source/run")
    release_id = draft_id()
    print(f"unpublished_draft_id {release_id}", flush=True)
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        previous = previous_readbacks(release_id,items,root)
        if len(previous)==len(items):
            print("all existing raw archives previously re-read",json.dumps(previous,sort_keys=True))
            return
        snapshot=items
        items=[i for i in items if i["id"] not in previous]
        worker=next((i for i in snapshot if i["name"]=="offline-worker-image"),None)
        worker_checksum=None
        if worker:
            summary=root/"worker-summary.zip"
            download(f"{API}/actions/artifacts/{worker['id']}/zip",summary)
            require(digest(summary)==worker["zip"] and summary.stat().st_size==worker["bytes"],"wrong OCI receiver receipt")
            with zipfile.ZipFile(summary) as z:
                restored=json.loads(z.read("worker-oci-receipt.json"))["restore"]
                worker_checksum=restored["archiveSha256"]
                require(restored["architecture"]=="amd64" and re.fullmatch(r"[a-f0-9]{64}",worker_checksum),"wrong OCI receipt")
        receipts = root / f"raw-action-receipts-{request_id}.zip"
        with zipfile.ZipFile(receipts, "w", compression=zipfile.ZIP_STORED) as packed:
            for item in items:
                meta = api(f"{API}/actions/artifacts/{item['id']}")
                run = meta["workflow_run"]
                require(run["id"] == item["run"] and run["head_sha"] == item["sha"] and meta["name"] == item["name"]
                        and meta["digest"] == "sha256:" + item["zip"] and meta["size_in_bytes"] == item["bytes"],
                        f"Actions source identity {item['id']}")
                path = root / f"{item['sha'][:8]}_{item['run']}_{item['id']}_{item['name']}.zip"
                download(f"{API}/actions/artifacts/{item['id']}/zip", path)
                require(path.stat().st_size == item["bytes"] and digest(path) == item["zip"], f"ZIP {item['id']}")
                if item["name"]=="engineering-runtime-linux-x64":
                    inspect_native(item,path)
                if item["name"]=="engineering-worker-oci-linux-x64":
                    require(worker_checksum is not None,"missing independent aggregate OCI receipt")
                    expected=["worker.oci.tar",worker_checksum]
                    require(item.get("payload",expected)==expected,"external OCI tar pin mismatch")
                    item["payload"]=expected
                if REQUEST.get("repairSubject") and item["name"].startswith("h2-installed-repair-"):
                    with zipfile.ZipFile(path) as archive:
                        describe_repair(item,archive)
                if "payload" in item or item["bytes"] > 32 << 20:
                    if "payload" in item:
                        member, checksum = item["payload"]
                        with zipfile.ZipFile(path) as archive, archive.open(member) as stream:
                            require(hashlib.file_digest(stream, "sha256").hexdigest() == checksum, f"payload {member}")
                        if "delivery" in item:
                            with zipfile.ZipFile(path) as archive:
                                delivery = json.loads(archive.read("delivery.json"))
                                require(delivery["tarSha256"] == checksum and delivery["generation"] == item["delivery"]["generation"]
                                        and delivery["tarBytes"] == archive.getinfo(member).file_size
                                        and delivery["extractorSha256"] == item["delivery"]["extractor"]
                                        and hashlib.sha256(archive.read("extract_kit.py")).hexdigest() == delivery["extractorSha256"],
                                        "installed delivery differs from externally pinned runtime, generation or extractor")
                    item["releaseAssetId"] = save_asset(release_id, path, item["zip"])
                else:
                    with zipfile.ZipFile(path) as archive:
                        require(archive.testzip() is None, f"receipt ZIP {item['id']}")
                    with path.open("rb") as f:
                        packed.writestr(zipfile.ZipInfo(path.name, date_time=(2026, 11, 30, 0, 0, 0)), f.read())
                    item["memberInReceiptPack"] = path.name
                path.unlink()
        manifest = root / f"verified-inventory-{request_id}.json"
        manifest.write_text(json.dumps({"status": "HOLD", "archiveDraftId": release_id, "sourceJobOutcomes": job_outcomes,
                            "receiptPackAssetId": save_asset(release_id, receipts, digest(receipts)),
                            "receiptPackSha256": digest(receipts), "previouslyReadBack": previous, "artifacts": items}, indent=2) + "\n")
        save_asset(release_id, manifest, digest(manifest))


if __name__ == "__main__":
    main()
