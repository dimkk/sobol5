"""Read the installed LIFE-05 delivery from one original normal Actions run."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "ops/release"))
from assess import H2_PROFILE, object_record, require, sha, subject_fields, validate_h2_delivery

REPOSITORY = "dimkk/sobol5"
BASE = "repos/" + REPOSITORY + "/actions"
WORKFLOW = ".github/workflows/candidate.yml"
JOBS = {"native":"native", "worker":"worker", "offline":"independent-offline-install",
        "freeze":"handoff2-release-subject / freeze"}
PUBLICATIONS = {
    "runtime": ("engineering-runtime-linux-x64", "native", "Deliver the qualified engineering runtime"),
    "worker": ("engineering-worker-oci-linux-x64", "worker", "Deliver the qualified offline Node and Chromium OCI"),
    "frozen": ("h2-release-subject", "freeze", "Run actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02"),
}


def api(route):
    return json.loads(subprocess.check_output(["gh", "api", route], timeout=60))


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def delivery(origin, kind, destination, members, *, keep_zip=False):
    name = PUBLICATIONS[kind][0]
    original = origin["artifacts"][kind]
    require(original["name"] == name, "original name differs")
    route = f"{BASE}/artifacts/{original['id']}"
    meta = api(route)
    require(meta["id"] == original["id"] and meta["name"] == name and not meta["expired"]
            and meta["workflow_run"]["id"] == origin["originRun"] and meta["workflow_run"]["head_sha"] == origin["source"]
            and meta["size_in_bytes"] == original["zipBytes"] and meta["digest"] == "sha256:" + original["zipSha256"],
            "Actions artifact differs from the original")
    destination.mkdir()
    with tempfile.NamedTemporaryFile(dir=destination.parent) as archive:
        subprocess.run(["gh", "api", "--allow-escape-sequences", route + "/zip"], stdout=archive, check=True, timeout=600)
        require(archive.tell() == original["zipBytes"], "downloaded original has a different size")
        archive.seek(0)
        require(hashlib.file_digest(archive, "sha256").hexdigest() == original["zipSha256"], "original ZIP digest mismatch")
        with zipfile.ZipFile(archive) as bundle:
            for name in members:
                found = [member for member in bundle.infolist() if member.filename == name]
                require(len(found) == 1 and not stat.S_ISLNK(found[0].external_attr >> 16),
                        "original delivery member is missing or ambiguous")
                with bundle.open(found[0]) as source, (destination / name).open("xb") as target:
                    shutil.copyfileobj(source, target, 1 << 20)

        if keep_zip:
            os.link(archive.name, destination / "h2-release-subject.zip")


def one(rows, label):
    require(len(rows) == 1, "missing or ambiguous " + label)
    return rows[0]


def rows(route, key):
    result = []
    for page in range(1, 101):
        batch = api(f"{route}?per_page=100&page={page}")[key]
        result.extend(batch)
        if len(batch) < 100:
            return result
    raise ValueError("unexpected number of pages of original Actions records")


def anchors(value):
    require(isinstance(value, dict) and set(value) == {"subject","manifest","profile","receiptCount"}
            and value["profile"] == H2_PROFILE and type(value["receiptCount"]) is int and value["receiptCount"] == 0
            and all(isinstance(value[k], str) and re.fullmatch("[0-9a-f]{64}", value[k]) for k in ("subject","manifest")),
            "unexpected original freeze anchors")
    return value


def published_anchors(job):
    # The stock freeze command prints exactly this four-field JSON object.
    # Retain only the parsed public identifier record.
    data = subprocess.check_output(["gh", "api", "--allow-escape-sequences", f"{BASE}/jobs/{job['id']}/logs"], timeout=90)
    values = []
    for line in data.splitlines():
        match = re.fullmatch(rb"(?:[0-9T:.+-]+Z\s+)?(\{.{1,640}\})", line.strip())
        if match:
            try:
                value = json.loads(match[1])
            except (ValueError, UnicodeDecodeError):
                continue
            if isinstance(value, dict) and set(value) == {"subject","manifest","profile","receiptCount"}:
                values.append(anchors(value))
    return one(values, "independently emitted freeze coordinates")


def discover(source, run):
    issued = api(f"{BASE}/runs/{run}")
    require(issued["id"] == run and issued["head_sha"] == source and issued["name"] == "Linux candidate"
            and issued["path"] == WORKFLOW and issued["event"] == "push" and issued["head_branch"] == "qualification/offline-bundle"
            and issued["repository"]["full_name"] == issued["head_repository"]["full_name"] == REPOSITORY, "wrong originating run")
    attempt = issued["run_attempt"]
    require(type(attempt) is int and attempt > 0, "missing original attempt")
    available = rows(f"{BASE}/runs/{run}/attempts/{attempt}/jobs","jobs")
    jobs = {}
    for key, name in JOBS.items():
        j = one([j for j in available if j["name"] == name], name)
        require(type(j["id"]) is int and j["id"] > 0 and j["run_id"] == run and j["run_attempt"] == attempt
                and j["head_sha"] == source and j["status"] == "completed" and j["conclusion"] == "success",
                "original job did not succeed: " + name)
        jobs[key] = j
    original = rows(f"{BASE}/runs/{run}/artifacts","artifacts")
    pins = {}
    for key, (name, producer, step_name) in PUBLICATIONS.items():
        step = one([s for s in jobs[producer]["steps"] if s["name"] == step_name], "original upload step")
        require(step["status"] == "completed" and step["conclusion"] == "success", "original publication failed")
        start, end = [datetime.fromisoformat(step[k]) for k in ("started_at","completed_at")]
        a = one([a for a in original if a["name"] == name and not a["expired"]
                 and start <= datetime.fromisoformat(a["created_at"]) <= end], "original upload of " + name)
        require(a["workflow_run"]["id"] == run and a["workflow_run"]["head_sha"] == source and type(a["id"]) is int
                and a["id"] > 0 and type(a["size_in_bytes"]) is int and a["size_in_bytes"] > 0
                and re.fullmatch("sha256:[0-9a-f]{64}", a["digest"]), "invalid original artifact metadata")
        pins[key] = {"id": a["id"], "name": name, "zipBytes": a["size_in_bytes"], "zipSha256": a["digest"][7:]}
    product = subprocess.check_output(["git","rev-parse",source+":product"],text=True).strip()
    return {"format":"sobol.h2.lifecycle-origin.v1", "repository":REPOSITORY, "source":source, "originRun":run,
            "originAttempt":attempt, "productTree":product, "workflow":WORKFLOW,
            "jobs":{k:j["id"] for k,j in jobs.items()}, "artifacts":pins, "anchors":published_anchors(jobs["freeze"])}


def frozen(origin, root, retain=False):
    dest = root / "frozen"
    delivery(origin, "frozen", dest, ["h2-release-subject.tar"], keep_zip=retain)
    pin = anchors(origin["anchors"])
    with tarfile.open(dest / "h2-release-subject.tar") as archive, tempfile.TemporaryDirectory(dir=root) as work:
        def member(name):
            item = one([m for m in archive.getmembers() if m.name in (name, "./"+name)], "frozen member " + name)
            require(item.isfile() and item.size <= 4 << 20, "invalid frozen member")
            with archive.extractfile(item) as source:
                return source.read()
        require(anchors(json.loads(member("anchors.json"))) == pin, "archive and independently published release anchors differ")
        directory = Path(work)
        (directory / "objects").mkdir()
        for name in ("subject", "manifest"):
            (directory / (name+".json")).write_bytes(member("dossier/"+name+".json"))
        subject = object_record(directory / "subject.json", pin["subject"])
        manifest = object_record(directory / "manifest.json", pin["manifest"])
        require(manifest == {"format":"sobol.release-dossier/v1","subject":pin["subject"],"receipts":[]}
                and subject["format"] == "sobol.release-subject/v1" and subject["profile"] == H2_PROFILE
                and set(subject["inputs"]) == subject_fields(H2_PROFILE), "not an original empty H2 subject")
        registry = subprocess.check_output(["git","show",origin["source"]+":platform/greenfield/ops/release/h2-registry.json"])
        require(sha(registry) == subject["registry"], "H2 registry differs from candidate source")
        inputs = subject["inputs"]
        for field in ("runtimeDelivery","workerDelivery","migrationScope","candidateLock"):
            ref = inputs[field]
            require(re.fullmatch("[0-9a-f]{64}", ref), "invalid frozen input")
            (directory / "objects" / ref).write_bytes(member("dossier/objects/"+ref))
        scope = object_record(directory / "objects" / inputs["migrationScope"], inputs["migrationScope"])
        lock = object_record(directory / "objects" / inputs["candidateLock"], inputs["candidateLock"])
        require(scope["source"] == origin["source"] and scope["profile"] == H2_PROFILE and scope["productionActivated"] is False
                and scope["productTree"] == lock["sources"]["t3"]["patchedTree"] == origin["productTree"], "different original source")
        runtime, worker = validate_h2_delivery(directory, inputs)
        if retain:
            (dest / "origin.json").write_text(json.dumps(origin, sort_keys=True, separators=(",", ":")) + "\n")
        return {"runtime":runtime["tarSha256"], "bytes":runtime["tarBytes"], "generation":runtime["generation"],
                "extractor":runtime["extractorSha256"], "worker":worker["archiveSha256"], "runtimeDelivery":inputs["runtimeDelivery"],
                "workerDelivery":inputs["workerDelivery"]}


def emit(key, value):
    data = value if isinstance(value, str) else json.dumps(value, separators=(",", ":"), sort_keys=True)
    require("\n" not in data and "\r" not in data, "invalid Actions output")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(key+"="+data, file=out)


def receiving_host(origin, pin, root):
    runtime, worker = root / "incoming-runtime", root / "incoming-worker"
    tar = "sobol-engineering-linux-x64.tar.gz"
    delivery(origin, "runtime", runtime, [tar,"delivery.json","extract_kit.py"])
    delivery(origin, "worker", worker, ["worker.oci.tar","oci-delivery.json"])
    require(digest(runtime/"delivery.json") == pin["runtimeDelivery"] and digest(worker/"oci-delivery.json") == pin["workerDelivery"]
            and digest(runtime/tar) == pin["runtime"] and (runtime/tar).stat().st_size == pin["bytes"]
            and digest(worker/"worker.oci.tar") == pin["worker"], "runtime or OCI bytes differ from the frozen delivery")
    runtime_record = json.loads((runtime/"delivery.json").read_bytes())
    require(runtime_record["generation"] == pin["generation"], "generation differs from frozen runtime closure")
    extractor = subprocess.check_output(["git","show",origin["source"]+":platform/greenfield/ops/recovery/offline_bundle.py"])
    require(digest(runtime/"extract_kit.py") == sha(extractor) == pin["extractor"], "different source extractor")
    for key in ("runtime","generation","worker","extractor"):
        emit(key, pin[key])


def run(role, source, run_id, root):
    require(re.fullmatch("[0-9a-f]{40}", source) and re.fullmatch("[1-9][0-9]*", run_id) and os.environ["GITHUB_REPOSITORY"] == REPOSITORY,
            "expected a full source and positive originating Actions run")
    subprocess.run(["git","merge-base","--is-ancestor",source,"HEAD"],check=True)
    product = subprocess.check_output(["git","rev-parse","HEAD:product"],text=True).strip()
    if role in ("bind", "capture"):
        origin = discover(source, int(run_id))
        require(origin["productTree"] == product, "receiver changed the candidate product")
        pin = frozen(origin, root, retain=(role == "capture"))
        emit("binding", {"origin":origin, "delivery":pin})
        return
    binding = json.loads(os.environ["LIFECYCLE_BINDING"])
    origin, pins = binding["origin"], binding["delivery"]
    require(origin["source"] == source and origin["originRun"] == int(run_id) and origin["productTree"] == product,
            "different upstream candidate binding")
    if role == "review":
        require(frozen(origin, root, retain=True) == pins, "independent frozen readback differs")
    else:
        receiving_host(origin, pins, root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("bind","capture","donor","receiver","review"))
    args = parser.parse_args()
    run(args.role, os.environ["CANDIDATE_SOURCE"], os.environ["CANDIDATE_RUN"], Path(os.environ["RUNNER_TEMP"]))
