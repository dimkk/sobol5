"""Replay one authenticated timestamp receiver and preserve the original Handoff 2 verdicts."""
import argparse
import hashlib
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import zipfile

from assess import H2_PROFILE, assess, canonical, key_identity, object_record, read_pinned, require, sha
from review_package import collect_review

CASE = "OF-12"
REPO = "dimkk/sobol5"
BASE = "repos/" + REPO + "/actions"
NAME = "installed-office-timestamp / packaged-office (timestamp)"


def get(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def select(record, fields):
    return {key: record[key] for key in fields.split()}


def binary(coordinate, name, run, path):
    artifact = get(f"{BASE}/artifacts/{coordinate['id']}")
    require(artifact["workflow_run"]["id"] == run["id"] and artifact["workflow_run"]["head_sha"] == run["head_sha"]
            and artifact["name"] == name and not artifact["expired"] and artifact["digest"] == "sha256:" + coordinate["sha256"]
            and artifact["size_in_bytes"] == coordinate["bytes"], "unexpected source artifact " + name)
    with path.open("xb") as file:
        subprocess.run(["gh", "api", f"{BASE}/artifacts/{artifact['id']}/zip"], stdout=file, check=True)
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    require(digest == coordinate["sha256"] and path.stat().st_size == coordinate["bytes"], "ZIP differs: " + name)
    return artifact


def unpack(archive, member, destination):
    destination.mkdir()
    with zipfile.ZipFile(archive) as wrapper:
        require(wrapper.namelist().count(member) == 1, "expected one " + member)
        with wrapper.open(member) as compressed, Path(member).open("xb") as local:
            shutil.copyfileobj(compressed, local)
    with tarfile.open(member) as bundle:
        bundle.extractall(destination, filter="data")


def stage(c):
    run = get(f"{BASE}/runs/{c['run']}")
    require(run["head_sha"] == c["source"] and run["id"] == c["run"] and run["run_attempt"] == c["attempt"]
            and run["repository"]["full_name"] == REPO, "candidate source or attempt differs")
    jobs = json.loads(subprocess.check_output(["gh", "api", "--paginate", "--slurp",
                f"{BASE}/runs/{c['run']}/attempts/{c['attempt']}/jobs?per_page=100"]))
    matching = [job for page in jobs for job in page["jobs"] if job["name"] == NAME]
    require(len(matching) == 1 and matching[0]["id"] == c["timestamp"]["job"], "ambiguous or different timestamp receiver")
    job = matching[0]
    for key, name, member in (("freeze", "h2-release-subject", "h2-release-subject.tar"),
                              ("assessed", "h2-release-assessment", "h2-release-assessed.tar")):
        zip_path = Path(key + ".zip")
        binary(c[key], name, run, zip_path)
        unpack(zip_path, member, Path(key))
    art = binary(c["timestamp"], "installed-office-browser-timestamp", run, Path("timestamp.zip"))
    # Select stable API fields used by the verifier. These same bytes can be retained without credentials.
    origin = {
        "run": {**select(run, "id head_sha path event head_branch run_attempt"), "repository": select(run["repository"], "full_name id")},
        "job": {**select(job, "id name run_id head_sha status conclusion run_attempt started_at completed_at"),
                "steps": [select(step, "name conclusion") for step in job["steps"]]},
        "artifact": {**select(art, "id name size_in_bytes digest created_at"),
                     "workflow_run": select(art["workflow_run"], "id head_sha repository_id head_repository_id")},
    }
    Path("provenance.json").write_bytes(canonical(origin))


def mandate():
    pub = Path("authority/reviewer.pub")
    Path("authority/trust.json").write_bytes(canonical({"format":"sobol.release-trust/v1",
        "reviewers":{key_identity(pub):{"criteria":[CASE],"publicKey":pub.read_text()}}}))


def append(c):
    previous, packet, output = Path("assessed"), Path("signed"), Path("public")
    base = previous/"dossier"
    old = assess(base, c["assessed"]["manifest"], previous/"engineering-trust.json", c["assessed"]["trust"], H2_PROFILE)
    require(old == object_record(previous/"assessment.json", c["assessed"]["assessment"])
            and old["subject"] == c["subject"] and CASE in old["missing"], "unexpected original assessed dossier")
    trust = object_record(previous/"engineering-trust.json", c["assessed"]["trust"])
    signed = json.loads(Path("signed.json").read_bytes())
    spec = {"receipts": [], "evidence": []}
    collect_review(packet, signed["review"], signed["trust"], c["subject"], c["source"], {CASE}, trust, spec)
    result = object_record(packet/"review.json", signed["review"])
    index_name, receipt_name = CASE+".index.json", CASE+".receipt.json"
    allowed = {"office-time-primary.zip", "office-time-provenance.json", "office-time-controls.json"}
    require(set(result["evidence"]) == allowed | {index_name} and set(result["receipts"]) == {receipt_name},
            "different Office evidence package")
    receipt_pin = result["receipts"][receipt_name]
    receipt = object_record(packet/receipt_name, receipt_pin)
    index_pin = result["evidence"][index_name]
    index = object_record(packet/index_name, index_pin)
    require(index["observations"] == sorted(result["evidence"][name] for name in allowed)
            and index["subject"] == c["subject"] and index["verifier"] == c["verifier"] and index["installed"] is True
            and result["evidence"]["office-time-primary.zip"] == c["timestamp"]["sha256"]
            and receipt["body"]["outcome"] == "pass" and receipt["body"]["evidence"] == [index_pin], "receipt binding differs")
    dossier = Path("next")
    shutil.copytree(base, dossier, copy_function=os.link)
    for group, destination in (("evidence", "objects"), ("receipts", "receipts")):
        for name, anchor in result[group].items():
            data = read_pinned(packet/name, anchor, 32 << 20)
            target = dossier/destination/anchor
            if target.exists():
                read_pinned(target, anchor, 32 << 20)
            else:
                target.write_bytes(data)
    original = object_record(base/"manifest.json", c["assessed"]["manifest"])
    manifest = canonical(dict(original, receipts=sorted(original["receipts"]+[receipt_pin])))
    (dossier/"manifest.json").unlink()
    (dossier/"manifest.json").write_bytes(manifest)
    trust_path = Path("next-trust.json")
    trust_path.write_bytes(canonical(trust))
    updated = assess(dossier, sha(manifest), trust_path, sha(trust_path.read_bytes()), H2_PROFILE)
    require(updated["verified"] == {**old["verified"], CASE:{"outcome":"pass","receipt":receipt_pin}}
            and set(updated["missing"]) == set(old["missing"]) - {CASE} and updated["invariantCoverage"] == old["invariantCoverage"],
            "existing verdicts or invariant cells changed")
    output.mkdir()
    (output/"manifest.json").write_bytes(manifest)
    (output/"assessment.json").write_bytes(canonical(updated))
    (output/"engineering-trust.json").write_bytes(trust_path.read_bytes())
    (output/receipt_name).write_bytes(canonical(receipt))
    # No screenshot or source ZIP is reuploaded. The third-party observer ZIP remains at its original immutable artifact ID.
    summary = {"format":"sobol.qualification.office-time-supplement/v1","coordinates":c,
               "origin":object_record(packet/"office-time-provenance.json", result["evidence"]["office-time-provenance.json"]),
               "controls":object_record(packet/"office-time-controls.json", result["evidence"]["office-time-controls.json"]),
               "index":index,"package":result,"reviewSha256":signed["review"],"trustSha256":signed["trust"]}
    (output/"package-index.json").write_bytes(canonical(summary))
    print(json.dumps({"subject":updated["subject"],"manifest":updated["manifest"],"trust":updated["trust"],
        "assessment":sha(canonical(updated)),"decision":updated["decision"],"receipt":receipt_pin,"of12":updated["verified"][CASE],
        "outcomes":dict(Counter(v["outcome"] for v in updated["verified"].values())),"missing":len(updated["missing"]),
        "invariantMissing":len(updated["invariantCoverage"]["missing"])}, sort_keys=True))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("step", choices=("stage","mandate","append"))
    cli.add_argument("coordinates", type=Path)
    args = cli.parse_args()
    coordinates = json.loads(args.coordinates.read_bytes())
    if args.step == "mandate":
        mandate()
    elif args.step == "stage":
        stage(coordinates)
    else:
        append(coordinates)
