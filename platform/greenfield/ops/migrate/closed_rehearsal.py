#!/usr/bin/env python3
"""Retain and restore an explicitly declared stationary mount into a fresh private rehearsal."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import mounted_preflight as preflight
import worktree_capture as worktree
from stage_inventory import canonical, sha, unique_fields

recovery = preflight.recovery
FORMAT = "sobol.closed-rehearsal.v1"


class Hold(Exception):
    """A fixed reason code suitable for a public aggregate receipt."""


def check(condition, reason):
    if not condition:
        raise Hold(reason)


def bindings(root, raw):
    doc = json.loads(raw, object_pairs_hook=unique_fields)
    keys = {"format", "repositories", "databases", "configReferences"}
    check(isinstance(doc, dict) and set(doc) == keys and doc["format"] == "sobol.closed-rehearsal-input.v1",
          "unsupported_manifest")
    check(all(isinstance(doc[k], list) and 0 < len(doc[k]) <= 16 for k in keys - {"format"}),
          "missing_or_oversized_scope")
    paths = []
    for row in doc["repositories"]:
        check(isinstance(row, dict) and set(row) == {"path", "selectedUntracked"} and
              isinstance(row["selectedUntracked"], list) and len(row["selectedUntracked"]) <= 4096,
              "unsupported_repository_selection")
        paths.append(preflight.declared(root, row["path"]))
    databases = [preflight.declared(root, value) for value in doc["databases"]]
    configs = []
    for item in doc["configReferences"]:
        check(isinstance(item, dict) and set(item) == {"role", "path"} and item["role"] in preflight.CONFIG_ROLES,
              "unsupported_config_reference")
        configs.append(preflight.declared(root, item["path"], allow_final_symlink=True))
    sqlite_paths = [Path(str(db) + sidecar) for db in databases for sidecar in ("", "-wal", "-shm", "-journal")]
    declared = paths + configs + sqlite_paths
    for i, path in enumerate(declared):
        check(not any(path.is_relative_to(other) or other.is_relative_to(path) for other in declared[:i]),
              "overlapping_source_roles")
    return doc, paths, databases, configs


def stamp(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    return s.st_dev, s.st_ino, s.st_mode, s.st_nlink, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def boundary(root, repos, databases, configs):
    # Closed Linux filesystem profile. Directory and file inode/ctime detect
    # intermediate replace-and-revert; avoid opening config and unselected data.
    entries = 0
    evidence = hashlib.sha256()
    def visit(path, descend):
        nonlocal entries
        entries += 1
        check(entries <= 100_000, "source_metadata_bound_exceeded")
        before = stamp(path)
        evidence.update(canonical([str(path.relative_to(root)), before]))
        if descend and before and stat.S_ISDIR(before[2]):
            with os.scandir(path) as listing:
                names = []
                for child in listing:
                    names.append(child.name)
                    check(len(names) + entries <= 100_000, "source_metadata_bound_exceeded")
            for name in sorted(names):
                visit(path / name, True)
            check(stamp(path) == before, "source_changed_during_boundary")
    for path in repos:
        visit(path, True)
    for db in databases:
        for suffix in ("", "-wal", "-shm", "-journal"):
            visit(Path(str(db) + suffix), False)
    for path in configs:
        visit(path, False)
    return evidence.hexdigest()


def input_bytes(path):
    info = path.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_size <= 1 << 20, "unsafe_or_oversized_input")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        data = f.read((1 << 20) + 1)
    check(len(data) == info.st_size, "input_changed")
    return data


def rehearse(root, manifest, lock, destination, *, fault=None, limit=128 << 20):
    public = {"format": FORMAT, "productionDecision": "hold", "servicesStarted": 0,
              "productionActivated": False, "configValuesRead": False}
    try:
        root = root.resolve(strict=True)
        parent = destination.parent.resolve(strict=True)
        destination = parent / destination.name
        check(root.is_dir() and type(limit) is int and 0 < limit <= 2 << 30, "unsupported_mount_or_limit")
        check(not parent.is_relative_to(root) and not os.path.lexists(destination), "new_private_destination_required")
        manifest_stamp = stamp(manifest)
        raw = input_bytes(manifest)
        doc, repos, dbs, configs = bindings(root, raw)
        config_shapes = [stamp(p) for p in configs]
        check(all(s and stat.S_ISREG(s[2]) and s[3] == 1 for s in config_shapes),
              "unresolved_or_aliased_config_reference")
        config_ids = {s[:2] for s in config_shapes}
        check(all(stamp(p) and stamp(p)[:2] not in config_ids for p in (manifest, lock)),
              "input_overlap_with_config")
        public_lock = Path(__file__).resolve().parents[2] / "candidate.lock.json"
        lock_stamp = stamp(lock)
        lock_hash = sha(input_bytes(lock))
        check(lock_hash == sha(input_bytes(public_lock)), "unreviewed_candidate_lock")
        original_inputs = ((manifest_stamp, sha(raw)), (lock_stamp, lock_hash))
        for source in (manifest, lock):
            check(not any(source.resolve().is_relative_to(repo) for repo in repos), "input_inside_worktree")
        start = boundary(root, repos, dbs, configs)
        with tempfile.TemporaryDirectory(dir=parent, prefix=".closed-rehearsal-") as tmp:
            tmp = Path(tmp)
            result = tmp / "result"
            result.mkdir(mode=0o700)
            restored = result / "restored"
            restored.mkdir(mode=0o700)
            declared = {**doc, "format": "sobol.closed-mount-input/v1",
                        "repositories": [row["path"] for row in doc["repositories"]]}
            observed = preflight.inspect(root, declared, lock, tmp, limit)
            public["preflight"] = observed
            stats = observed["counts"]
            check(stats.get("repositories") == len(repos) and stats.get("worktrees") == len(repos) and
                  "incomplete_repository_scope" not in observed["gaps"], "incomplete_worktree_scope")
            check(stats.get("verifiedT3Backups") == len(dbs), "unqualified_database")
            check(stats.get("regularConfigReferences", 0) == len(configs), "unresolved_config_reference")
            private = {"format": FORMAT, "manifestSha256": sha(raw), "candidateLockSha256": original_inputs[1][1],
                       "sourceMetadataBoundarySha256": start,
                       "configReferences": [{**declaration, "metadataSha256": sha(canonical(stamp(path)))}
                                            for declaration, path in zip(doc["configReferences"], configs)],
                       "worktrees": [], "databases": []}
            for i, (row, path) in enumerate(zip(doc["repositories"], repos)):
                kept = worktree.capture(path, result / "worktrees", row["selectedUntracked"], limit)
                target = restored / f"worktree-{i}"
                worktree.restore(result / "worktrees", kept["snapshot"], target)
                gitstore = result / "worktrees/worktree-assets.git"
                record = json.loads(worktree.command(gitstore, "cat-file", "blob", kept["snapshot"] + ":manifest.json"))
                private["worktrees"].append({**kept, "path": row["path"], "restored": target.name,
                    "layers": {k: record[k] for k in ("head", "base", "index", "working", "selected")}})
            if fault:
                fault()
            for i, path in enumerate(dbs):
                image = tmp / f"observed-{i}.sqlite"
                preflight.snapshot_files(path, image, limit)
                wal = Path(str(image) + "-wal")
                source_bytes = {"main": recovery.digest(image), "wal": recovery.digest(wal) if wal.exists() else None}
                retained = recovery.retain(image, lock, result / "sqlite-kits")
                anchor = retained["anchor"]
                kit = result / "sqlite-kits" / anchor
                target = restored / f"database-{i}"
                recovery.restore(kit, anchor, target)
                original = recovery.kit_record(kit, anchor)
                image_digest = recovery.digest(target / "statev2.sqlite")
                check(image_digest == original["files"]["statev2.sqlite"], "restored_database_mismatch")
                private["databases"].append({"path": doc["databases"][i], "restored": target.name,
                                             "anchor": anchor, "observedSourceSha256": source_bytes,
                                             "restoredImageSha256": image_digest})
            check(tuple((stamp(p), sha(input_bytes(p))) for p in (manifest, lock)) == original_inputs,
                  "input_changed")
            check(boundary(root, repos, dbs, configs) == start, "source_changed_during_rehearsal")
            public.update(scopedVerdict="pass", restoredWorktrees=len(repos), restoredQuarantinedDatabases=len(dbs),
                          selectedUntracked=sum(x["selectedUntracked"] for x in private["worktrees"]),
                          excludedUntracked=sum(x["excludedUntracked"] for x in private["worktrees"]))
            for name, data in (("private-receipt.json", private), ("aggregate.json", public)):
                file = result / name
                file.write_bytes(canonical(data))
                file.chmod(0o600)
                recovery.flush(file)
            recovery.flush(result)
            recovery.publish(result, destination)
            check(not result.exists(), "destination_already_exists")
        return public
    except Hold as exc:
        reason = str(exc)
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error, RecursionError, TimeoutError,
            preflight.discover_git.Gap, subprocess.SubprocessError):
        reason = "source_or_profile_not_qualified"
    return {"format": FORMAT, "scopedVerdict": "hold", "productionDecision": "hold", "reason": reason,
            "servicesStarted": 0, "productionActivated": False, "configValuesRead": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("mount", "manifest", "candidate_lock", "new_private_destination"):
        parser.add_argument(field, type=Path)
    parser.add_argument("--max-bytes-per-source", type=int, default=128 << 20)
    args = parser.parse_args()
    receipt = rehearse(args.mount, args.manifest, args.candidate_lock, args.new_private_destination,
                       limit=args.max_bytes_per_source)
    print(json.dumps(receipt, sort_keys=True))
    raise SystemExit(0 if receipt["scopedVerdict"] == "pass" else 2)
