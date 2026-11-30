#!/usr/bin/env python3
"""Stage versioned local-Git discovery facts in a private offline rehearsal."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import uuid


DISCOVERY = "sobol.e1.local-git-discovery/v1"
CODEC = "sobol.e1.git-ref-observation/v1"
HEX = re.compile(r"[0-9a-f]{64}")
MAX_REPORT = 64 << 20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ident(domain, *parts):
    return sha(canonical([domain, *parts]))


def unique_fields(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "duplicate field in discovery report")
        out[key] = value
    return out


def private_dir(path):
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_mode & 0o077 == 0,
            "staging directory must be private and owned by this user")


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def put(directory, key, data):
    target = directory / key
    with tempfile.NamedTemporaryFile(dir=directory, prefix=".stage-", delete=False) as tmp:
        name = tmp.name
        try:
            tmp.write(data)
            tmp.flush()
            os.fchmod(tmp.fileno(), 0o400)
            os.fsync(tmp.fileno())
            try:
                os.link(name, target)
            except FileExistsError:
                info = target.lstat()
                require(stat.S_ISREG(info.st_mode) and info.st_size == len(data) and target.read_bytes() == data,
                        "existing staging entry disagrees with the expected bytes")
            sync_dir(directory)
        finally:
            os.unlink(name)


def project(report, dataset):
    coverage = report.get("coverage")
    require(report.get("schema") == DISCOVERY and coverage in {"partial", "observed_within_scope"},
            "expected a supported Git discovery report")
    dispositions = set()
    if coverage == "partial":
        dispositions.add("incomplete_coverage")
    if "repositories" not in report or report.get("identity") != "keyed_source_tokens":
        dispositions.add("missing_stable_source_identity")
        return [], sorted(dispositions)
    rows = {}
    def source_id(value):
        require(isinstance(value, str) and HEX.fullmatch(value), "invalid source identity token")
        return value

    seen_repos = set()
    for repo in report["repositories"]:
        repository = source_id(repo["id"])
        require(repository not in seen_repos, "duplicate source repository")
        seen_repos.add(repository)
        if any(w.get("detached_object") or w.get("head") == "detached" for w in repo["worktrees"]):
            dispositions.add("detached_checkout_retained_in_raw_report")
        if repo["gaps"]:
            dispositions.add("repository_discovery_gaps")
        if repo.get("lfs_storage_marker") or any(w.get("index_gitlinks") or w.get("lfs_attribute_marker")
                                                for w in repo["worktrees"]):
            dispositions.add("unresolved_object_storage")
        if any(any((w.get("changes") or {}).values()) for w in repo["worktrees"]):
            dispositions.add("unmaterialized_worktree_changes")
        collisions = {source_id(key) for group in repo["name_collision_groups"] for key in group}
        refs = {}
        for ref in repo["refs"]:
            token, obj = source_id(ref["id"]), source_id(ref["object"])
            require(ref["kind"] in {"branch", "remote_tracking", "tag", "other"}, "unsupported ref category")
            refs.setdefault(token, set()).add((obj, ref["kind"]))
        repo_entity = ident("sobol.e1.source-repository/v1", dataset, repository)
        repo_version = {"codec": CODEC, "entity": repo_entity, "kind": "repository",
                        "sourceRepository": repository, "classification": "observed_metadata"}
        rows[sha(canonical(repo_version))] = repo_version
        for token, refs_found in sorted(refs.items()):
            target = ident("sobol.e1.source-ref/v1", dataset, repository, token)
            reasons = []
            if token in collisions:
                reasons.append("unicode_or_case_collision")
            if len(refs_found) > 1:
                reasons.append("divergent_worktree_views")
            dispositions.update(reasons)
            for obj, category in sorted(refs_found):
                version = {"codec": CODEC, "entity": target, "kind": "ref", "repositoryEntity": repo_entity,
                           "sourceRef": token, "sourceObject": obj, "refCategory": category}
                rows[sha(canonical(version))] = version
            # Classification depends on the whole observation. Do not make it part
            # of the source version: a second view must not rename an old revision.
            if reasons:
                event = {"codec": CODEC, "kind": "quarantine", "entity": target, "reasons": sorted(reasons),
                         "observedObjects": sorted({obj for obj, _ in refs_found})}
                rows[sha(canonical(event))] = event
    return [(key, rows[key]) for key in sorted(rows)], sorted(dispositions)


def stage(raw, store, dataset_id, operation_id):
    require(len(raw) <= MAX_REPORT, "discovery report exceeds staging limit")
    dataset, operation = str(uuid.UUID(dataset_id)), str(uuid.UUID(operation_id))
    # A fresh dataset identity is required for unrelated discovery roots that
    # reuse a token key. A new operation must keep the existing dataset identity.
    require(dataset != operation, "source namespace and operation must differ")
    try:
        report = json.loads(raw, object_pairs_hook=unique_fields)
        rows, dispositions = project(report, dataset)
        coverage = report["coverage"]
    except (ValueError, TypeError, KeyError, AttributeError):
        # Preserve unsupported bytes but issue no target mapping for an ambiguous source.
        coverage, rows, dispositions = "unknown", [], ["quarantined_invalid_source"]
    private_dir(store)
    objects, steps = store / "objects", store / "steps"
    for path in (objects, steps):
        private_dir(path)
    sync_dir(store)
    source = sha(raw)
    step = ident("sobol.e1.rehearsal-step/v1", operation, dataset, source, CODEC)
    put(objects, source, raw)
    for version, record in rows:
        put(objects, version, canonical(record))
    receipt = {"schema": "sobol.e1.staging-receipt/v1", "codec": CODEC, "step": step, "operation": operation,
               "dataset": dataset, "rawReport": source, "versions": [version for version, _ in rows],
               "entities": len({record["entity"] for _, record in rows}), "dispositions": dispositions,
               "sourceCoverage": coverage, "targetActivation": "none", "t3Writes": 0}
    put(steps, step, canonical(receipt))
    return receipt


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("store", type=Path)
    p.add_argument("--dataset", required=True, help="lineage UUID of the discovery root")
    p.add_argument("--operation", required=True, help="rehearsal operation UUID")
    args = p.parse_args()
    try:
        with args.report.open("rb") as src:
            raw = src.read(MAX_REPORT + 1)
        receipt = stage(raw, args.store, args.dataset, args.operation)
    except (OSError, TypeError, KeyError, ValueError) as exc:
        p.exit(1, f"Staging stopped: {exc}\n")
    # Identifiers, source observations and contents belong in the private store.
    print(json.dumps({key: receipt[key] for key in ("schema", "step", "entities", "sourceCoverage",
                                                     "dispositions", "targetActivation", "t3Writes")}, sort_keys=True))


if __name__ == "__main__":
    main()
