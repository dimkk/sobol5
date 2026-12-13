#!/usr/bin/env python3
"""Prepare and verify the exact Linux source candidate, without starting any services."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

PACKAGE = Path(__file__).resolve().parents[1]
LOCK = PACKAGE / "candidate.lock.json"


class CandidateError(Exception):
    pass


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(path, *args, index=None, extra_env=None):
    env = {**os.environ, **(extra_env or {})}
    if index:
        env["GIT_INDEX_FILE"] = str(index)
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


def workspace_tree(package, source, revision="HEAD"):
    path = source["workspacePath"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", path) or source["patches"]:
        raise CandidateError("Expected one unpatched product workspace at repository root")
    root = Path(git(package, "rev-parse", "--show-toplevel"))
    tree = git(root, "rev-parse", "--verify", f"{revision}:{path}")
    if git(root, "cat-file", "-t", tree) != "tree":
        raise CandidateError("Expected a tracked product directory")
    return root, tree


def pin_workspace(lock_path):
    """Pin staged source bytes so code and its release lock can be committed together."""
    lock = json.loads(lock_path.read_bytes())
    source = lock["sources"]["t3"]
    root_index_tree = git(lock_path.parent, "write-tree")
    root, tree = workspace_tree(lock_path.parent, source, root_index_tree)
    # The receipt observer and the CLI must refer to the same managed tool
    # implementation. Check the staged source, even with other unstaged edits.
    native = lock["sources"].get("opencode", {}).get("productProfile")
    if native:
        selection = git(root, "cat-file", "blob", f"{tree}:apps/server/src/sobol/nativeModelSelection.ts")
        pins = re.findall(r'^export const openCodeProductTree = "([0-9a-f]{40})";$', selection, re.M)
        if pins != [native["patchedTree"]]:
            raise CandidateError("Native command evidence refers to another OpenCode product tree")
    dep = source["dependencyLock"]
    raw = subprocess.check_output(["git", "-C", root, "cat-file", "blob", f"{tree}:{dep['path']}"])
    source["patchedTree"] = tree
    dep["sha256"] = hashlib.sha256(raw).hexdigest()
    lock_path.write_text(json.dumps(lock, indent=2) + "\n")
    return {"workspacePath": source["workspacePath"], "tree": tree, "dependencyLockSha256": dep["sha256"]}


def prepare_workspace(path, package, source):
    root, tree = workspace_tree(package, source)
    if tree != source["patchedTree"]:
        raise CandidateError("Committed product tree differs from candidate lock")
    # Fetch only the canonical subtree. The standalone checkout has the layout
    # expected by the native build, without depending on the producer's object store.
    git(path, "fetch", "--quiet", "--no-tags", str(root), tree)
    snapshot = git(path, "-c", "user.name=Sobol", "-c", "user.email=source@localhost",
                   "commit-tree", tree, "-m", f"Build workspace {tree}",
                   extra_env={"GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
                              "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"})
    git(path, "checkout", "--quiet", "--detach", snapshot)


def verify_source(path, package, source, *, built=False):
    if path.is_symlink() or not (path / ".git").is_dir():
        raise CandidateError(f"{path.name}: expected isolated checkout")
    if "workspacePath" in source:
        _, expected = workspace_tree(package, source)
        if git(path, "rev-parse", "HEAD^{tree}") != expected:
            raise CandidateError(f"{path.name}: workspace checkout differs")
    else:
        if git(path, "rev-parse", "HEAD") != source["commit"]:
            raise CandidateError(f"{path.name}: upstream commit has changed")
        with tempfile.TemporaryDirectory() as scratch:
            index = Path(scratch) / "index"
            git(path, "read-tree", source["commit"], index=index)
            for patch in checked_patches(package, source):
                git(path, "apply", "--cached", "--whitespace=nowarn", str(patch), index=index)
            expected = git(path, "write-tree", index=index)
    if expected != source.get("patchedTree", expected) or git(path, "write-tree") != expected:
        raise CandidateError(f"{path.name}: patched source tree differs")
    dep = source["dependencyLock"]
    if digest(path / dep["path"]) != dep["sha256"]:
        raise CandidateError(f"{path.name}: dependency lock mismatch")
    git(path, "update-index", "--really-refresh", "--")
    git(path, "diff-files", "--quiet", "--")
    options = ["--exclude-standard"] if built else []
    if git(path, "ls-files", "--others", *options):
        raise CandidateError(f"{path.name}: extra files in checkout")
    return {"commit": source["commit"], "patchedTree": expected, "dependencyLockSha256": dep["sha256"]}


def inspect(directory, lock_path):
    lock = json.loads(lock_path.read_bytes())
    result = {"schema": 1, "scope": "source-only", "candidateLockSha256": digest(lock_path), "sources": {}}
    for name, source in lock["sources"].items():
        result["sources"][name] = verify_source(directory / name, lock_path.parent, source)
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
                path = candidate / name
                path.mkdir()
                git(path, "init", "--quiet")
                if "workspacePath" in source:
                    prepare_workspace(path, lock.parent, source)
                    continue
                patches = checked_patches(lock.parent, source)
                location = source["url"] if mirrors is None else str((mirrors / name).resolve(strict=True))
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
    parser.add_argument("action", choices=["prepare", "verify", "pin-workspace"])
    parser.add_argument("directory", type=Path, nargs="?", help="isolated source directory on Linux")
    parser.add_argument("--mirrors", type=Path, help="offline Git repositories for external dependencies")
    args = parser.parse_args()
    if args.action == "pin-workspace":
        if args.directory or args.mirrors:
            parser.error("pin-workspace reads the local Git index")
    elif args.directory is None or args.directory.resolve().is_relative_to(PACKAGE.parents[1]):
        parser.error("Choose a directory outside the Sobol repository")
    if args.action == "verify" and args.mirrors:
        parser.error("verify always runs offline")
    try:
        if args.action == "pin-workspace":
            result = pin_workspace(LOCK)
        elif args.action == "prepare":
            result = prepare(args.directory, LOCK, args.mirrors)
        else:
            result = verify(args.directory, LOCK)
    except (CandidateError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Candidate rejected: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
