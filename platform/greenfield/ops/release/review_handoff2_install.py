#!/usr/bin/env python3
"""Independently assess LIFE-01 using the same-run second-host receipt and the frozen H2 dossier."""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from assemble import assemble
from assess import H2_PROFILE, assess, canonical, key_identity, object_record, require, sha
from attest import sign


def check_install(record, runtime, worker, catalog):
    probe = record.get("nativeOfficeMcp", {})
    unpacked = record.get("runtime", {})
    health = record.get("health", {})
    facts = health.get("health", {})
    restored = record.get("worker", {})
    tools = {row["mcpName"] for row in catalog}
    observed_catalog = probe.get("catalog", [])
    paused_seq = probe.get("paused", {}).get("commitSeq")
    work_seq = probe.get("work", {}).get("commitSeq")
    checks = {
        "fresh receiver": record.get("format") == "sobol.second-linux-host-install.v1"
            and record.get("verdict") == "pass" and record.get("checkoutBuilt") is False,
        "delivered archive": unpacked.get("tarSha256") == probe.get("runtimeSha256") == runtime["tarSha256"]
            and record.get("runtimeTarBytes") == runtime["tarBytes"],
        "installed generation": health.get("anchor") == unpacked.get("generation") == probe.get("generation") == runtime["generation"],
        "native owner authentication": facts.get("t3Authenticated") is True,
        "served Office assets": bool(facts.get("officeAssetDigests", {}).get("/office")),
        "installed browser interaction": probe.get("scope") == "installed-office-mcp-draft-and-history"
            and probe.get("forcedWebGlLossReachedTable") is True and type(work_seq) is int
            and type(paused_seq) is int and paused_seq > work_seq > 0,
        "native MCP operations": len(tools) == len(observed_catalog) == 36 and set(observed_catalog) == tools
            and probe.get("schema") == "sobol.h2.installed-probe.v1",
        "restored OCI": restored.get("archiveSha256") == worker["archiveSha256"] and
            restored.get("imageId") == worker["imageId"] and restored.get("architecture") == "amd64",
        "independent Chromium": record.get("independentRootlessChromiumDom") is True,
    }
    return checks


def review(frozen, expected_subject, expected_manifest, catalog_path, receipt, destination):
    dossier = frozen / "dossier"
    manifest = object_record(dossier / "manifest.json", expected_manifest)
    require(manifest["subject"] == expected_subject and not manifest["receipts"], "unexpected starting dossier")
    subject = object_record(dossier / "subject.json", expected_subject)
    inputs = subject["inputs"]
    runtime = object_record(dossier / "objects" / inputs["runtimeDelivery"], inputs["runtimeDelivery"])
    worker = object_record(dossier / "objects" / inputs["workerDelivery"], inputs["workerDelivery"])["restore"]
    destination.mkdir()
    scope = object_record(dossier / "objects" / inputs["migrationScope"], inputs["migrationScope"])
    checkpoint = scope["sourceManifestSha256"]
    object_record(dossier / "objects" / checkpoint, checkpoint)
    (destination / "producer.pub").write_bytes((frozen / "producer.pub").read_bytes())
    require([key_identity(destination / "producer.pub")] == subject["producerKeys"], "producer identity differs")
    spec = {"format": "sobol.release-inputs/v1", "profile": H2_PROFILE,
            "producerPublicKeys": ["producer.pub"], "receipts": [],
            "inputs": {key: str((dossier / "objects" / value).resolve()) for key, value in inputs.items()},
            "evidence": [str((dossier / "objects" / checkpoint).resolve())]}
    trust = {"format": "sobol.release-trust/v1", "reviewers": {}}
    trust_file = destination / "engineering-trust.json"
    if receipt is not None:
        observation = receipt.read_bytes()
        registry = json.loads(catalog_path.read_bytes())
        catalog = registry if isinstance(registry, list) else registry["operations"]
        checks = check_install(json.loads(observation), runtime, worker, catalog)
        outcome = "pass" if all(checks.values()) else "fail"
        evidence = destination / "receiver.json"
        evidence.write_bytes(observation)
        decision = destination / "checks.json"
        decision.write_bytes(canonical(checks))
        index = destination / "life-01.json"
        index.write_bytes(canonical({"format": "sobol.h2-execution.v1", "criterion": "LIFE-01",
                                    "subject": expected_subject, "runtimeSha256": runtime["tarSha256"],
                                    "workerSha256": worker["archiveSha256"], "installed": True,
                                    "counts": {"executed": 1, "assertions": len(checks), "skipped": 0,
                                               "failed": sum(not passed for passed in checks.values())},
                                    "observations": [sha(observation), sha(decision.read_bytes())]}))
        with tempfile.TemporaryDirectory() as tmp:
            private = Path(tmp) / "review.key"
            public = destination / "reviewer.pub"
            subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", private], check=True)
            subprocess.run(["openssl", "pkey", "-in", private, "-pubout", "-out", public], check=True)
            reviewer = key_identity(public)
            trust["reviewers"][reviewer] = {"publicKey": public.read_text(), "criteria": ["LIFE-01"]}
            trust_file.write_bytes(canonical(trust))
            signed = destination / "life-01-receipt.json"
            sign(dossier, expected_subject, H2_PROFILE, trust_file, sha(trust_file.read_bytes()),
                 reviewer, private, "LIFE-01", outcome, [index], signed)
            spec["receipts"].append(signed.name)
            spec["evidence"].extend(p.name for p in (evidence, decision, index))
    else:
        trust_file.write_bytes(canonical(trust))
    spec_path = destination / "inputs.json"
    spec_path.write_bytes(canonical(spec))
    reviewed = destination / "dossier"
    anchors = assemble(spec_path, reviewed)
    require(anchors["subject"] == expected_subject, "reviewed subject differs")
    trust_sha = sha(trust_file.read_bytes())
    result = assess(reviewed, anchors["manifest"], trust_file, trust_sha, H2_PROFILE)
    # Preserve a portable reassembly descriptor next to the reviewed content-addressed files.
    spec["inputs"] = {field: "dossier/objects/" + digest for field, digest in inputs.items()}
    spec["evidence"][0] = "dossier/objects/" + checkpoint
    spec_path.write_bytes(canonical(spec))
    (destination / "assessment.json").write_bytes(canonical(result))
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("frozen", "catalog", "destination"):
        p.add_argument(field, type=Path)
    p.add_argument("--receipt", type=Path)
    p.add_argument("--subject", required=True)
    p.add_argument("--manifest", required=True)
    a = p.parse_args()
    print(json.dumps(review(a.frozen, a.subject, a.manifest, a.catalog, a.receipt, a.destination), sort_keys=True))
