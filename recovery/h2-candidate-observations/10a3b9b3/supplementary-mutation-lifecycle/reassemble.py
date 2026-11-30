"""Rebuild a separate historical 10a3 assessment from three original archives."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tarfile
import zipfile

SOURCE = "10a3b9b3f0e401ea8000680b245389da206618ef"
SUBJECT = "40fdb9d4dcdaf1305f21febebad3fec9226ee6e3b301e9088d59ad9c0d531156"
FROZEN_MANIFEST = "fd342c1d2c5be4abd82cb0b515fd97972eea1337f930fdd72d4ec79eb4c889ca"
ARCHIVES = {
    "15398736693": "beaaa4ead48cee34f6b48f966e6dc4caf961334c9b91e48741d498ecf997bebc",
    "15403431190": "2a272eb92add36fdba30d5aa6f1edb50b4f35fdf877299efa0083c7ff247f1ed",
    "15406580735": "f04282b165de8bd72c065b313449588e5a239e4f750dab9e88163f6460560470",
}
REVIEWS = [
    ("15403431190", "ead9516cc0d9fe5f887531e6f34dc58ae0d3b8b32167f493e520e363d59e6221",
     "e21265a20d22c9618874cd166edc46ed87ad29d03e6dfb2a6ae1ceededde6c6f",
     {f"MUT-{i:02}" for i in range(1, 12)}),
    ("15406580735", "fb35fe72fc7086a4c60be07952e33946cba45658590645ebb80226834f4a6056",
     "f5e6db02c4b9733339e338a6f63c2bb7e6b61fb17cd82a0dbb670c7e883d99f9",
     {"LIFE-02", "LIFE-03", "LIFE-04"}),
]

def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()

checkout, original, output = (Path(arg).resolve() for arg in sys.argv[1:])
sys.path.insert(0, str(checkout / "platform/greenfield/ops/release"))
from assemble import assemble
from assess import assess, canonical
from review_package import collect_review

for aid, pin in ARCHIVES.items():
    if digest(original / (aid + ".zip")) != pin:
        raise ValueError("original archive digest differs for " + aid)
output.mkdir()
frozen = output / "frozen"
frozen.mkdir()
with zipfile.ZipFile(original / "15398736693.zip") as zipin:
    assert zipin.namelist() == ["h2-release-subject.tar"]
    with zipin.open("h2-release-subject.tar") as inner, tarfile.open(fileobj=inner, mode="r|") as tar:
        seen = set()
        for member in tar:
            name = Path(member.name)
            if name.is_absolute() or ".." in name.parts or name in seen or not (member.isdir() or member.isfile()):
                raise ValueError("unexpected frozen archive member")
            seen.add(name)
            tar.extract(member, frozen, filter="data")
assert digest(frozen / "dossier/manifest.json") == FROZEN_MANIFEST
assert digest(frozen / "dossier/subject.json") == SUBJECT
subject = json.loads((frozen / "dossier/subject.json").read_bytes())
manifest = json.loads((frozen / "dossier/manifest.json").read_bytes())
assert manifest["receipts"] == [] and manifest["subject"] == SUBJECT
objects = frozen / "dossier/objects"
for obj in objects.iterdir():
    assert obj.is_file() and digest(obj) == obj.name
spec = {
    "format": "sobol.release-inputs/v1", "profile": "handoff2-linux-x64",
    "inputs": {key: str(objects / pin) for key, pin in subject["inputs"].items()},
    "producerPublicKeys": [str(frozen / "producer.pub")],
    "evidence": [str(i) for i in sorted(objects.iterdir())],
    "receipts": [],
}
trust = {"format": "sobol.release-trust/v1", "reviewers": {}}
for aid, review_pin, trust_pin, mandate in REVIEWS:
    directory = output / aid
    directory.mkdir()
    with zipfile.ZipFile(original / (aid + ".zip")) as package:
        for member in package.infolist():
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", member.filename) or member.file_size > 32 << 20:
                raise ValueError("unexpected review file")
            with package.open(member) as src, (directory / member.filename).open("xb") as dest:
                shutil.copyfileobj(src, dest)
    collect_review(directory, review_pin, trust_pin, SUBJECT, SOURCE, mandate, trust, spec)
descriptor = output / "inputs.json"
descriptor.write_bytes(canonical(spec))
authority = output / "supplementary-trust.json"
authority.write_bytes(canonical(trust))
dossier = output / "dossier"
anchors = assemble(descriptor, dossier)
assert anchors["subject"] == SUBJECT and anchors["receiptCount"] == 14
assessment = assess(dossier, anchors["manifest"], authority, digest(authority), spec["profile"])
expected = set.union(*(s[-1] for s in REVIEWS))
assert set(assessment["verified"]) == expected
assert all(entry["outcome"] == "pass" for entry in assessment["verified"].values())
assert assessment["decision"] == "hold" and len(assessment["missing"]) == 132
assert not assessment["blocked"] and not assessment["activated"]
(output / "supplementary-assessment.json").write_bytes(canonical(assessment))
print(json.dumps({"source": SOURCE, "subject": SUBJECT, "frozenManifest": FROZEN_MANIFEST,
    "supplementaryManifest": anchors["manifest"], "supplementaryTrust": digest(authority),
    "supplementaryAssessment": digest(output / "supplementary-assessment.json"),
    "originalArchives": ARCHIVES, "required": len(assessment["verified"]) + len(assessment["missing"]),
    "verifiedPass": len(expected), "missing": len(assessment["missing"]), "blocked": assessment["blocked"],
    "notRun": 0, "decision": assessment["decision"], "activated": assessment["activated"]}, sort_keys=True))
