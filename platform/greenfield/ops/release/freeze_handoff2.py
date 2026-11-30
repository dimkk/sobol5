#!/usr/bin/env python3
"""Freeze one delivered H2 product, independently supplied job pins and test inputs."""
import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from assemble import assemble
from assess import H2_PROFILE, assess, canonical, closure_files, require, sha
from offline_bundle import extract
from recovery import digest, publish


def freeze(repo, artifacts, pins, destination):
    repo = repo.resolve(strict=True)
    artifacts = artifacts.resolve(strict=True)
    package = repo / "platform/greenfield"
    runtime = artifacts / "runtime"
    worker = artifacts / "worker"
    checkpoint = artifacts / "checkpoint"
    producer = artifacts / "siblings/reviewer-public.pem"
    archive = runtime / "sobol-engineering-linux-x64.tar.gz"
    delivery = json.loads((runtime / "delivery.json").read_bytes())
    oci = json.loads((worker / "oci-delivery.json").read_bytes())["restore"]
    require(subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip() == pins.source,
            "checkout differs from candidate source")
    require(delivery["generation"] == pins.generation and delivery["tarSha256"] == pins.runtime and
            delivery["tarBytes"] == archive.stat().st_size, "runtime coordinate mismatch")
    require(digest(runtime / "extract_kit.py") == pins.extractor == delivery["extractorSha256"] ==
            digest(package / "ops/recovery/offline_bundle.py"), "extractor coordinate mismatch")
    require(digest(worker / "worker.oci.tar") == pins.worker == oci["archiveSha256"], "worker coordinate mismatch")
    require(digest(producer) == pins.producer, "producer-held fixture key differs")
    manifest = checkpoint / "manifest.json"
    organization = checkpoint / "organization.sobol"
    require(digest(manifest) == pins.checkpoint and json.loads(manifest.read_bytes())["bundleSha256"] == digest(organization),
            "native checkpoint differs from producer export")

    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        stage = Path(work)
        kit = stage / "kit"
        extract(archive, pins.runtime, kit)
        generation = kit / "generation"
        closure = generation / "runtime.json"
        require(digest(closure) == pins.generation, "extracted runtime differs from producer output")
        contents = json.loads(closure.read_bytes())["closure"]["files"]
        inputs = {field: generation / path for field, path in closure_files(contents).items()}
        require(digest(inputs["candidateLock"]) == digest(package / "candidate.lock.json"), "wrong source lock")
        tree = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD:product"], text=True).strip()
        require(json.loads(inputs["candidateLock"].read_bytes())["sources"]["t3"]["patchedTree"] == tree,
                "delivered T3 tree differs from checkout")
        evidence = generation / "components/evidence"
        config = evidence / "worker-image.lock.json"
        require(json.loads(config.read_bytes())["linux"]["x86_64"]["imageId"] == oci["imageId"],
                "worker image differs from candidate lock")
        output = stage / "output"
        output.mkdir()
        # This key was present on the build runner for the synthetic sibling trial.
        # Record it as a producer identity and exclude it from release review.
        shutil.copyfile(producer, output / "producer.pub")
        scope = stage / "scope.json"
        scope.write_bytes(canonical({"profile": H2_PROFILE, "source": pins.source, "productTree": tree,
                                     "sourceManifestSha256": pins.checkpoint, "productionActivated": False,
                                     "scope": "synthetic Handoff 2 engineering qualification on Linux x86-64"}))
        inputs.update(runtimeClosure=closure, runtimeDelivery=runtime / "delivery.json",
                      workerDelivery=worker / "oci-delivery.json", config=config,
                      reducer=repo / "product/apps/server/src/sobol/orgTime.ts",
                      modelAndPermissions=evidence / "native-a1.json", sourceCheckpoint=organization, migrationScope=scope)
        vite_manifest = generation / "components/t3/apps/server/dist/client/.vite/manifest.json"
        config_data = {"format": "sobol.release-inputs/v1", "profile": H2_PROFILE,
                       "producerPublicKeys": ["producer.pub"], "inputs": {k: str(p) for k, p in inputs.items()},
                       "evidence": [str(manifest), str(vite_manifest)], "receipts": []}
        descriptor = output / "inputs.json"
        descriptor.write_bytes(canonical(config_data))
        dossier = output / "dossier"
        anchors = assemble(descriptor, dossier)
        subject = json.loads((dossier / "subject.json").read_bytes())
        trust = canonical({"format": "sobol.release-trust/v1", "reviewers": {}})
        trust_file = output / "initial-trust.json"
        trust_file.write_bytes(trust)
        initial = assess(dossier, anchors["manifest"], trust_file, sha(trust), H2_PROFILE)
        (output / "initial-assessment.json").write_bytes(canonical(initial))
        # The same descriptor can be assembled again after independent review on another machine.
        config_data["inputs"] = {k: "dossier/objects/" + v for k, v in subject["inputs"].items()}
        config_data["evidence"] = ["dossier/objects/" + digest(p) for p in (manifest, vite_manifest)]
        descriptor.write_bytes(canonical(config_data))
        (output / "anchors.json").write_bytes(canonical(anchors))
        publish(output, destination)
        require(not output.exists(), "choose a fresh dossier destination")
        return anchors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "artifacts", "destination"):
        parser.add_argument(name, type=Path)
    for name in ("source", "runtime", "generation", "extractor", "worker", "checkpoint", "producer"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    print(json.dumps(freeze(args.repo, args.artifacts, args, args.destination), sort_keys=True))
