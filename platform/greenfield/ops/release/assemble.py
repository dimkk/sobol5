#!/usr/bin/env python3
"""Collect explicit release inputs into an immutable Linux dossier for independent assessment."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from assess import registry_for, subject_fields, bounded, canonical, key_identity, regular, require, sha

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "recovery"))
from recovery import flush, publish


def record(parent, name, value):
    payload = canonical(value)
    with (parent / name).open("xb") as output:
        output.write(payload)
        output.flush()
        os.fsync(output.fileno())
    return sha(payload)


def collect(source, directory):
    digest = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=directory) as temporary:
        with regular(source) as stream:
            before = os.fstat(stream.fileno())
            for block in iter(lambda: stream.read(1 << 20), b""):
                digest.update(block)
                temporary.write(block)
            after = os.fstat(stream.fileno())
            require((before.st_size, before.st_ctime_ns) == (after.st_size, after.st_ctime_ns),
                    "release input changed during collection")
        temporary.flush()
        os.fsync(temporary.fileno())
        hexdigest = digest.hexdigest()
        try:
            os.link(temporary.name, directory / hexdigest)
        except FileExistsError:
            pass  # Identical bytes already collected in this new staging directory.
    return hexdigest


def assemble(descriptor, destination):
    spec = json.loads(bounded(descriptor, 4 << 20))
    require(isinstance(spec, dict), "expected release input object")
    require(spec.get("format") == "sobol.release-inputs/v1" and
            set(spec) == {"format", "profile", "inputs", "producerPublicKeys", "receipts", "evidence"},
            "invalid release input description")
    require(set(spec["inputs"]) == subject_fields(spec["profile"]), "incomplete release input paths")
    require(spec["profile"] in json.loads(registry_for(spec["profile"]).read_bytes())["profiles"], "unknown profile")
    for name in ("producerPublicKeys", "receipts", "evidence"):
        require(isinstance(spec[name], list) and all(isinstance(p, str) and p for p in spec[name]),
                "expected an explicit list of input files")
    require(isinstance(spec["inputs"], dict) and all(isinstance(p, str) and p for p in spec["inputs"].values()),
            "expected explicit subject file paths")
    require(spec["producerPublicKeys"], "producer public key required")
    keys = sorted({key_identity(descriptor.parent / name) for name in spec["producerPublicKeys"]})
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "dossier"
        objects, receipts = stage / "objects", stage / "receipts"
        stage.mkdir(mode=0o700)
        objects.mkdir(mode=0o700)
        receipts.mkdir(mode=0o700)
        pins = {key: collect(descriptor.parent / path, objects) for key, path in spec["inputs"].items()}
        for path in spec["evidence"]:
            collect(descriptor.parent / path, objects)
        hashes = sorted(collect(descriptor.parent / path, receipts) for path in spec["receipts"])
        require(len(hashes) == len(set(hashes)), "duplicate receipt")
        subject = record(stage, "subject.json", {"format": "sobol.release-subject/v1", "profile": spec["profile"],
                         "registry": sha(registry_for(spec["profile"]).read_bytes()), "producerKeys": keys, "inputs": pins})
        manifest = record(stage, "manifest.json", {"format":"sobol.release-dossier/v1", "subject":subject,
                                                   "receipts":hashes})
        for path in (objects, receipts, stage):
            flush(path)
        publish(stage, destination)
        require(not stage.exists(), "destination exists; use a new dossier path")
    return {"subject":subject, "manifest":manifest, "receiptCount":len(hashes), "profile":spec["profile"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("descriptor", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(assemble(args.descriptor, args.destination), sort_keys=True))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"could not assemble release: {exc}\n")


if __name__ == "__main__":
    main()
