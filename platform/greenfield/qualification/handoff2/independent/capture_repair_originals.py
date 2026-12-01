"""Bind completed independent repair worlds to their original GitHub Actions run."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import zipfile


WORLDS = ("api", "mcp", "office")
UPLOAD = "Preserve original observations from this installation"
PARITY_UPLOAD = "Run actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def api(route):
    return json.loads(subprocess.check_output(["gh", "api", route], timeout=60))


def one(rows, name):
    hits = [row for row in rows if row["name"] == name]
    require(len(hits) == 1, "missing or ambiguous original: " + name)
    return hits[0]


def checked_artifact(upstream, label):
    repo = "repos/" + upstream["repository"]
    run, attempt, source = upstream["originRun"], upstream["originAttempt"], upstream["source"]
    is_parity = label == "parity"
    job_name = "installed-repair-parity / parity" if is_parity else "installed-repair-variants / repair (" + label + ")"
    name = f"h2-installed-repair-{label}-{attempt}"
    jobs = api(f"{repo}/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100")
    require(len(jobs["jobs"]) == jobs["total_count"], "incomplete original job list")
    job = one(jobs["jobs"], job_name)
    require(job["run_id"] == run and job["run_attempt"] == attempt and job["head_sha"] == source and job["status"] == "completed"
            and job["conclusion"] == ("failure" if is_parity else "success"), "unexpected originating job")
    upload = one(job["steps"], PARITY_UPLOAD if is_parity else UPLOAD)
    require(upload["conclusion"] == "success", "original upload did not finish")
    listing = api(f"{repo}/actions/runs/{run}/artifacts?name={name}&per_page=100")
    require(len(listing["artifacts"]) == listing["total_count"], "incomplete artifact list")
    item = one(listing["artifacts"], name)
    origin = item["workflow_run"]
    require(not item["expired"] and origin["id"] == run and origin["head_sha"] == source
            and upload["started_at"] <= item["created_at"] <= upload["completed_at"]
            and re.fullmatch(r"sha256:[0-9a-f]{64}", item["digest"]) and 0 < item["size_in_bytes"] <= 32 << 20,
            "original artifact identity, upload time, size or digest differs")
    return {"jobId": job["id"], "jobName": job_name, "id": item["id"], "name": name,
            "zipBytes": item["size_in_bytes"], "zipSha256": item["digest"].removeprefix("sha256:")}


def unpack_world(archive, target):
    require(not target.exists(), "world extraction path already exists")
    seen = set()
    members = archive.infolist()
    require(len(members) <= 1024 and sum(m.file_size for m in members) <= 128 << 20, "oversized world evidence")
    for member in members:
        path = PurePosixPath(member.filename)
        require(not path.is_absolute() and ".." not in path.parts and path.parts and path not in seen
                and str(path) == member.filename.rstrip("/") and not member.flag_bits & 1,
                "unsafe or ambiguous world member")
        seen.add(path)
        mode = stat.S_IFMT(member.external_attr >> 16)
        require(mode in (0, stat.S_IFDIR if member.is_dir() else stat.S_IFREG) and member.file_size <= 32 << 20,
                "unexpected world member type or size")
        local = target.joinpath(*path.parts)
        if member.is_dir():
            local.mkdir(parents=True, exist_ok=True)
        else:
            local.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, local.open("xb") as dest:
                shutil.copyfileobj(source, dest, 1 << 20)
    require((target / "receipt.json").is_file(), "terminal receipt missing")


def collect(upstream, root):
    require(upstream["repository"] == os.environ["GITHUB_REPOSITORY"] == "dimkk/sobol5" and
            upstream["source"] == os.environ["CANDIDATE_SOURCE"] and upstream["originRun"] == int(os.environ["CANDIDATE_RUN"]) and
            type(upstream["originAttempt"]) is int and upstream["originAttempt"] > 0, "source identity mismatch")
    origin = api(f"repos/{upstream['repository']}/actions/runs/{upstream['originRun']}/attempts/{upstream['originAttempt']}")
    require(origin["head_sha"] == upstream["source"] and origin["id"] == upstream["originRun"] and origin["event"] == "push"
            and origin["name"] == "Linux candidate" and origin["run_attempt"] == upstream["originAttempt"], "different original workflow")
    originals = root / "repair-originals"
    originals.mkdir()
    records = {}
    for label in (*WORLDS, "parity"):
        item = checked_artifact(upstream, label)
        path = originals / (label + ".zip")
        route = f"repos/{upstream['repository']}/actions/artifacts/{item['id']}/zip"
        with path.open("xb") as out:
            subprocess.run(["gh", "api", "--allow-escape-sequences", route], stdout=out, check=True, timeout=180)
        with path.open("rb") as stream:
            require(path.stat().st_size == item["zipBytes"] and hashlib.file_digest(stream, "sha256").hexdigest() == item["zipSha256"],
                    "downloaded original differs")
        with zipfile.ZipFile(path) as archive:
            if label == "parity":
                matches = [z for z in archive.infolist() if z.filename == "parity.json" and z.file_size <= 1 << 20]
                require(len(matches) == 1, "parity report is missing or ambiguous")
                report = json.loads(archive.read(matches[0]))
                require(report["source"] == upstream["source"] and report["scenarioId"] == "E2E-01" and report["step"] == "S21"
                        and report["disposition"] == "hold" and set(report["reasons"]) == set(WORLDS)
                        and set(report["reasons"].values()) == {"ValueError: keeper used a different grant or an unbounded authority"}
                        and (str(report["run"]), str(report["attempt"])) == (str(upstream["originRun"]), str(upstream["originAttempt"])),
                        "this adjudication does not match the previously issued counterexample")
            else:
                unpack_world(archive, root / "repair-input" / label)
        records[label] = item
    require(len({x["jobId"] for x in records.values()}) == len(records), "worlds share an originating job")
    result = {"format": "sobol.h2.repair-regrade-input.v1", "upstream": upstream,
              "worlds": {v: records[v] for v in WORLDS}, "previousParity": records["parity"]}
    with (root / "repair-origin.json").open("x") as stream:
        json.dump(result, stream, sort_keys=True, separators=(",", ":"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", type=Path)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    collect(json.loads(args.origin.read_bytes()), args.root)
