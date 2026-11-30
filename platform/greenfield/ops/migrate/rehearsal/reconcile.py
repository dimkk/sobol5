"""Read-only verifier for the single-bare-repository synthetic migration profile."""
import contextlib
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import subprocess


def representation(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(repo, *args, data=None):
    return subprocess.check_output(["git", "--no-replace-objects", "-c", "core.hooksPath=/dev/null",
                                    "--git-dir", str(repo), *args], input=data, stderr=subprocess.PIPE,
                                   env={"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1",
                                        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"})


def references(source):
    # Independent enumerator: the importer uses the keyed discovery adapter.
    # show-ref exit 1 denotes an empty repository.
    try:
        raw = git(source, "show-ref", "--head")
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        raw = b""
    result = []
    for line in raw.splitlines():
        oid, name = line.split(b" ", 1)
        if name == b"HEAD":
            continue
        result.append((name, oid))
    return sorted(result)


def event_state(db_file, branch):
    # Read native rows without invoking the producer's reducer or transport.
    with contextlib.closing(sqlite3.connect(Path(db_file).absolute().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        marker = db.execute("SELECT base,imported FROM sobol_org_branches WHERE branch=?", (branch,)).fetchone()
        if marker != (None, None):
            raise ValueError("expected an unforked synthetic target")
        events = db.execute("""SELECT e.rev,e.kind,e.subject,e.value,v.body
             FROM sobol_org_events e LEFT JOIN sobol_org_versions v ON v.digest=e.value
             WHERE e.branch=? ORDER BY e.rev""", (branch,)).fetchall()
    entities = {}
    for expected, (rev, kind, key, digest, body) in enumerate(events, 1):
        if rev != expected or kind != "put" or not body or sha(body.encode()) != digest:
            raise ValueError("unexpected event shape or digest")
        entry = json.loads(body)
        if entry["key"] != key:
            raise ValueError("inconsistent native entity key")
        entities[key] = entry
    return events, entities


def audit(source, evidence, database, branch, dataset, key, *, locator):
    source = Path(source)
    if git(source, "rev-parse", "--is-bare-repository").strip() != b"true":
        raise ValueError("only the synthetic bare-source profile is supported")
    refs = references(source)
    issues = []
    # Only the direct-refs fixture has been qualified. A live/detached HEAD
    # or a non-blob graph needs its own full closure adapter.
    try:
        git(source, "rev-parse", "--verify", "HEAD")
    except subprocess.CalledProcessError:
        pass
    else:
        issues.append("unqualified_head")
    reachable = {line.split(b" ", 1)[0].decode() for line in
                 git(evidence, "rev-list", "--objects", "--all").splitlines()}
    def token(tag, data):
        return hmac.digest(key, tag + b"\0" + data, "sha256").hex()
    def canonical_id(*parts):
        return sha(representation(parts))
    repo_id = token(b"repository", locator)
    repo_entity = canonical_id("sobol.e1.source-repository/v1", dataset, repo_id)
    events, current = event_state(database, branch)
    for event in events:
        if any(pin["oid"] not in reachable for pin in json.loads(event[4])["refs"]):
            issues.append("unretained_target_evidence")
    observations = {}
    preserved = {}
    # This profile starts with a clean rehearsal branch and permits only inert
    # source observations and archive artifacts. Any other target object blocks it.
    for entity in current.values():
        if entity["parent"] is not None or entity["links"] or "model" in entity or not entity["refs"]:
            issues.append("unexpected_target_authority_or_relationship")
            continue
        if entity["kind"] == "knowledge" and entity["state"] == "legacy-observed":
            for pin in entity["refs"]:
                if pin["kind"] != "legacy-version":
                    issues.append("unknown_metadata_reference")
                    continue
                row = json.loads(git(evidence, "cat-file", "blob", pin["oid"]))
                if row.get("codec") != "sobol.e1.git-ref-observation/v1" or entity["text"] != "E1 inventory observation " + row["entity"] or entity["key"] != "e1." + row["entity"][:37]:
                    issues.append("source_identity_disagrees")
                elif row["kind"] == "repository" and row["sourceRepository"] == repo_id and row["entity"] == repo_entity:
                    observations.setdefault(repo_entity, set()).add("repository")
                elif row["kind"] == "ref" and row["repositoryEntity"] == repo_entity and row["entity"] == canonical_id("sobol.e1.source-ref/v1", dataset, repo_id, row["sourceRef"]):
                    observations.setdefault(row["entity"], set()).add(row["sourceObject"])
                else:
                    issues.append("unrecognized_metadata")
        elif entity["kind"] == "artifact" and entity["state"] in {"legacy-preserved", "legacy-quarantined"}:
            if len(entity["refs"]) != 1 or entity["refs"][0]["kind"] != "source-blob":
                issues.append("invalid_raw_evidence")
                continue
            preserved[entity["key"]] = (entity["state"], git(evidence, "cat-file", "blob", entity["refs"][0]["oid"]))
        else:
            issues.append("unrecognized_target_entity")
    if "repository" not in observations.get(repo_entity, set()):
        issues.append("missing_repository")
    expected_artifacts, expected_observations = set(), {repo_entity}
    for name, oid in refs:
        ref_id = token(b"ref", locator + b"\0" + name)
        origin = canonical_id("sobol.e1.source-ref/v1", dataset, repo_id, ref_id)
        expected_observations.add(origin)
        if token(b"object", oid) not in observations.get(origin, set()):
            issues.append("missing_ref_revision")
        # Complete byte coverage for direct blob refs only. Unknown contours
        # must never be silently counted as imported material.
        if git(source, "cat-file", "-t", oid).strip() != b"blob":
            issues.append("unsupported_source_object_graph")
            continue
        slot = "raw." + origin[:36]
        expected_artifacts.add(slot)
        classified = name.startswith(b"refs/sobol/fixture/")
        status = "legacy-preserved" if classified else "legacy-quarantined"
        if preserved.get(slot) != (status, git(source, "cat-file", "blob", oid)):
            issues.append("raw_bytes_or_disposition_disagree")
        if not classified:
            issues.append("preserved_unknown_ref")
    if set(preserved) != expected_artifacts or set(observations) != expected_observations:
        issues.append("source_target_membership_disagrees")
    # Entire physical scope is explicitly synthetic, with blocked unknown kinds.
    return {"schema": "sobol.e2.single-bare-evidence/v1",
            "scope": "synthetic/direct-blob-refs/isolated-t3",
            "source": sha(representation([(n.hex(), oid.decode()) for n, oid in refs])),
            "target": sha(representation([(r[0], r[1], r[2], r[3]) for r in events])),
            "sourceRefs": len(refs), "retainedRawBlobs": len(preserved), "nativeEntities": len(current),
            "issues": sorted(set(issues)), "verdict": "blocked" if issues else "pass"}
