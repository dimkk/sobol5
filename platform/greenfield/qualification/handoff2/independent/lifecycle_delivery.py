"""Read the installed LIFE-05 delivery from an immutable qualification state."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tarfile
import tempfile
import zipfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def api(route):
    return json.loads(subprocess.check_output(["gh", "api", route], timeout=60))


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def delivery(repo, state, name, destination, members):
    matches = [item for item in state["originals"] if item["name"] == name]
    require(len(matches) == 1, "original name is missing or ambiguous")
    original = matches[0]
    route = f"{repo}/actions/artifacts/{original['id']}"
    meta = api(route)
    require(meta["id"] == original["id"] and meta["name"] == name and not meta["expired"]
            and meta["workflow_run"]["id"] == state["run"] and meta["workflow_run"]["head_sha"] == state["source"]
            and meta["size_in_bytes"] == original["zipBytes"] and meta["digest"] == "sha256:" + original["zipSha256"],
            "Actions artifact differs from the original")
    destination.mkdir()
    with tempfile.TemporaryFile(dir=destination.parent) as archive:
        subprocess.run(["gh", "api", route + "/zip"], stdout=archive, check=True, timeout=600)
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


def verify(state, role, root):
    source, run = state["source"], state["run"]
    repo = "repos/" + os.environ["GITHUB_REPOSITORY"]
    product = subprocess.check_output(["git", "rev-parse", "HEAD:product"], text=True).strip()
    subprocess.run(["git", "merge-base", "--is-ancestor", source, "HEAD"], check=True)
    require(product == state["productTree"], "receiver changed the candidate product")
    issued = api(f"{repo}/actions/runs/{run}")
    require(issued["id"] == run and issued["head_sha"] == source and issued["event"] == "push",
            "different originating candidate run")
    for record in (state["independentOfflineInstall"], state["frozen"]):
        job = api(f"{repo}/actions/jobs/{record['job']}")
        require(job["id"] == record["job"] and job["run_id"] == run and job["head_sha"] == source
                and job["status"] == "completed" and job["conclusion"] == "success", "original qualification job failed")
    if role == "review":
        frozen = root / "frozen"
        delivery(repo, state, "h2-release-subject", frozen, ["h2-release-subject.tar"])
        with tarfile.open(frozen / "h2-release-subject.tar") as archive:
            records = [item for item in archive.getmembers() if item.name in ("anchors.json", "./anchors.json")]
            require(len(records) == 1 and records[0].isfile() and records[0].size < 4096, "invalid frozen anchors member")
            with archive.extractfile(records[0]) as source_file:
                anchors = json.load(source_file)
        require(anchors == {key: state["frozen"][key] for key in ("subject", "manifest", "receiptCount", "profile")},
                "subject anchors differ from the frozen state")
        return
    runtime, worker = root / "incoming-runtime", root / "incoming-worker"
    tar_name = "sobol-engineering-linux-x64.tar.gz"
    delivery(repo, state, "engineering-runtime-linux-x64", runtime, [tar_name, "delivery.json", "extract_kit.py"])
    delivery(repo, state, "engineering-worker-oci-linux-x64", worker, ["worker.oci.tar", "oci-delivery.json"])
    pin = state["delivered"]
    tar = runtime / tar_name
    manifest = json.loads((runtime / "delivery.json").read_bytes())
    require(digest(tar) == manifest["tarSha256"] == pin["runtimeTarSha256"]
            and tar.stat().st_size == manifest["tarBytes"] == pin["runtimeTarBytes"]
            and manifest["generation"] == pin["generation"], "delivered runtime differs from frozen coordinates")
    extractor = subprocess.check_output(["git", "show", source + ":platform/greenfield/ops/recovery/offline_bundle.py"])
    sha = hashlib.sha256(extractor).hexdigest()
    require(digest(runtime / "extract_kit.py") == manifest["extractorSha256"] == sha, "unexpected extractor")
    oci = json.loads((worker / "oci-delivery.json").read_bytes())
    require(digest(worker / "worker.oci.tar") == oci["restore"]["archiveSha256"] == pin["workerArchiveSha256"],
            "worker archive differs from the frozen delivery")
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for key, value in (("runtime", pin["runtimeTarSha256"]), ("generation", pin["generation"]),
                           ("worker", pin["workerArchiveSha256"]), ("extractor", sha)):
            print(f"{key}={value}", file=out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("role", choices=("donor", "receiver", "review"))
    args = parser.parse_args()
    verify(json.loads(args.state.read_bytes()), args.role, Path(os.environ["RUNNER_TEMP"]))
