#!/usr/bin/env python3
"""Prepare and verify the exact Linux source candidate, without starting any services."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

PACKAGE = Path(__file__).resolve().parents[1]
LOCK = PACKAGE / "candidate.lock.json"


class CandidateError(Exception):
    pass


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(path, *args, index=None):
    env = {**os.environ, "GIT_INDEX_FILE": str(index)} if index else os.environ
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false",
         "-C", str(path), *args], check=True, stdout=subprocess.PIPE, text=True, env=env
    ).stdout.strip()


def checked_patches(package, source):
    patches = []
    for entry in source["patches"]:
        patch = (package / entry["path"]).resolve(strict=True)
        if not patch.is_relative_to((package / "patches").resolve()) or digest(patch) != entry["sha256"]:
            raise CandidateError(f"Patch path or digest mismatch: {entry['path']}")
        patches.append(patch)
    return patches


def inspect(directory, lock_path):
    lock = json.loads(lock_path.read_bytes())
    result = {"schema": 1, "scope": "source-only", "candidateLockSha256": digest(lock_path), "sources": {}}
    for name, source in lock["sources"].items():
        path = directory / name
        if path.is_symlink() or not (path / ".git").is_dir():
            raise CandidateError(f"{name}: expected isolated checkout")
        if git(path, "rev-parse", "HEAD") != source["commit"]:
            raise CandidateError(f"{name}: upstream commit has changed")
        dep = source["dependencyLock"]
        if digest(path / dep["path"]) != dep["sha256"]:
            raise CandidateError(f"{name}: dependency lock mismatch")
        # Reconstruct the expected index from immutable inputs, independently of the receipt.
        with tempfile.TemporaryDirectory() as scratch:
            index = Path(scratch) / "index"
            git(path, "read-tree", source["commit"], index=index)
            for patch in checked_patches(lock_path.parent, source):
                git(path, "apply", "--cached", "--whitespace=nowarn", str(patch), index=index)
            expected = git(path, "write-tree", index=index)
        if git(path, "write-tree") != expected:
            raise CandidateError(f"{name}: patched source tree differs")
        git(path, "update-index", "--really-refresh", "--")
        git(path, "diff-files", "--quiet", "--")
        if git(path, "ls-files", "--others"):
            raise CandidateError(f"{name}: extra files in source-only checkout")
        result["sources"][name] = {"commit": source["commit"], "patchedTree": expected,
                                   "dependencyLockSha256": dep["sha256"]}
    return result


def verify(directory, lock):
    if directory.is_symlink() or not directory.is_dir():
        raise CandidateError("Expected an isolated candidate directory")
    actual = inspect(directory, lock)
    if actual != json.loads((directory / "source-receipt.json").read_bytes()):
        raise CandidateError("Source receipt differs from verified inputs")
    return actual


def prepare(destination, lock, mirrors=None):
    destination = destination.absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with (destination.parent / f".{destination.name}.prepare.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if os.path.lexists(destination):
            return verify(destination, lock)
        with tempfile.TemporaryDirectory(prefix=".sobol-stage-", dir=destination.parent) as staging:
            candidate = Path(staging) / "candidate"
            candidate.mkdir()
            for name, source in json.loads(lock.read_bytes())["sources"].items():
                patches = checked_patches(lock.parent, source)
                location = source["url"] if mirrors is None else str((mirrors / name).resolve(strict=True))
                path = candidate / name
                path.mkdir()
                git(path, "init", "--quiet")
                git(path, "fetch", "--quiet", "--no-tags", "--depth=1", location, source["commit"])
                git(path, "checkout", "--quiet", "--detach", source["commit"])
                for patch in patches:
                    git(path, "apply", "--index", "--whitespace=nowarn", str(patch))
            result = inspect(candidate, lock)
            (candidate / "source-receipt.json").write_text(json.dumps(result, indent=2) + "\n")
            candidate.rename(destination)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "verify"])
    parser.add_argument("directory", type=Path, help="new isolated source directory on Linux")
    parser.add_argument("--mirrors", type=Path, help="offline Git repositories named t3 and opencode")
    args = parser.parse_args()
    if args.directory.resolve().is_relative_to(PACKAGE.parents[1]):
        parser.error("Choose a directory outside the Sobol repository")
    if args.action == "verify" and args.mirrors:
        parser.error("verify always runs offline")
    try:
        result = (prepare(args.directory, LOCK, args.mirrors) if args.action == "prepare"
                  else verify(args.directory, LOCK))
    except (CandidateError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Candidate rejected: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
