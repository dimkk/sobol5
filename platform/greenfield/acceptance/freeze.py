"""Seal a closed tree into a single content-addressed candidate (Python 3.9+)."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


MAX_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 2048
MAX_DEPTH = 32
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def metadata(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_ctime_ns, st.st_mtime_ns)


def collect(root):
    entries = {}
    total = 0

    def walk(fd, parent, depth):
        nonlocal total
        if depth > MAX_DEPTH:
            raise ValueError("snapshot depth limit")
        before = metadata(os.fstat(fd))
        with os.scandir(fd) as children:
            for child in children:
                name = child.name
                name.encode("utf-8")
                path = f"{parent}/{name}" if parent else name
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if path == ".git" and (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                    continue   # only top-level Git administrative metadata
                if len(entries) >= MAX_ENTRIES:
                    raise ValueError("snapshot entry limit")
                if stat.S_ISDIR(st.st_mode):
                    sub = os.open(name, DIR, dir_fd=fd)
                    try:
                        if metadata(os.fstat(sub)) != metadata(st):
                            raise ValueError("directory changed during capture")
                        entries[path] = {"type": "directory"}
                        walk(sub, path, depth + 1)
                    finally:
                        os.close(sub)
                elif stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                    if st.st_size > MAX_BYTES - total:
                        raise ValueError("snapshot size limit")
                    with os.fdopen(os.open(name, READ, dir_fd=fd), "rb") as source:
                        if metadata(os.fstat(source.fileno())) != metadata(st):
                            raise ValueError("file replaced during capture")
                        data = source.read(st.st_size + 1)
                        if len(data) != st.st_size or metadata(os.fstat(source.fileno())) != metadata(st):
                            raise ValueError("file changed during capture")
                    total += len(data)
                    entries[path] = {"type": "file", "executable": bool(st.st_mode & 0o111),
                                     "base64": base64.b64encode(data).decode("ascii")}
                else:
                    raise ValueError(f"snapshot refuses link or special file: {path!r}")
        if metadata(os.fstat(fd)) != before:
            raise ValueError("directory changed during capture")

    fd = os.open(root, DIR)
    try:
        walk(fd, "", 0)
    finally:
        os.close(fd)
    return entries


def publish_once(target, data):
    target = Path(target)
    store = target.parent
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=store, prefix=".staging-") as temp:
        temp.write(data)
        temp.flush()
        os.fchmod(temp.fileno(), 0o444)
        os.fsync(temp.fileno())
        try:
            os.link(temp.name, target)
        except FileExistsError:
            try:
                with os.fdopen(os.open(target, READ), "rb") as existing:
                    if not stat.S_ISREG(os.fstat(existing.fileno()).st_mode) or existing.read(len(data) + 1) != data:
                        raise ValueError("destination already contains different bytes")
            except OSError as exc:
                raise ValueError("cannot verify existing receipt") from exc
        fd = os.open(store, DIR)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def publish(store, data):
    digest = sha(data)
    publish_once(Path(store) / f"{digest}.json", data)
    return digest


def freeze_closed(root, store):
    root = Path(root)
    if Path(store).resolve().is_relative_to(root.resolve()):
        raise ValueError("artifact store must be outside producer tree")
    entries = collect(root)
    if collect(root) != entries:
        raise ValueError("workspace changed between capture passes")
    return publish(store, canonical({"format": "sobol.snapshot.v1", "entries": entries}))


def freeze_worker(ref, order, generation, store):
    # Called by T3 only after closing this generation for new admissions.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker"))
    import worker

    worker.local_rootless()
    info = worker.checked_container(ref, order, generation)
    if info["State"]["Running"]:
        worker.engine("stop", "--time", "3", ref)
    name, labels = worker.binding(order, generation)
    vol = worker.inspect("volume", name + "-work")
    worker.validate_volume(vol, name + "-work", labels)
    mount = vol["Mountpoint"]
    def stopped():
        s = worker.checked_container(ref, order, generation)["State"]
        if s["Running"] or worker.engine("ps", "--filter", "volume=" + name + "-work",
                                        "--format", "{{.ID}}").stdout.strip():
            raise ValueError("workspace still has an active writer")
        return s["StartedAt"], s["FinishedAt"]
    fence = stopped()
    # Read the subordinate-owned files as root in Podman's *rootless* user
    # namespace. Staged bytes stay private until we confirm the same stop.
    with tempfile.TemporaryDirectory() as staging:
        cmd = [sys.executable, "-I", str(Path(__file__).resolve()),
               "closed-directory", mount, staging]
        digest = worker.engine("unshare", *cmd).stdout.strip()
        if stopped() != fence:
            raise ValueError("worker restarted during freeze")
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("invalid staging digest")
        data = (Path(staging) / f"{digest}.json").read_bytes()
        if sha(data) != digest:
            raise ValueError("damaged staged snapshot")
        return publish(store, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    directory = sub.add_parser("closed-directory", help="offline fixture or independently fenced tree")
    directory.add_argument("source")
    directory.add_argument("store")
    bound = sub.add_parser("bound-worker", help="stop and freeze a fenced A1 worker")
    for arg in ("worker", "order", "generation", "store"):
        bound.add_argument(arg)
    args = parser.parse_args()
    if args.mode == "bound-worker":
        print(freeze_worker(args.worker, args.order, args.generation, args.store))
    else:
        print(freeze_closed(args.source, args.store))


if __name__ == "__main__":
    main()
