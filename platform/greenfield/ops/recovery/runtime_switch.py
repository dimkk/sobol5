#!/usr/bin/env python3
"""Select an offline engineering generation while retaining one persistent service home."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import uuid

sys.dont_write_bytecode = True

from recovery import canonical, flush, publish, require
from runtime_generation import check
from runtime_health import serve


PROFILE = b"sobol.offline-engineering-install/v1\n"
EPOCH = re.compile(r"epochs/([1-9][0-9]*)-([a-f0-9]{64})")


def init(root):
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=".new-install-") as tmp:
        staged = Path(tmp) / "installation"
        staged.mkdir(mode=0o700)
        (staged / "epochs").mkdir(mode=0o700)
        marker = staged / "profile"
        marker.write_bytes(PROFILE)
        marker.chmod(0o400)
        identifier(staged, create=True)
        for entry in (marker, staged / "epochs", staged):
            flush(entry)
        publish(staged, root)
    with fence(root):
        return status(root)


@contextlib.contextmanager
def fence(root, *, exclusive=True):
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        require(info.st_uid == os.getuid() and info.st_mode & 0o077 == 0,
                "installation must be a private owned directory")
        if exclusive:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        require(not (root / "profile").is_symlink() and (root / "profile").read_bytes() == PROFILE and
                not (root / "epochs").is_symlink() and (root / "epochs").is_dir(), "unknown engineering installation")
        yield fd
    finally:
        os.close(fd)


def identifier(root, *, create=False):
    """Create a durable identity only during initialization or explicit legacy enrollment."""
    marker = root / "installation-id"
    if create and not marker.exists():
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            staged = Path(tmp) / "new-id"
            staged.write_text(str(uuid.uuid4()) + "\n", encoding="ascii")
            staged.chmod(0o400)
            flush(staged)
            publish(staged, marker)
            flush(root)
    require(not marker.is_symlink() and marker.is_file(), "engineering installation has no durable identity")
    identity = marker.read_text(encoding="ascii").strip()
    require(str(uuid.UUID(identity)) == identity, "invalid engineering installation identity")
    return identity


def status(root):
    pointer = root / "current"
    if not pointer.is_symlink():
        require(not pointer.exists(), "unexpected installation pointer")
        return {"epoch": 0, "anchor": None}
    return read_epoch(root, os.readlink(pointer))


def read_epoch(root, path):
    match = EPOCH.fullmatch(path)
    require(bool(match), "unexpected installation epoch")
    slot = root / path
    require(not slot.is_symlink() and slot.is_dir(), "invalid generation slot")
    record = json.loads((slot / "transition.json").read_bytes())
    require((record["epoch"], record["anchor"]) == (int(match[1]), match[2]) and
            os.readlink(slot / "generation") == record["generation"], "generation slot differs from its record")
    return record


def verified(root, generation, anchor):
    require(not generation.is_symlink(), "choose the actual retained generation")
    generation = generation.resolve(strict=True)
    require(not generation.is_relative_to(root.resolve()) and not root.resolve().is_relative_to(generation),
            "keep generations and the installation in separate directories")
    checked = check(generation, anchor)
    sources = json.loads((generation / "components/evidence/source-receipt.json").read_bytes())["sources"]
    # Native state in both programs is read by the exact qualified T3 and OpenCode trees.
    compatibility = {name: sources[name]["patchedTree"] for name in ("t3", "opencode")}
    version = checked["node"]
    compatibility["node"] = "26.13.0/26.13.1" if version in ("v26.13.0","v26.13.1") else version
    return str(generation), compatibility


def select(root, generation, anchor, expected, fault=None):
    with fence(root):
        return select_locked(root, generation, anchor, expected, fault=fault)


def select_locked(root, generation, anchor, expected, *, evidence=None, fault=None):
    """Publish one transition. The caller owns the exclusive installation fence."""
    require(type(expected) is int and expected >= 0, "invalid expected epoch")
    current = status(root)
    path, compatibility = verified(root, generation, anchor)
    next_state = {"epoch": expected + 1, "anchor": anchor, "generation": path, "compatibility": compatibility}
    if evidence is not None:
        next_state["routineSelection"] = evidence
    if next_state == current or (evidence is None and all(current.get(k) == v for k, v in next_state.items())):
        return current
    require(current["epoch"] == expected, "stale installation epoch")
    if expected:
        require(current["compatibility"] == compatibility,
                "native state compatibility unqualified for this generation")
    return publish_selection(root, next_state, fault)


def publish_selection(root, next_state, fault=None):
    """Atomically publish a prepared selection while holding the installation fence."""
    expected, anchor, path = next_state["epoch"]-1, next_state["anchor"], next_state["generation"]
    slot_name = f"epochs/{expected + 1}-{anchor}"
    slot = root / slot_name
    with tempfile.TemporaryDirectory(dir=root, prefix=".switching-") as tmp:
        staging = Path(tmp)
        ready = staging / "slot"
        ready.mkdir(mode=0o700)
        (ready / "transition.json").write_bytes(canonical(next_state))
        (ready / "generation").symlink_to(path, target_is_directory=True)
        flush(ready / "transition.json")
        flush(ready)
        publish(ready, slot)
        require(not slot.is_symlink() and (slot / "transition.json").read_bytes() == canonical(next_state) and
                os.readlink(slot / "generation") == path, "conflicting prepared generation slot")
        if fault:
            fault("before_switch")
        pointer = staging / "new-current"
        pointer.symlink_to(slot_name)
        os.replace(pointer, root / "current")
        flush(root)
        if fault:
            fault("after_switch")
    return next_state


def start(root, expected, anchor, port, bootstrap_fd=None):
    with fence(root) as fd:
        selected = status(root)
        require((selected["epoch"], selected["anchor"]) == (expected, anchor) and expected > 0,
                "service start fenced")
        path, compatibility = verified(root, Path(selected["generation"]), anchor)
        require(compatibility == selected["compatibility"], "installed compatibility changed")
        # Linux flock follows the file description across exec. Shutdown releases
        # it. Selection and another foreground service both fail while T3 is live.
        os.set_inheritable(fd, True)
        serve(Path(path), root / "state", port, root / "current/generation/bin/opencode", bootstrap_fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("init", "identity", "status", "select", "serve"):
        cmd = sub.add_parser(name)
        cmd.add_argument("installation", type=Path)
        if name in ("select", "serve"):
            cmd.add_argument("--epoch", type=int, required=True)
            cmd.add_argument("--expect", required=True)
        if name == "select":
            cmd.add_argument("generation", type=Path)
        if name == "serve":
            cmd.add_argument("--port", type=int, default=3773)
            cmd.add_argument("--bootstrap-fd", type=int)
    args = parser.parse_args()
    root = args.installation.absolute()
    try:
        if args.action == "init":
            result = init(root)
        elif args.action == "identity":
            with fence(root):
                result = {"id":identifier(root, create=True), "path":str(root.resolve()), **status(root)}
        elif args.action == "status":
            with fence(root, exclusive=False):
                result = status(root)
        elif args.action == "select":
            result = select(root, args.generation, args.expect, args.epoch)
        else:
            start(root, args.epoch, args.expect, args.port, args.bootstrap_fd)
            return
        print(json.dumps(result, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
        parser.exit(1, f"Engineering installation stopped: {exc}\n")


if __name__ == "__main__":
    main()

