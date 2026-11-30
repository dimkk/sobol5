#!/usr/bin/env python3
"""Trusted stdlib bootstrap verifier for an offline Sobol generation's operator programs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat


def verify(root, anchor):
    if root.is_symlink() or not root.is_dir() or (root / "tools").is_symlink():
        raise ValueError("invalid toolkit directory")
    def read(path):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 65 << 20:
            raise ValueError("unexpected toolkit file")
        return path.read_bytes()
    raw = read(root / "runtime.json")
    if hashlib.sha256(raw).hexdigest() != anchor:
        raise ValueError("untrusted runtime manifest")
    manifest = json.loads(raw)
    exact = {"runtime_generation.py", "runtime_health.py", "component_stage.py", "recovery.py"}
    contents = {p.name for p in (root / "tools").iterdir()}
    extended = exact | {"runtime_switch.py", "runtime_upgrade_drill.py"}
    inference = extended | {"native_inference.py"}
    portable = inference | {"portable.py"}
    if contents not in (exact, extended, inference, portable):
        raise ValueError("unexpected operator toolkit contents")
    files = manifest["closure"]["files"]
    declared = {path[len("tools/"):] for path in files if path.startswith("tools/")}
    if declared != contents:
        raise ValueError("operator toolkit differs from the pinned inventory")
    for name in sorted(contents):
        data = read(root / "tools" / name)
        if hashlib.sha256(data).hexdigest() != files["tools/" + name][0]:
            raise ValueError("operator toolkit digest mismatch")

    worker = root / "worker"
    declared_worker = {path.removeprefix("worker/") for path in files if path.startswith("worker/")}
    if declared_worker or worker.exists() or worker.is_symlink():
        expected = {"worker.py", "image.lock.json", "worker_capture.py"}
        if (worker.is_symlink() or not worker.is_dir() or declared_worker != expected
                or {p.name for p in worker.iterdir()} != expected):
            raise ValueError("worker operators differ from the frozen generation inventory")
        for name in sorted(expected):
            if hashlib.sha256(read(worker / name)).hexdigest() != files["worker/" + name][0]:
                raise ValueError("worker operator digest mismatch")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("generation", type=Path)
    p.add_argument("--expect", required=True)
    args = p.parse_args()
    try:
        verify(args.generation, args.expect)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        p.exit(1, f"Untrusted operator tools: {exc}\n")
    print("Operator toolkit verified")
