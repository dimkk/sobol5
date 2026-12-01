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
    scope = REQUEST.get("scope", "complete")
    require(scope in {"complete", "installation-bytes", "issued-assessment", "pressure-profile", "signed-pressure", "visual-profile", "signed-cold-transfer", "reviewed-dcdc-assessment", "normal-signed-pressure"}, "unknown archival scope")
    if scope == "normal-signed-pressure":
        expected = {"id": 15461033820, "name": "h2-pressure-supplement-1", "bytes": 12513,
                    "zip": "506f4f1205f15951c1a230435be1179ccbee9f6277c8ade196392fad02550d1f",
                    "sha": "dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb", "run": 46586012995}
        require(REQUEST["artifacts"] == [expected] and SOURCE == expected["sha"] and RUN == expected["run"]
                and expected_workflow == "Linux candidate" and run["path"] == ".github/workflows/candidate.yml"
                and run["event"] == "push" and run["head_branch"] == "qualification/offline-bundle",
                "different original normal pressure assessment")
        job = api(f"{API}/actions/jobs/142464344901")
        artifact = api(f"{API}/actions/artifacts/{expected['id']}")
        steps = {step["name"]: step["conclusion"] for step in job["steps"]}
        require(job["run_id"] == RUN and job["head_sha"] == SOURCE and job["run_attempt"] == run["run_attempt"] == 1
                and job["name"] == "handoff2-pressure-supplement / supplement"
                and job["status"] == "completed" and job["conclusion"] == "success"
                and steps.get("Verify the installed pressure counterexample and append it to the original assessment") == "success"
                and job["started_at"] <= artifact["created_at"] <= job["completed_at"],
                "different pressure signer, attempt or issue time")
        return [inventory[expected["id"]]]
    if scope == "reviewed-dcdc-assessment":
        ids = list(checkpoints.values())
        require(expected_workflow == "Handoff 2 detached assessment" and run["path"] == ".github/workflows/h2-dcdc-assessment.yml"
                and run["head_branch"] == "qualification/h2-dcdc-assessment" and run["event"] == "push"
                and run["status"] == "completed" and run["conclusion"] == "success" and len(ids) == 1
                and (ids[0]["name"] == "h2-dcdc-assessment-"+str(run["run_attempt"]) or
                     (RUN == 46596423377 and SOURCE == "69172fb282e55dca14a5f0694c5829b415829fc9"
                      and run["run_attempt"] == 1 and REQUEST["artifacts"] == [{
                          "id":15461667128,"name":"h2-dcdc-assessment-with-pressure-1","bytes":25486,
                          "zip":"7fc7d8b1a72a22f16d3511ee1f6a9548a3fb206d51ce9b2eb9c82ff26e55f41a",
                          "sha":SOURCE,"run":RUN}])) and ids[0]["bytes"] <= 4 << 20,
                "unexpected independent dcdc assessment")
        return [inventory[ids[0]["id"]]]
    if scope == "signed-cold-transfer":
        attempt = run["run_attempt"]
        names = {name+"-"+str(attempt) for name in ("h2-cutover-target", "h2-cutover-portable", "h2-cutover-source",
                  "h2-cutover-activated", "h2-installed-donor", "h2-installed-receiver", "installed-clean-life05-review")}
        require(run["path"] == ".github/workflows/h2-frozen-lifecycle-transfer.yml" and run["event"] == "push"
                and run["status"] == "completed" and run["conclusion"] == "success"
                and expected_workflow == "Clean installed lifecycle transfer" and len(checkpoints) == len(names)
                and {i["name"] for i in checkpoints.values()} == names and all(i["bytes"] <= 4 << 20 for i in checkpoints.values()),
                "different cold-transfer host, evidence set or signer")
        return [inventory[k] for k in sorted(checkpoints)]
    if scope in {"pressure-profile", "signed-pressure", "visual-profile"}:
        # Keep the original load measurement and the independently issued review on their separate producer refs.
        pipeline, artifact_name, workflow_path = {
            "visual-profile": ("Linux candidate", "installed-office-browser-visual", ".github/workflows/candidate.yml"),
            "pressure-profile": ("Linux candidate", "installed-office-browser-pressure", ".github/workflows/candidate.yml"),
            "signed-pressure": ("Review original 95848 Office pressure measurement", "h2-pressure-95848-independent",
                                ".github/workflows/h2-pressure-95848-replay.yml"),
        }[scope]
        require(run["path"] == workflow_path and expected_workflow == pipeline and run["event"] == "push"
                and len(checkpoints) == 1 and next(iter(checkpoints.values()))["name"] == artifact_name
                and all(i["bytes"] <= 4 << 20 for i in checkpoints.values()), "different pressure artifact or workflow")
        return [inventory[k] for k in checkpoints]
    if scope == "issued-assessment":
        required = {"h2-release-assessment", "h2-installed-repair-api-1", "h2-installed-repair-mcp-1",
                    "h2-installed-repair-office-1", "h2-installed-repair-parity-1"}
        require(len(checkpoints) == len(required) and {i["name"] for i in checkpoints.values()} == required,
                "issued assessment retention requires the frozen gate and its three original repair worlds and parity")
        return [inventory[k] for k in sorted(checkpoints)]
    if scope == "installation-bytes":
        required = {"engineering-runtime-linux-x64", "engineering-worker-oci-linux-x64",
                    "offline-worker-image", "h2-release-subject"}
        require(len(checkpoints) == len(required) and {i["name"] for i in checkpoints.values()} == required,
                "early retention requires all four explicitly pinned installation artifacts")
        return [inventory[k] for k in sorted(checkpoints)]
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

def main():
    items = capture_snapshot()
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
                if item["id"] == 15461667128 and REQUEST.get("scope") == "reviewed-dcdc-assessment":
                    with zipfile.ZipFile(path) as archive:
                        coordinates = archive.read("input-coordinates.json")
                        origin = json.loads(coordinates)
                        roots = {n:hashlib.sha256(archive.read(n+".json")).hexdigest()
                                 for n in ("assessment","manifest")}
                    require(hashlib.sha256(coordinates).hexdigest() == "36152f2f90d7a4a0d153d2d9de80d9cce8804d0ea23f82da1513b6fbe704b052"
                            and roots == {"assessment":"4209330e11acf8a974cac5542f047e05144a74fe5f6b4df229b4c92b958bb089",
                                          "manifest":"3d1ffc160b3b4c016162ae3de929f8c5c58c3e1da47a832a95a113040ffb804e"}
                            and origin["source"] == "dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb"
                            and origin["subject"] == "23769b84692de34ec5749617a25ef475cb8ce17e902efb39f7bc4d85a0039e22",
                            "different cumulative assessment or original coordinates")
                    item["assessmentIndex"] = {**roots, "subject":origin["subject"], "candidate":origin["source"],
                        "candidateDraftId":464351485, "inputCoordinatesSha256":hashlib.sha256(coordinates).hexdigest(),
                        "installedObservation":origin["installedObservation"], "installedReceipt":origin["installedReceipt"],
                        "signedPressureArchive":origin["signedPressureArchive"]}
                if item["name"]=="engineering-runtime-linux-x64":
                    inspect_native(item,path)
                if item["name"]=="engineering-worker-oci-linux-x64":
                    require(worker_checksum is not None,"missing independent aggregate OCI receipt")
                    expected=["worker.oci.tar",worker_checksum]
                    require(item.get("payload",expected)==expected,"external OCI tar pin mismatch")
                    item["payload"]=expected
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
        manifest.write_text(json.dumps({"status": "HOLD", "archiveDraftId": release_id,
                            "receiptPackAssetId": save_asset(release_id, receipts, digest(receipts)),
                            "receiptPackSha256": digest(receipts), "previouslyReadBack": previous, "artifacts": items}, indent=2) + "\n")
        save_asset(release_id, manifest, digest(manifest))


if __name__ == "__main__":
    main()
