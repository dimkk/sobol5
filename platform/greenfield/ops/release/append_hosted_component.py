"""Append the hosted UT-01 result to the previously issued dcdc LIFE and pressure assessment."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import append_handoff2_reviews as detached
import append_reviewed_pressure as pressure

require = detached.need
SOURCE, SUBJECT = pressure.SOURCE, pressure.SUBJECT
PRIOR = (15461667128, 25486, "7fc7d8b1a72a22f16d3511ee1f6a9548a3fb206d51ce9b2eb9c82ff26e55f41a")
PRIOR_MANIFEST = "3d1ffc160b3b4c016162ae3de929f8c5c58c3e1da47a832a95a113040ffb804e"
ISSUER = {
    "run": 46596827425, "attempt": 1, "verifierSource": "b6e3e3d74d52352872cf33e66da8f9b200aa4f82",
    "branch": "qualification/h2-org-transition-review", "workflow": ".github/workflows/h2-org-transition-review.yml",
    "workflowSha256": "801c8cf014d659ccf33cfe4c3e6bab2447e4ac9a6805180637c47b427edc5906",
    "job": 142467908058, "jobName": "review", "signStep": "Sign UT-01 and verify the verdict with the stock assessor",
    "uploadStep": "Publish the independent UT-01 review package", "artifact": 15462590584, "artifactName": "h2-reviewed-UT-01-1",
    "zipBytes": 11963, "zipSha256": "786ae540c60a17ca49f44d93a0fefc8f29e9cead789cf62cf15edb3a8ad07ccb", "criterion": "UT-01",
    "review": "d700aaadcfe53a8f699910e7eb7413a935c7419ec20e90989d0127a43f3b5ee4",
    "trust": "b53f15083d91e85668e93a79abcf06a3718aa5572f2f4ad27a53fa55bc08146c",
    "receipt": "8770675d69af07ab0a135680df17820562d7949f4d84b2d3976a7eee8018bd52",
}
RAW = "9e99bbc23781bcef5cf45547c6ba87e1f3dfd96b1136a6027b3b8e2b3b7d9501"
POINTERS = {("INV-01", "positive"): "/cases/2", ("INV-01", "invalid-command"): "/cases/20",
            ("INV-01", "replay-fork"): "/cases/5", ("INV-05", "positive"): "/cases/17",
            ("INV-05", "invalid-command"): "/cases/16"}


def original_predecessor():
    job = detached.gh("actions/jobs/142466701749")
    artifact = detached.gh("actions/artifacts/" + str(PRIOR[0]))
    source = "69172fb282e55dca14a5f0694c5829b415829fc9"
    require((job["run_id"], job["head_sha"], job["run_attempt"], job["name"], job["conclusion"])
            == (46596423377, source, 1, "assess", "success"), "different previous assessor")
    owner = artifact["workflow_run"]
    require((owner["id"], owner["head_sha"], owner["repository_id"], owner["head_repository_id"])
            == (job["run_id"], source, detached.REPO_ID, detached.REPO_ID), "wrong previous producer")
    require((artifact["name"], artifact["id"], artifact["size_in_bytes"], artifact["digest"])
            == ("h2-dcdc-assessment-with-pressure-1", PRIOR[0], PRIOR[1], "sha256:" + PRIOR[2]), "wrong previous archive")
    log = detached.gh("actions/jobs/142466701749/logs", raw=True).decode("utf-8-sig")
    records = [line.partition(" ")[2] for line in log.splitlines()]
    require(records.count("Artifact h2-dcdc-assessment-with-pressure-1.zip successfully finalized. Artifact ID " + str(PRIOR[0])) == 1,
            "previous assessor did not issue this archive")
    require(sum(line.startswith("{") and PRIOR_MANIFEST in line for line in records) == 1, "previous assessed manifest missing")


def verify_cells(old, current, added):
    require(set(old["missing"]) - {"UT-01"} == set(current["missing"]) and "UT-01" in old["missing"], "unexpected criterion replacement")
    require(current["verified"] == {**old["verified"], "UT-01": {"receipt": added["receipt"], "outcome": "pass"}},
            "previous verified criterion changed")
    require(all(old[k] == current[k] for k in ("subject", "profile", "registry", "required")) and current["required"] == 146,
            "release registry changed")
    before, after = old["invariantCoverage"], current["invariantCoverage"]
    require(before["registry"] == after["registry"] and before["required"] == after["required"] == 77
            and before["cells"].keys() == after["cells"].keys(), "changed invariant registry")
    extra = {}
    for invariant, row in before["cells"].items():
        require(row.keys() == after["cells"][invariant].keys(), "different invariant dimensions")
        for dimension, previous in row.items():
            previous_bag = Counter(map(detached.canonical, previous))
            current_bag = Counter(map(detached.canonical, after["cells"][invariant][dimension]))
            require(not (previous_bag - current_bag), "previous invariant observation disappeared")
            for proof_bytes in (current_bag - previous_bag).elements():
                key = (invariant, dimension)
                proof = json.loads(proof_bytes)
                require(key not in extra and key in POINTERS and proof["pointer"] == POINTERS[key]
                        and proof["receipt"] == added["receipt"] and proof["reviewer"] == added["signer"]
                        and proof["evidence"] == RAW and proof["criterion"] == "UT-01", "unassigned invariant evidence")
                extra[key] = not previous
    require(extra.keys() == POINTERS.keys() and sum(extra.values()) == 3, "missing or different component coverage")
    return sum(extra.values())


def combine(stock, collect, append_pressure, plan, downloads, normal, life_packet, component, renderer, out):
    require(not out.exists(), "assessment destination already exists")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        tmp = Path(tmp)
        published = pressure.members(downloads, PRIOR)
        reconstructed = tmp / "previous"
        pressure.combine(stock, collect, append_pressure, plan, downloads, normal, life_packet, renderer, reconstructed)
        require(published == {f.name: f.read_bytes() for f in reconstructed.iterdir()}, "previous issued archive did not reproduce")
        old = json.loads(published["assessment.json"])
        previous_manifest = json.loads(published["manifest.json"])
        require(pressure.digest(published["manifest.json"]) == PRIOR_MANIFEST and old["manifest"] == PRIOR_MANIFEST,
                "wrong previous manifest")
        dossier = tmp / "dossier"
        shutil.copytree(normal / "dossier", dossier)
        authority = detached.read(normal / "engineering-trust.json")
        pressure_packet = tmp / "pressure"
        pressure.pressure_package(stock, pressure.members(downloads, pressure.SIGNED_ZIP), pressure_packet)
        pressure_spec = {"criterion": "PERF-03", "review": pressure.REVIEW, "trust": pressure.TRUST, "receipt": pressure.RECEIPT}
        previous_receipts = set(detached.read(dossier / "manifest.json")["receipts"])
        for pkg, spec in [(life_packet, plan["reviews"][0]), (pressure_packet, pressure_spec)]:
            entry = detached.add_package(stock, collect, pkg, spec, SUBJECT, SOURCE, authority, dossier, tmp / spec["criterion"])
            previous_receipts.add(entry["receipt"])
        require(previous_receipts == set(previous_manifest["receipts"]) and len(previous_receipts) == 51
                and all(detached.filehash(dossier / "receipts" / h) == h for h in previous_receipts)
                and detached.canonical(authority) == published["engineering-trust.json"], "predecessor receipts or authority changed")
        require(set(p.name for p in component.iterdir()) == {"review.json", "reviewer.pub", "trust.json", "UT-01.receipt.json",
                "UT-01.index.json", "org-transition-review.json", "org-transitions.json"}, "unexpected component package")
        entry = detached.add_package(stock, collect, component, ISSUER, SUBJECT, SOURCE, authority, dossier, tmp / "issued")
        raw = detached.pinned(component / "org-transitions.json", RAW)
        provenance = detached.read(component / "org-transition-review.json")
        index = detached.read(component / "UT-01.index.json")
        require(entry["outcome"] == "pass" and len(raw["cases"]) == 21 and len(raw["objects"]) == 58
                and (provenance["observerRun"], provenance["observerJob"], provenance["artifactId"]) == (46593828555, 142457927808, 15460273096)
                and (provenance["source"], provenance["reviewerSource"], provenance["rawSha256"]) == (SOURCE, ISSUER["verifierSource"], RAW)
                and index["installed"] is False and index["source"] == SOURCE and index["subject"] == SUBJECT,
                "unaligned component scope or authority")
        stage = tmp / "output"
        stage.mkdir()
        successor = dict(previous_manifest, receipts=sorted([*previous_receipts, entry["receipt"]]))
        manifest = detached.put(dossier / "manifest.json", successor)
        trust = detached.put(stage / "engineering-trust.json", authority)
        current = stock.assess(dossier, manifest, stage / "engineering-trust.json", trust, stock.H2_PROFILE)
        gain = verify_cells(old, current, entry)
        require(all(detached.filehash(dossier / "receipts" / h) == h for h in previous_receipts), "previous receipt changed")
        result = detached.put(stage / "assessment.json", current)
        shutil.copyfile(dossier / "manifest.json", stage / "manifest.json")
        shutil.copyfile(component / "UT-01.receipt.json", stage / "UT-01.receipt.json")
        subprocess.run([sys.executable, "-B", renderer, "--assessment", stage / "assessment.json", "--assessment-sha256", result,
                        "--registry", Path(stock.__file__).parent / "h2-registry.json", "--manifest", stage / "manifest.json",
                        "--trust", stage / "engineering-trust.json", "--receipts", dossier / "receipts", "--output", stage / "release-gate.md"], check=True)
        lineage = {"format": "sobol.h2.hosted-component-addendum.v1", "source": SOURCE, "subject": SUBJECT, "issuer": ISSUER,
                   "predecessor": {"run": 46596423377, "job": 142466701749, "archive": list(PRIOR), "manifest": PRIOR_MANIFEST},
                   "unchangedReceipts": len(previous_receipts), "observedAdditionalCells": gain}
        detached.put(stage / "input-coordinates.json", lineage)
        stage.rename(out)
        return {"source": SOURCE, "subject": SUBJECT, "manifest": manifest, "trust": trust, "assessment": result,
                "counts": dict(Counter(v["outcome"] for v in current["verified"].values())), "missing": len(current["missing"]),
                "cells": 77-len(current["invariantCoverage"]["missing"]), "unchangedReceipts": len(previous_receipts),
                "decision": current["decision"], "files": {p.name: detached.filehash(p) for p in out.iterdir()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("downloads", "plan", "renderer", "out", "stock"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    plan = detached.pinned(args.plan, pressure.LIFE_PIN)
    detached.valid_plan(plan, SOURCE, pressure.RUN)
    detached.authenticate(plan["base"], is_base=True)
    detached.authenticate(plan["reviews"][0], is_base=False)
    pressure.origin()
    original_predecessor()
    detached.authenticate(ISSUER, is_base=False)
    stock, collect = detached.stock_modules(args.stock, SOURCE)
    from append_handoff2_pressure import append
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
        t = Path(temp)
        normal = detached.extract_zip(plan["base"], args.downloads, t / "normal", is_base=True)
        life = detached.extract_zip(plan["reviews"][0], args.downloads, t / "life", is_base=False)
        component = detached.extract_zip(ISSUER, args.downloads, t / "component", is_base=False)
        print(json.dumps(combine(stock, collect, append, plan, args.downloads, normal, life, component, args.renderer, args.out), sort_keys=True))


if __name__ == "__main__":
    main()
