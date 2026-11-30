#!/usr/bin/env python3
"""Retain a locked OCI worker image and restore it into a separate local rootless Podman store."""
import argparse
import contextlib
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

from recovery import digest, flush, require

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "worker"))
import worker


MAX_PACKED = 5 << 30
MAX_EXPANDED = 8 << 30
HEX = re.compile(r"sha256:([0-9a-f]{64})")


def hash_stream(source, limit):
    total = 0
    h = hashlib.sha256()
    while chunk := source.read(1 << 20):
        total += len(chunk)
        require(total <= limit, "image size limit exceeded")
        h.update(chunk)
    return "sha256:" + h.hexdigest(), total


def validate(archive, pin, arch):
    info = archive.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_PACKED, "expected a bounded regular OCI tar")
    members = {}
    with tarfile.open(archive, mode="r:") as image:
        for entry in image:
            name = entry.name.removeprefix("./")
            if entry.isdir() and name in {"", ".", "blobs", "blobs/sha256"}:
                continue
            require(len(members) < 1024 and name not in members and entry.isfile() and not entry.sparse
                    and (name in {"index.json", "oci-layout"} or re.fullmatch(r"blobs/sha256/[0-9a-f]{64}", name)),
                    "unsupported or duplicate OCI archive entry")
            members[name] = entry

        seen = {"index.json", "oci-layout"}
        def read_json(name):
            entry = members[name]
            require(entry.size < 16 << 20, "oversized OCI metadata")
            with image.extractfile(entry) as f:
                return json.load(f)
        def descriptor(d):
            m = HEX.fullmatch(d["digest"])
            require(m is not None, "unsupported image digest")
            name = "blobs/sha256/" + m.group(1)
            seen.add(name)
            member = members[name]
            require(member.size == d["size"], "OCI entry size differs")
            with image.extractfile(member) as f:
                require(hash_stream(f, MAX_PACKED)[0] == d["digest"], "OCI entry checksum differs")
            return name
        require(read_json("oci-layout")["imageLayoutVersion"] == "1.0.0", "unsupported OCI layout")
        index = read_json("index.json")
        require(index["schemaVersion"] == 2 and len(index["manifests"]) == 1, "expected one platform image")
        manifest = read_json(descriptor(index["manifests"][0]))
        require(manifest["schemaVersion"] == 2 and manifest["config"]["digest"] == pin, "worker image ID differs")
        config = read_json(descriptor(manifest["config"]))
        require(config["os"] == "linux" and config["architecture"] == arch and config["rootfs"]["type"] == "layers",
                "worker OS or architecture differs")
        layers, diffs = manifest["layers"], config["rootfs"]["diff_ids"]
        require(0 < len(layers) == len(diffs) <= 128, "invalid image layer count")
        expanded = 0
        for layer, actual in zip(layers, diffs):
            name = descriptor(layer)
            kind = layer["mediaType"]
            require(kind in {"application/vnd.oci.image.layer.v1.tar", "application/vnd.oci.image.layer.v1.tar+gzip",
                             "application/vnd.docker.image.rootfs.diff.tar.gzip"}, "unsupported layer compression")
            with contextlib.ExitStack() as stack:
                raw = stack.enter_context(image.extractfile(members[name]))
                decoded = raw if kind.endswith(".tar") else stack.enter_context(gzip.GzipFile(fileobj=raw, mode="rb"))
                calculated, size = hash_stream(decoded, MAX_EXPANDED - expanded)
                require(calculated == actual, "layer bytes disagree with the locked rootfs")
                expanded += size
        require(seen == members.keys(), "unreferenced objects in worker archive")
    return {"imageId": pin, "architecture": arch, "layers": len(layers), "expandedBytes": expanded,
            "archiveSha256": digest(archive)}


def lock():
    _, pin = worker.locked_image()
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine())
    require(arch and platform.system() == "Linux", "unsupported worker image platform")
    return pin, arch


def retain(archive):
    worker.local_rootless()
    pin, arch = lock()
    require(worker.inspect("image", pin)["Id"].removeprefix("sha256:") == pin[7:], "locked image unavailable locally")
    with tempfile.TemporaryDirectory(dir=archive.parent, prefix=".oci-retain-") as tmp:
        out = Path(tmp) / "image.tar"
        worker.engine("image", "save", "--format", "oci-archive", "--output", str(out), pin, timeout=600)
        record = validate(out, pin, arch)
        out.chmod(0o400)
        flush(out)
        try:
            os.link(out, archive)
        except FileExistsError:
            # Some engines re-encode tar headers for every save. The existing
            # archive is retained if its complete runtime bytes still match the pin.
            record = validate(archive, pin, arch)
        flush(archive.parent)
    return record


def restore(archive, expected, store):
    pin, arch = lock()
    require(os.geteuid() != 0, "a non-root local Linux user is required")
    require(len(os.fsencode((store / "run").absolute())) <= 50,
            "choose a shorter dedicated store; Podman limits the runroot to 50 bytes")
    require(validate(archive, pin, arch)["archiveSha256"] == expected, "OCI archive differs from trusted transport digest")
    require(not store.is_symlink(), "invalid store")
    store.mkdir(mode=0o700, exist_ok=True)
    info = store.stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700, "store must be private")
    # Refuse a pre-existing foreign engine even if its directory is empty. All
    # operations below select this store explicitly and leave native defaults alone.
    guard_path = store / "sobol-oci.lock"
    try:
        fd = os.open(guard_path, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    except FileExistsError:
        fd = os.open(guard_path, os.O_NOFOLLOW | os.O_RDWR)
    with os.fdopen(fd, "r+b") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        require(guard.read() in {b"", pin.encode()}, "store belongs to another image generation")
        if guard.tell() == 0:
            require({p.name for p in store.iterdir()} == {guard_path.name}, "refusing a populated engine directory")
            guard.write(pin.encode())
            guard.flush()
            os.fsync(guard.fileno())
            flush(store)
        def engine(*args, check=True):
            return worker.engine("--root", str(store / "images"), "--runroot", str(store / "run"),
                                 "--storage-driver=vfs", "--events-backend=file", *args, check=check, timeout=600)
        for sub in ("images", "run"):
            require(not (store / sub).is_symlink(), "unsafe local store path")
        require(engine("info", "--format", "{{.Host.Security.Rootless}}").stdout.strip() == "true",
                "selected engine is not rootless")
        return load_verified(archive, expected, engine, store, "dedicated-rootless-store")


def load_verified(archive, expected, engine, scratch, scope):
    pin, arch = lock()
    # Validate a private snapshot, then use that same file for the offline load.
    with tempfile.TemporaryDirectory(dir=scratch, prefix=".oci-load-") as tmp:
        retained = Path(tmp) / "image.tar"
        shutil.copyfile(archive, retained)
        result = validate(retained, pin, arch)
        require(result["archiveSha256"] == expected, "transport bytes changed during restore")
        exists = engine("image", "exists", pin, check=False).returncode
        require(exists in (0, 1), "cannot query selected local image store")
        if exists == 1:
            engine("image", "load", "--input", str(retained))
    actual = json.loads(engine("image", "inspect", pin).stdout)[0]
    require(actual["Id"].removeprefix("sha256:") == pin[7:] and actual["Architecture"] == arch
            and actual["Os"] == "linux", "loaded worker identity differs")
    return {**result, "scope": scope, "containersStarted": 0}


def install(archive, expected):
    worker.local_rootless()
    def engine(*args, **kwargs):
        return worker.engine(*args, timeout=600, **kwargs)
    return load_verified(archive, expected, engine, None, "receiving-account-rootless-store")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    cmds = p.add_subparsers(dest="action", required=True)
    for action in ("retain", "verify", "restore", "install"):
        sub = cmds.add_parser(action)
        sub.add_argument("archive", type=Path)
        if action != "retain":
            sub.add_argument("--expect", required=True, help="independently retained SHA-256 of the archive")
        if action == "restore":
            sub.add_argument("store", type=Path, help="new dedicated private engine directory")
    args = p.parse_args()
    try:
        if args.action == "retain":
            result = retain(args.archive)
        elif args.action == "install":
            result = install(args.archive, args.expect)
        elif args.action == "restore":
            result = restore(args.archive, args.expect, args.store)
        else:
            result = validate(args.archive, *lock())
            require(result["archiveSha256"] == args.expect, "OCI archive differs from trusted transport digest")
    except (OSError, ValueError, TypeError, KeyError, tarfile.TarError, EOFError,
            worker.Blocked, subprocess.SubprocessError) as exc:
        p.exit(1, f"Worker image recovery stopped: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
