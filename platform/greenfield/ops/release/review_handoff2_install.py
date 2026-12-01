#!/usr/bin/env python3
"""Independently assess LIFE-01 using the same-run second-host receipt and the frozen H2 dossier."""
import argparse
import json
import subprocess
import tempfile
from urllib.parse import quote
from pathlib import Path

from assemble import assemble
from assess import H2_PROFILE, assess, canonical, key_identity, object_record, read_pinned, require, sha
from attest import sign
from review_package import collect_review


def served_assets(dossier, inputs):
    closure_hash = inputs["runtimeClosure"]
    files = json.loads(read_pinned(dossier / "objects" / closure_hash, closure_hash, 32 << 20))["closure"]["files"]
    prefix = "components/t3/apps/server/dist/client/"
    manifest_sha = files[prefix + ".vite/manifest.json"][0]
    manifest = object_record(dossier / "objects" / manifest_sha, manifest_sha)
    routes = {"/office": files[prefix + "index.html"][0]}
    for key in ("index.html", "src/office/OfficePage.tsx", "src/office/Space.tsx"):
        entry = manifest[key]
        for asset in (entry["file"], *entry.get("css", []), *entry.get("assets", [])):
            routes["/" + quote(asset)] = files[prefix + asset][0]
    return manifest_sha, routes


def check_install(record, runtime, worker, catalog, expected_assets):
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
        "served Office assets": facts.get("officeAssetDigests") == expected_assets,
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


def check_startup_failure(health, transport, store, runtime, worker):
    runtime_sha, generation = runtime["tarSha256"], runtime["generation"]
    require(all(r.get("runtimeSha256") == runtime_sha and r.get("generation") == generation
                for r in (health, transport, store)), "startup evidence is for a different delivered kit")
    require(health.get("format") == "sobol.installed-native-health-failure.v1" and
            health.get("program") == "opencode" and health.get("phase") == "serve-health" and
            health.get("errorType") in {"ServeError", "PlatformError", "SQLiteError", "TypeError", "Error", "Unclassified"} and
            type(health.get("childStatus")) is int and -127 <= health["childStatus"] <= 255 and
            health.get("reason") in {"LISTEN_FAILED", "ENOTDIR", "ENOENT", "EACCES", "EPERM", "EROFS", "EADDRINUSE",
                                    "EADDRNOTAVAIL", "ENOSPC", "ENOMEM", "EPIPE", "EMFILE", "SQLITE_BUSY", "SQLITE_CANTOPEN",
                                    "SQLITE_TABLE_EXISTS", "UNCLASSIFIED", "EMPTY_STDERR"}, "no observed packaged process exit before readiness")
    cases = transport.get("observations", {})
    archive, tree = cases.get("wrongRuntimePin", {}), cases.get("wrongManifestPin", {})
    require(transport.get("format") == "sobol.h2.installed-delivery-controls.v1" and
            transport.get("extractorSha256") == runtime["extractorSha256"] and
            archive.get("inputSha256") == runtime_sha and archive.get("inputBytes") == runtime["tarBytes"] and
            archive.get("exitCode") == 1 and archive.get("published") is False and
            tree.get("inputSha256") == generation and tree.get("exitCode") == 1 and
            tree.get("reason") == "untrusted runtime manifest", "missing independent installed transport observation")
    require(store.get("scope") == "receiving-account-rootless-store" and store.get("archiveSha256") == worker["archiveSha256"]
            and store.get("imageId") == worker["imageId"] and store.get("architecture") == "amd64"
            and type(store.get("receiverUid")) is int and store["receiverUid"] > 0 and store.get("networkInterfaces") == ["lo"]
            and all(store.get(k) is True for k in ("workerStarted", "workerRetired", "accountDefaultStoreVerified", "independentRootlessChromiumDom")),
            "missing same-installation rootless worker evidence")
    return {"delivered archive and installed generation": True, "isolated receiving worker and Chromium": True,
            "packaged OpenCode remained running until readiness": False}


def review(frozen, expected_subject, expected_manifest, catalog_path, receipt, destination, counterexample=None,
           mutations=None, mutation_review_sha=None, mutation_trust_sha=None, packages=(), startup_failure=None):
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
    manifest_sha, expected_assets = served_assets(dossier, inputs)
    inherited = [checkpoint, manifest_sha]
    spec = {"format": "sobol.release-inputs/v1", "profile": H2_PROFILE,
            "producerPublicKeys": ["producer.pub"], "receipts": [],
            "inputs": {key: str((dossier / "objects" / value).resolve()) for key, value in inputs.items()},
            "evidence": [str((dossier / "objects" / digest).resolve()) for digest in inherited]}
    trust = {"format": "sobol.release-trust/v1", "reviewers": {}}
    trust_file = destination / "engineering-trust.json"
    if any((receipt, counterexample, startup_failure)):
        require(sum(bool(x) for x in (receipt, counterexample, startup_failure)) == 1, "conflicting install observations")
        artifacts = []
        if startup_failure:
            require(len(startup_failure) == 3, "incomplete startup observation")
            health, transport, store = (path.read_bytes() for path in startup_failure)
            observation = health
            for name, raw in (("install-transport.json", transport), ("install-worker.json", store)):
                (destination / name).write_bytes(raw)
                artifacts.append((name, sha(raw)))
        else:
            observation = (receipt if receipt is not None else counterexample).read_bytes()
        registry = json.loads(catalog_path.read_bytes())
        catalog = registry if isinstance(registry, list) else registry["operations"]
        observed = json.loads(observation)
        if receipt is not None:
            checks = check_install(observed, runtime, worker, catalog, expected_assets)
            outcome = "pass" if all(checks.values()) else "fail"
        elif startup_failure:
            checks = check_startup_failure(observed, json.loads(transport), json.loads(store), runtime, worker)
            outcome = "fail"
        else:
            require(observed.get("schema") == "sobol.h2.receiver-counterexample.v1" and
                    observed.get("disposition") == "hold" and observed.get("runtimeSha256") == runtime["tarSha256"]
                    and observed.get("generation") == runtime["generation"], "unrelated receiver counterexample")
            checks = {}
            outcome = "not_run"
        evidence = destination / "receiver.json"
        evidence.write_bytes(observation)
        decision = destination / "checks.json"
        decision.write_bytes(canonical(checks))
        index = destination / "life-01.json"
        index.write_bytes(canonical({"format": "sobol.h2-execution.v1", "criterion": "LIFE-01",
                                    "subject": expected_subject, "runtimeSha256": runtime["tarSha256"],
                                    "workerSha256": worker["archiveSha256"], "installed": True,
                                    "counts": {"executed": int(outcome != "not_run"), "assertions": len(checks),
                                               "skipped": int(outcome == "not_run"),
                                               "failed": sum(not passed for passed in checks.values())},
                                    "observations": [sha(observation), sha(decision.read_bytes()), *(digest for _, digest in artifacts)]}))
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
            spec["evidence"].extend(name for name, _ in artifacts)
    if mutations is not None:
        collect_review(mutations, mutation_review_sha, mutation_trust_sha, expected_subject, scope["source"],
                       {f"MUT-{number:02d}" for number in range(1, 12)}, trust, spec)
    mandates = {"office-time": {"OF-12"}, "repair": {"E2E-01"}, "experiment": {"E2E-02"}, "office-primary":{"OF-01", "OF-04", "OF-05", "OF-11"}, "concurrency":{"MODEL-02"}, "mcp-scale":{"MC-30"}, "intent":{"UT-05"}, "physical":{"INT-04"}, "graph": {"PROP-01", "PROP-02", "PROP-03", "PROP-04", "UT-03"}, "delivery": {"LIFE-06"},
                "transfer-failure": {"E2E-03"},
                "sqlite-writer": {"INT-01"}, "sqlite-stream": {"INT-02"},
                "office-pressure": {"PERF-03"},
                "contract": {"CON-01"}, "manifest": {"CON-05"},
                "lifecycle": {"LIFE-02", "LIFE-03", "LIFE-04"},
                "mcp-input": {"MC-27"},
                "mcp-read": {"MC-12", "MC-13", "MC-14", "MC-18"},
                "mcp-browser":{"MC-16","MC-17"}, "mcp-branches":{"MC-09","MC-10"},
                "mcp": {"MC-01", "MC-04", "MC-05", "MC-25", "MC-28"}}
    for family, directory, review_sha, trust_sha in packages:
        require(family in mandates, "unassigned reviewer scope")
        collect_review(Path(directory), review_sha, trust_sha, expected_subject, scope["source"],
                       mandates[family], trust, spec, required_outcome="fail" if family == "transfer-failure" else None)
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
    subject_objects = set(inputs.values())
    spec["evidence"] = ["dossier/objects/" + path.name for path in sorted((reviewed / "objects").iterdir())
                        if path.name not in subject_objects]
    spec["receipts"] = ["dossier/receipts/" + path.name for path in sorted((reviewed / "receipts").iterdir())]
    spec_path.write_bytes(canonical(spec))
    families = {**mandates, "installation": {"LIFE-01"}, "mutations": {f"MUT-{n:02d}" for n in range(1, 12)}}
    reviewers = {}
    for family, criteria in families.items():
        for criterion in criteria:
            reviewers.setdefault(criterion, []).append(family)
    required = sorted(set(result["missing"]) | set(result["verified"]))
    require(set(reviewers) <= set(required) and len(required) == result["required"], "collector outside release scope")
    (destination / "criterion-collectors.json").write_bytes(canonical({
        "format": "sobol.h2-criterion-collectors.v1", "subject": expected_subject,
        "reviewers": {criterion: ", ".join(sorted(reviewers[criterion])) if criterion in reviewers else None
                      for criterion in required},
    }))
    (destination / "assessment.json").write_bytes(canonical(result))
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("frozen", "catalog", "destination"):
        p.add_argument(field, type=Path)
    result = p.add_mutually_exclusive_group()
    result.add_argument("--receipt", type=Path)
    result.add_argument("--counterexample", type=Path)
    result.add_argument("--startup-failure", nargs=3, type=Path, metavar=("HEALTH", "DELIVERY", "WORKER"))
    p.add_argument("--subject", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--mutations", type=Path)
    p.add_argument("--mutation-review-sha")
    p.add_argument("--mutation-trust-sha")
    p.add_argument("--review", nargs=4, action="append", default=[],
                   metavar=("SCOPE", "DIRECTORY", "REVIEW_SHA256", "TRUST_SHA256"))
    a = p.parse_args()
    pins = (a.mutations, a.mutation_review_sha, a.mutation_trust_sha)
    if any(pins) and not all(pins):
        p.error("mutation review requires its directory and both output anchors")
    print(json.dumps(review(a.frozen, a.subject, a.manifest, a.catalog, a.receipt, a.destination, a.counterexample,
                            a.mutations, a.mutation_review_sha, a.mutation_trust_sha, a.review, a.startup_failure), sort_keys=True))
