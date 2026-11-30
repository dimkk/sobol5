#!/usr/bin/env python3
"""Pin private evidence in Git and plan inert E1 imports for a native T3 branch."""
import argparse
import json
import os
import re
import stat
from pathlib import Path
import subprocess

from stage_inventory import CODEC, HEX, canonical, ident, private_dir, require, sha, stage, unique_fields


def git(repository, *args, data=None, check=True):
    env = {"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "",
           "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "--git-dir", str(repository), *args],
                          input=data, capture_output=True, env=env, check=check)


def checked_blob(path, expected):
    require(stat.S_ISREG(path.lstat().st_mode), "non-regular staging entry")
    data = path.read_bytes()
    require(sha(data) == expected, "staging object digest mismatch")
    return data


def prepare(store, step_key, view):
    require(HEX.fullmatch(step_key), "invalid rehearsal step")
    private_dir(store)
    step_path = store / "steps" / step_key
    require(not step_path.is_symlink(), "symbolic step")
    receipt = json.loads(step_path.read_bytes(), object_pairs_hook=unique_fields)
    require(isinstance(receipt["rawReport"], str) and HEX.fullmatch(receipt["rawReport"]), "invalid source digest")
    require(receipt["step"] == step_key and receipt["codec"] == CODEC, "invalid staging receipt")
    raw = checked_blob(store / "objects" / receipt["rawReport"], receipt["rawReport"])
    # Reconstruct from raw observation. This catches a rewritten step or removed version.
    require(stage(raw, store, receipt["dataset"], receipt["operation"]) == receipt, "step reconstruction mismatch")
    revision = view["at"]
    require(type(revision) is int and revision >= 0, "invalid native branch revision")
    branch = view["branch"]
    require(isinstance(branch, str) and branch.startswith("e1-"), "expected an isolated e1- rehearsal branch")
    require(not view["paused"], "native rehearsal branch is paused")
    before = {e["key"]: e for e in view["entities"]}
    require(len(before) == len(view["entities"]), "duplicate target entity")
    repository = store / "evidence.git"
    private_dir(repository)
    # git init is idempotent. This repo is created under the private stage.
    git(repository, "init", "--quiet", "--bare", "--template=")
    def object_id(data):
        return git(repository, "hash-object", "-w", "--stdin", data=data).stdout.decode().strip()

    groups = {}
    entries = [(receipt["rawReport"], object_id(raw))]
    for version in receipt["versions"]:
        blob = checked_blob(store / "objects" / version, version)
        oid = object_id(blob)
        entries.append((version, oid))
        row = json.loads(blob)
        groups.setdefault(row["entity"], []).append((row["kind"], oid))

    tree_input = b"".join(f"100644 blob {oid}\t{key}\n".encode() for key, oid in sorted(set(entries)))
    tree = git(repository, "mktree", data=tree_input).stdout.decode().strip()
    ref = "refs/sobol/e1/" + step_key
    result = git(repository, "update-ref", ref, tree, "0" * len(tree), check=False)
    if result.returncode:
        require(git(repository, "show-ref", "--verify", "--hash", ref).stdout.decode().strip() == tree,
                "private evidence reference conflict")

    commands = []
    seen = set()
    for origin, versions in sorted(groups.items()):
        key = "e1." + origin[:37]
        require(key not in seen, "native key collision")
        seen.add(key)
        text = "E1 inventory observation " + origin
        old = before.get(key)
        refs = set(oid for _, oid in versions)
        quarantined = any(kind == "quarantine" for kind, _ in versions)
        if old:
            require(old["kind"] == "knowledge" and old["text"] == text
                    and old["parent"] is None and not old["links"] and "model" not in old
                    and old["state"] in {"legacy-observed", "legacy-quarantined"}
                    and all(r["kind"] == "legacy-version" for r in old["refs"]),
                    "target identity or disposition conflicts with E1 observation")
            # Preserve all previous version evidence and unresolved classifications.
            # Synthetic facts cannot clear a native decision or grant authority.
            refs.update(r["oid"] for r in old["refs"])
            quarantined = quarantined or old["state"] == "legacy-quarantined"
            for oid in refs:
                require(re.fullmatch("(?:[0-9a-f]{40}|[0-9a-f]{64})", oid), "unpinned source evidence")
                require(git(repository, "cat-file", "-t", oid).stdout.strip() == b"blob",
                        "prior source evidence is missing")
        state = "legacy-quarantined" if quarantined else "legacy-observed"
        desired = [{"kind": "legacy-version", "oid": oid} for oid in sorted(refs)]
        if old and old["state"] == state and old["refs"] == desired:
            continue
        entity = {"key": key, "kind": "knowledge", "parent": None, "links": [],
                  "text": text, "refs": desired, "state": state}
        expected = revision + len(commands)
        request = ident("sobol.e1.native-put/v1", branch, expected, entity)
        commands.append({"op": "put", "branch": branch, "expected": expected, "request": request, "entity": entity})
    return {"schema": "sobol.e1.native-import-plan/v1", "sourceStep": step_key, "branch": branch,
            "fromRevision": revision, "evidenceTree": tree, "commands": commands}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("store", type=Path)
    p.add_argument("step")
    p.add_argument("native_view", type=Path)
    args = p.parse_args()
    try:
        result = prepare(args.store, args.step, json.loads(args.native_view.read_bytes(), object_pairs_hook=unique_fields))
    except (OSError, KeyError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        p.exit(1, f"Native import planning stopped: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
