#!/usr/bin/env python3
"""Seal an alternate, digest-pinned Node patch on an already qualified installation."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.dont_write_bytecode = True

from recovery import canonical, digest, flush, publish, require
from runtime_generation import check, fingerprints


ARCHIVE = "node-linux-x64-26.13.0.tgz"
INTEGRITY = "htDjfwY7BoZVaScoMe5l9zaxHahkm1GWNjL/HYPNG+/W2b7b9tPoxDaPWogacLSPtTnsscW0AkOtZOZn/7XeyA=="
SOURCE = "26.13.1"
TARGET = "26.13.0"


def unpack_node(archive, node):
    with archive.open("rb") as raw:
        sha = hashlib.sha512()
        for chunk in iter(lambda: raw.read(1 << 20), b""):
            sha.update(chunk)
        require(base64.b64encode(sha.digest()).decode() == INTEGRITY, "Node package integrity mismatch")
        raw.seek(0)
        with tarfile.open(fileobj=raw, mode="r:gz") as package:
            matches = [m for m in package if m.name == "package/bin/node"]
            require(len(matches) == 1 and matches[0].isfile() and 0 < matches[0].size < 300 << 20,
                    "expected one bounded Node executable")
            with package.extractfile(matches[0]) as source, node.open("xb") as out:
                shutil.copyfileobj(source, out)
    node.chmod(0o500)


def stage(base, original_anchor, archive, destination):
    base = base.resolve(strict=True)
    require(not destination.resolve().is_relative_to(base), "stage the separate generation outside its source")
    original = check(base, original_anchor)
    require(original["node"] == "v" + SOURCE, "unexpected starting Node patch")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".node-generation-") as temp:
        root = Path(temp) / "generation"
        # Native files are private and verified separately, including after relocation.
        # Filesystems supporting reflinks can reuse their data blocks.
        subprocess.run(["cp", "-a", "--reflink=auto", "--", base, root], check=True)
        node = root / "bin/node"
        node.unlink()
        unpack_node(archive, node)
        record = json.loads((base / "runtime.json").read_bytes())
        record["node"] = TARGET
        record["toolchainChange"] = {"derivedFrom":original_anchor, "package":ARCHIVE, "integrity":"sha512-"+INTEGRITY}
        record["closure"] = fingerprints(root)
        manifest = root / "runtime.json"
        manifest.unlink()
        manifest.write_bytes(canonical(record))
        manifest.chmod(0o400)
        anchor = digest(manifest)
        # A crash cannot publish a pointer to unwritten executable content.
        for folder, _, names in os.walk(root, topdown=False):
            for name in names:
                file = Path(folder) / name
                if not file.is_symlink():
                    flush(file)
            flush(Path(folder))
        publish(root, destination)
    return check(destination, anchor)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path)
    p.add_argument("archive", type=Path)
    p.add_argument("generation", type=Path)
    p.add_argument("--expect", required=True)
    args = p.parse_args()
    try:
        result = stage(args.base, args.expect, args.archive, args.generation)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
        p.exit(1, f"Alternate Node generation stopped: {exc}\n")
    print(json.dumps(result, sort_keys=True))
