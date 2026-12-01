"""Download the pinned original ZIPs and stage their verified contents for the supplemental gate."""
import hashlib
import json
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

from assess import require, sha

repo = "repos/dimkk/sobol5"
coordinates = Path(sys.argv[1])
expected_blob = sys.argv[2]
work = Path(sys.argv[3])
require(subprocess.check_output(["git","hash-object",str(coordinates)],text=True).strip()==expected_blob, "coordinates differ")
cfg = json.loads(coordinates.read_bytes())
incoming = work/"incoming"
incoming.mkdir(parents=True)
def api(path):
    return json.loads(subprocess.check_output(["gh","api",repo+"/"+path]))
def load_zip(slot, item, run_id, head, name):
    number = item["artifact"]
    meta = api("actions/artifacts/"+str(number))
    require((meta["id"], meta["name"], meta["expired"], meta["digest"], meta["workflow_run"]["id"],
             meta["workflow_run"]["head_sha"]) == (number,name,False,"sha256:"+item["zip"],run_id,head), "wrong artifact "+slot)
    path = incoming/(slot+".zip")
    with path.open("xb") as target:
        subprocess.run(["gh","api",repo+"/actions/artifacts/"+str(number)+"/zip"],stdout=target,check=True)
    with path.open("rb") as f:
        require(path.stat().st_size==meta["size_in_bytes"] and hashlib.file_digest(f,"sha256").hexdigest()==item["zip"],
                "different original ZIP "+slot)
    return path

def expand_tar(zip_path, name, dest):
    dest.mkdir()
    with zipfile.ZipFile(zip_path) as z:
        require(z.namelist()==[name], "expected one original tar")
        with z.open(name) as f, tarfile.open(fileobj=f,mode="r|*") as t:
            for entry in t:
                require(entry.isfile() or entry.isdir(), "unexpected tar member")
                t.extract(entry,dest,filter="data")

for key,name,member in [("prior","h2-release-assessment","h2-release-assessed.tar"),
                        ("frozen","h2-release-subject","h2-release-subject.tar")]:
    path = load_zip(key,cfg["archives"][key],cfg["asIssuedRun"],cfg["source"],name)
    expand_tar(path,member,work/key)
replay = cfg["replay"]
agg = load_zip("replay",replay,replay["run"],replay["verifier"],"mcp-replay-assessment")
with zipfile.ZipFile(agg) as z:
    scoped = json.loads(z.read("assessment.json"))
    require(scoped["subject"] == cfg["subject"] and scoped["manifest"] == replay["manifest"] and
            scoped["trust"] == replay["trust"], "scoped result anchors differ")
    (incoming/"scoped-assessment.json").write_bytes(z.read("assessment.json"))
    lanes = json.loads(z.read("replay-jobs.json"))
    lineage = json.loads(z.read("replay-lineage.json"))
    require(lineage["source"]==cfg["source"] and lineage["producerRun"]==cfg["asIssuedRun"] and
            lineage["replayRun"]==replay["run"] and lineage["workflowSource"]==replay["verifier"] and
            lineage["observerSource"]==lineage["signerSource"]==cfg["source"] and
            all(lineage[k]==cfg[k] for k in ("subject","generation","runtime","extractor","worker")) and
            lineage["manifest"]==cfg["frozenManifest"], "wrong original/replay lineage")
    (incoming/"replay-jobs.json").write_bytes(z.read("replay-jobs.json"))
    (incoming/"replay-lineage.json").write_bytes(z.read("replay-lineage.json"))
families = {"core":"mcp", "browser":"mcp-browser", "branches":"mcp-branches", "scale":"mcp-scale"}
present = {families[l] for l in families if lanes[l]["outputs"].get("review_artifact")}
require(present==set(cfg["packages"]), "replay family omitted or invented")
for lane, family in families.items():
    if family not in present:
        continue
    rec = cfg["packages"][family]
    result = lanes[lane]["outputs"]
    require(rec["run"]==replay["run"] and rec["verifier"]==replay["verifier"],"different review source")
    require(result["review_sha256"]==rec["review"] and result["trust_sha256"]==rec["trust"],"different signer anchors")
    p = load_zip(family,rec,rec["run"],rec["verifier"],result["review_artifact"])
    dest = incoming/family
    dest.mkdir()
    with zipfile.ZipFile(p) as z:
        infos = z.infolist()
        require(len(infos)==len({e.filename for e in infos}), "duplicate member in reviewer archive")
        metadata = z.getinfo("review.json")
        require(metadata.file_size < 4 << 20 and not stat.S_ISLNK(metadata.external_attr >> 16),
                "invalid review descriptor member")
        descriptor = z.read(metadata)
        require(sha(descriptor)==rec["review"], "review descriptor digest differs")
        review = json.loads(descriptor)
        required = {"review.json","trust.json","reviewer.pub"} | set(review["receipts"]) | set(review["evidence"])
        for name in sorted(required):
            require(isinstance(name,str) and Path(name).name==name and name not in (".",".."), "nonlocal member")
            entry = z.getinfo(name)
            require(not entry.is_dir() and entry.file_size <= 32 << 20 and not stat.S_ISLNK(entry.external_attr>>16),
                    "invalid reviewer file")
            with z.open(entry) as source, (dest/name).open("xb") as target:
                shutil.copyfileobj(source,target)
print(sha(coordinates.read_bytes()))
