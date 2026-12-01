"""Verify the immutable receiver inputs of the separately mandated INT-04 signer."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

from assess import require, sha

pins, mcp, destination = map(Path, sys.argv[1:])
cfg = json.loads(pins.read_bytes())
prior = json.loads(mcp.read_bytes())
destination.mkdir()
repo = "repos/dimkk/sobol5/"
def api(endpoint):
    return json.loads(subprocess.check_output(["gh","api",repo+endpoint]))
for run_id, source, workflow in ((cfg["originalRun"],cfg["source"],".github/workflows/candidate.yml"),
                                 (cfg["observerRun"],cfg["observerSource"],".github/workflows/h2-installed-repair-reuse.yml")):
    run = api("actions/runs/"+str(run_id))
    require(run["repository"]["full_name"]=="dimkk/sobol5" and run["id"]==run_id and run["run_attempt"]==1
            and run["event"]=="push" and run["head_sha"]==source and run["path"]==workflow, "unexpected physical source")
for slot, record in cfg["ZIP"].items():
    source = cfg["source"] if record["run"]==cfg["originalRun"] else cfg["observerSource"]
    number = record["id"]
    job = api("actions/jobs/"+str(record["job"]))
    meta = api("actions/artifacts/"+str(number))
    require(job["run_id"]==record["run"] and job["head_sha"]==source and job["run_attempt"]==1
            and job["name"]==record["jobName"] and job["conclusion"]==record["conclusion"], "wrong producer "+slot)
    require(meta["name"]==record["name"] and meta["id"]==number and meta["digest"]=="sha256:"+record["zip"]
            and meta["workflow_run"]["id"]==job["run_id"] and meta["workflow_run"]["head_sha"]==source
            and not meta["expired"] and job["started_at"]<=meta["created_at"]<=job["completed_at"], "wrong archive "+slot)
    raw = subprocess.check_output(["gh","api",repo+"actions/artifacts/"+str(number)+"/zip"])
    require(len(raw)==meta["size_in_bytes"] and sha(raw)==record["zip"], "ZIP differs "+slot)
    area = destination/slot
    area.mkdir()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        require(len(z.namelist())==len(set(z.namelist())), "duplicate ZIP members")
        for name, digest in record["files"].items():
            entry = z.getinfo(name)
            require(entry.file_size<=32<<20, "oversize physical input")
            data = z.read(entry)
            require(sha(data)==digest, "different primary member "+name)
            (area/name).write_bytes(data)
original = json.loads((destination/"origin/pinned-originals.json").read_bytes())
marked = json.loads((destination/"office/reuse-source.json").read_bytes())
require((destination/"origin/pinned-originals.json").read_bytes()==(destination/"office/pinned-originals.json").read_bytes(),
        "receiver did not retain the origin")
require(original["verifierSource"]==cfg["observerSource"] and original["verifierRun"]==cfg["observerRun"]
        and original["verifierAttempt"]==1 and original["exportRun"]==cfg["originalRun"]
        and original["productTree"]==cfg["productTree"] and original["manifest"]==cfg["manifest"]
        and all(original[k]==prior[k] for k in ("runtime","extractor","worker","generation","source","subject")), "changed lineage")
require(marked=={"exportRun":cfg["originalRun"],"lineageSha256":cfg["ZIP"]["origin"]["files"]["pinned-originals.json"],
        "manifest":cfg["manifest"],"receiptSha256":cfg["ZIP"]["office"]["files"]["receipt.json"],"source":cfg["source"],
        "subject":cfg["subject"],"variant":"office","verifierAttempt":1,"verifierRun":cfg["observerRun"],
        "verifierSource":cfg["observerSource"]}, "office receiver did not bind the exact deployed inputs")
require(original["artifacts"]["frozen"]=={"id":prior["archives"]["frozen"]["artifact"],"zipSha256":prior["archives"]["frozen"]["zip"]},
        "changed frozen archive")
for role in ("runtime","worker","frozen"):
    artifact = original["artifacts"][role]
    meta = api("actions/artifacts/"+str(artifact["id"]))
    require(meta["workflow_run"]["id"]==cfg["originalRun"] and meta["workflow_run"]["head_sha"]==cfg["source"]
            and meta["digest"]=="sha256:"+artifact["zipSha256"], "wrong original data coordinate "+role)
