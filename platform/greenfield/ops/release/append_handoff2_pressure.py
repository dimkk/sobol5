"""Append one independently signed PERF-03 verdict while revalidating all previous Handoff 2 receipts."""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile

from assess import H2_PROFILE, assess, canonical, object_record, read_pinned, require, sha
from review_package import collect_review

CASE = "PERF-03"


def append(previous, manifest, trust, assessment, package, review_pin, trust_pin, output):
    base = previous / "dossier"
    old_trust = previous / "engineering-trust.json"
    old = assess(base, manifest, old_trust, trust, H2_PROFILE)
    require(old == object_record(previous / "assessment.json", assessment) and CASE in old["missing"],
            "different predecessor or pressure criterion already signed")
    subject = object_record(base / "subject.json", old["subject"])
    scope = subject["inputs"]["migrationScope"]
    source = object_record(base / "objects" / scope, scope)["source"]
    authority = object_record(old_trust, trust)
    spec = {"receipts": [], "evidence": []}
    collect_review(package, review_pin, trust_pin, old["subject"], source, {CASE}, authority, spec)
    index_name, receipt_name = CASE+".index.json", CASE+".receipt.json"
    packet = object_record(package / "review.json", review_pin)
    require(set(packet["receipts"]) == {receipt_name} and set(packet["evidence"]) == {index_name,"pressure-review.json"},
            "unexpected public pressure package files")
    witness = object_record(package/"pressure-review.json", packet["evidence"]["pressure-review.json"])
    index = object_record(package/index_name, packet["evidence"][index_name])
    receipt = object_record(package/receipt_name, packet["receipts"][receipt_name])
    require(receipt["body"]["outcome"] == witness["verdict"] in ("fail","not_run")
            and index["observations"] == [packet["evidence"]["pressure-review.json"]]
            and receipt["body"]["evidence"] == [packet["evidence"][index_name]]
            and index["installed"] is True and index["criterion"] == CASE and index["subject"] == witness["subject"] == old["subject"],
            "pressure verdict is not bound to the reviewed installed observations")

    with tempfile.TemporaryDirectory(dir=previous.parent) as temp:
        stage = Path(temp)
        dossier = stage / "dossier"
        shutil.copytree(base, dossier, copy_function=os.link)
        for group, slot in (("receipts","receipts"),("evidence","objects")):
            for name, anchor in packet[group].items():
                target = dossier / slot / anchor
                raw = read_pinned(package / name, anchor)
                if target.exists():
                    read_pinned(target, anchor)
                else:
                    target.write_bytes(raw)
        predecessor = object_record(base/"manifest.json", manifest)
        successor = dict(predecessor, receipts=sorted(predecessor["receipts"]+[packet["receipts"][receipt_name]]))
        (dossier/"manifest.json").unlink()  # The copied manifest links to the immutable predecessor.
        (dossier/"manifest.json").write_bytes(canonical(successor))
        trust_file = stage/"engineering-trust.json"
        trust_file.write_bytes(canonical(authority))
        updated = assess(dossier, sha(canonical(successor)), trust_file, sha(canonical(authority)), H2_PROFILE)
        require(updated["verified"] == {**old["verified"], CASE:{"outcome":witness["verdict"],"receipt":packet["receipts"][receipt_name]}}
                and set(updated["missing"]) == set(old["missing"]) - {CASE} and updated["invariantCoverage"] == old["invariantCoverage"],
                "existing signed verdicts or invariant cells changed")
        output.mkdir()
        (output/"manifest.json").write_bytes(canonical(successor))
        (output/"assessment.json").write_bytes(canonical(updated))
        (output/"engineering-trust.json").write_bytes(canonical(authority))
        (output/receipt_name).write_bytes(canonical(receipt))
        # Package metadata and the bounded signed observation suffice to reconstruct every new public object.
        # The original pressure profile stays in its issuing Actions job.
        (output/"package-index.json").write_bytes(canonical({
            "format":"sobol.h2.pressure-supplement.v1", "predecessor":{"manifest":manifest,"trust":trust,"assessment":assessment},
            "reviewSha256":review_pin,"trustSha256":trust_pin,"package":packet,"index":index,"observation":witness,
        }))
    return updated


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("previous","package","output"):
        cli.add_argument("--"+name,type=Path,required=True)
    for name in ("manifest","trust","assessment","review-pin","trust-pin"):
        cli.add_argument("--"+name,required=True)
    a=cli.parse_args()
    result=append(a.previous,a.manifest,a.trust,a.assessment,a.package,a.review_pin,a.trust_pin,a.output)
    print(json.dumps({k:result[k] for k in ("subject","manifest","trust","decision","required")},sort_keys=True))
