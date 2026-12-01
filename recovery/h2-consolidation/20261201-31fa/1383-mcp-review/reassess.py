"""Supplement the 1383 MCP assessment without re-signing a previous verdict.

Run with PYTHONPATH pointing at the exact candidate's platform/greenfield/ops/release.
Inputs are previously authenticated artifacts extracted into distinct directories.
"""
import argparse
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

from assemble import assemble
from assess import H2_PROFILE, assess, canonical, object_record, require, sha
from review_package import collect_review
from recovery import publish

SOURCE = "1383f934fe7ab6df323de1b5ab0a1fa44c2dfd6f"
RUN = 46563230153
MANDATES = {
    "mcp": {"MC-01", "MC-04", "MC-05", "MC-25", "MC-28"},
    "mcp-browser": {"MC-16", "MC-17"},
    "mcp-branches": {"MC-09", "MC-10"},
    "mcp-scale": {"MC-30"},
}

def save(path, value):
    path.write_bytes(canonical(value))

def check_zip(path, digest):
    require(re.fullmatch(r"[a-f0-9]{64}", digest), "invalid ZIP SHA")
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == digest, "original ZIP digest mismatch")

def run(frozen, previous, incoming, output, coordinates, coordinates_sha):
    cfg = object_record(coordinates, coordinates_sha)
    require(cfg["source"] == SOURCE and cfg["asIssuedRun"] == RUN, "wrong candidate")
    subject_id = cfg["subject"]
    require(subject_id == "15461d93cd807a1ed790c5649e6e00364b417753029a3b2b0473f062203bdcc3" and
            cfg["frozenManifest"] == "1086e390ae1b95803ca720af5164a2e834f19eaeee5b4832bfe612a9d0001b0e",
            "different 1383 build instance")
    for name in ("frozen", "prior"):
        record = cfg["archives"][name]
        require(type(record["artifact"]) is int and record["artifact"]>0, "missing original ZIP")
        check_zip(incoming/(name+".zip"),record["zip"])
    freeze = object_record(frozen / "dossier/manifest.json", cfg["frozenManifest"])
    require(freeze == {"format":"sobol.release-dossier/v1","subject":subject_id,"receipts":[]}, "wrong freeze")
    old = previous / "dossier"
    subject = object_record(old / "subject.json", subject_id)
    pins = subject["inputs"]
    objects = old / "objects"
    migration = object_record(objects / pins["migrationScope"], pins["migrationScope"])
    require(migration["source"] == SOURCE, "product source differs")
    for record, key, member in [("runtimeDelivery","runtime","tarSha256"), ("workerDelivery","worker","archiveSha256")]:
        data = object_record(objects / pins[record], pins[record])
        if record == "workerDelivery":
            data = data["restore"]
        else:
            require(data["generation"] == cfg["generation"] and data["extractorSha256"] == cfg["extractor"], "runtime pins")
        require(data[member] == cfg[key], "delivery pins differ")
    trust_file = previous / "engineering-trust.json"
    old_trust = object_record(trust_file, cfg["priorTrust"])
    prior = assess(old, cfg["priorManifest"], trust_file, cfg["priorTrust"], H2_PROFILE)
    require(prior["subject"] == subject_id and prior == json.loads((previous / "assessment.json").read_bytes()),
            "as-issued assessment differs from independent repeat")
    portable = json.loads((previous / "inputs.json").read_bytes())
    receipts = {key: value["receipt"] for key, value in prior["verified"].items()}
    old_objects = {p.name for p in objects.iterdir()}
    require(portable["inputs"] == {k:"dossier/objects/"+v for k,v in pins.items()}
            and portable["producerPublicKeys"] == ["producer.pub"]
            and set(portable["receipts"]) == {"dossier/receipts/"+v for v in receipts.values()}
            and set(portable["evidence"]) == {"dossier/objects/"+v for v in old_objects-set(pins.values())},
            "portable descriptor differs from the original dossier")
    packages = cfg["packages"]
    require(isinstance(packages,dict) and packages and packages.keys() <= MANDATES.keys(), "unassigned family")
    changed = set().union(*(MANDATES[k] for k in packages))
    require(set(packages)==set(MANDATES) and len(changed)==10, "all four replay mandates required")
    require(all(prior["verified"][k]["outcome"] == "not_run" for k in changed & receipts.keys()),
            "replacement scope includes an executed verdict; explicit adjudication required")
    retained = {k:v for k,v in receipts.items() if k not in changed}
    require(len(retained)==25 and all(prior["verified"][k]["outcome"]=="pass" for k in retained),
            "original 25 unchanged receipts required")
    retained_signers = {object_record(old/"receipts"/v,v)["body"]["signer"] for v in retained.values()}
    trust = {"format":old_trust["format"],"reviewers":{k:old_trust["reviewers"][k] for k in retained_signers}}
    require(not output.exists(), "new assessment directory already exists")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)/"candidate"
        stage.mkdir()
        original = stage/"as-issued"
        original.mkdir()
        for name in ("assessment.json","engineering-trust.json","inputs.json"):
            shutil.copyfile(previous/name,original/name)
        shutil.copyfile(old/"manifest.json",original/"manifest.json")
        (original/"superseded").mkdir()
        for k in sorted(changed & receipts.keys()):
            v = receipts[k]
            shutil.copyfile(old/"receipts"/v,original/"superseded"/v)
        shutil.copyfile(previous/"producer.pub",stage/"producer.pub")
        spec = dict(portable)
        spec["inputs"] = {k:str((objects/v).resolve()) for k,v in pins.items()}
        spec["evidence"] = [str((previous/p).resolve()) for p in portable["evidence"]]
        spec["receipts"] = [str((old/"receipts"/v).resolve()) for v in retained.values()]
        for family, p in sorted(packages.items()):
            require(all(type(p[k]) is int and p[k]>0 for k in ("run","artifact","signJob")) and
                    re.fullmatch(r"[a-f0-9]{64}",p["zip"]) and re.fullmatch(r"[a-f0-9]{40}",p["verifier"]),
                    "missing replay coordinates")
            check_zip(incoming/(family+".zip"),p["zip"])
            collect_review(incoming/family,p["review"],p["trust"],subject_id,SOURCE,MANDATES[family],trust,spec)
        save(stage/"inputs.json",spec)
        anchors = assemble(stage/"inputs.json",stage/"dossier")
        require(anchors["subject"] == subject_id, "subject changed")
        save(stage/"engineering-trust.json",trust)
        trust_sha = sha((stage/"engineering-trust.json").read_bytes())
        updated = assess(stage/"dossier",anchors["manifest"],stage/"engineering-trust.json",trust_sha,H2_PROFILE)
        independently_scoped = json.loads((incoming/"scoped-assessment.json").read_bytes())
        require(independently_scoped["subject"] == subject_id and set(independently_scoped["verified"]) == changed
                and all(updated["verified"][k] == independently_scoped["verified"][k] for k in changed),
                "signed receipts differ from the scoped independent assessment")
        require(all(updated["verified"][k] == prior["verified"][k] for k in retained), "untouched receipt changed")
        changes = {k:{"previous":prior["verified"].get(k),"current":updated["verified"][k]} for k in sorted(changed)}
        save(stage/"assessment.json",updated)
        output_dossier = stage/"dossier"
        portable["evidence"] = sorted("dossier/objects/"+p.name for p in (output_dossier/"objects").iterdir()
                                      if p.name not in pins.values())
        portable["receipts"] = sorted("dossier/receipts/"+p.name for p in (output_dossier/"receipts").iterdir())
        save(stage/"inputs.json",portable)
        for dirname in ("installed-steps","installed-scenario-reviews"):
            if (previous/dirname).is_dir():
                shutil.copytree(previous/dirname,stage/dirname)
        save(stage/"supersession.json",{"original":cfg,"coordinatesSha256":coordinates_sha,
             "newManifest":anchors["manifest"],"newTrust":trust_sha,"changes":changes,
             "retainedReceiptCount":len(retained),"decision":updated["decision"],"activated":False})
        publish(stage,output)
        require(not stage.exists(), "output already exists")
    return updated

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen","previous","incoming","output","coordinates"):
        p.add_argument(name,type=Path)
    p.add_argument("coordinates_sha256")
    a = p.parse_args()
    print(json.dumps(run(a.frozen,a.previous,a.incoming,a.output,a.coordinates,a.coordinates_sha256),sort_keys=True))
