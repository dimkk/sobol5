#!/usr/bin/env python3
"""Inspect an explicit closed installation mount. Emit aggregate coverage and holds."""
import argparse
from collections import Counter
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile

sys.dont_write_bytecode = True
import discover_git
from stage_inventory import unique_fields, require
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"recovery"))
import recovery


CONFIG_ROLES = {"t3-settings","opencode-config","provider-credential-reference","worker-profile","other"}
FINISHED = {"effect":{"settled","cancelled","historical"},"lease":{"ungranted"},
            "authority":{"ungranted"},"budget":{"unfunded"}}


def declared(root, value, *, allow_final_symlink=False):
    require(isinstance(value,str) and bool(value) and len(value)<=4096, "invalid declared location")
    path=Path(value)
    require(not path.is_absolute() and str(path)==value and all(p not in (".","..") for p in value.split("/")),
            "locations must be normalized relative paths")
    current=root
    for name in path.parts:
        current=current/name
        if current.is_symlink() and not (allow_final_symlink and current==root/path):
            raise ValueError("symlink outside approved path semantics")
    return current


def scan_repos(root, paths, counts, gaps):
    scopes=[]
    for value in paths:
        path=declared(root,value)
        require(all(not path.is_relative_to(old) and not old.is_relative_to(path) for old in scopes),
                "overlapping repository declarations")
        scopes.append(path)
        try:
            report=discover_git.inspect(path)
        except (discover_git.Gap,OSError):
            gaps.add("unreadable_repository_scope"); continue
        if report["coverage"]!="observed_within_scope" or not report["repositories"]:
            gaps.add("incomplete_repository_scope")
        for repo in report["repositories"]:
            counts["repositories"]+=1
            counts["localRefs"]+=len(repo["refs"])
            if repo["lfs_storage_marker"]:
                gaps.add("lfs_payloads_not_attested")
            if repo["name_collision_groups"]:
                gaps.add("ref_name_collisions")
            for w in repo["worktrees"]:
                counts["worktrees"]+=w["kind"]=="worktree"
                counts["detachedWorktrees"]+=w["head"]=="detached"
                if w["head"]=="detached":
                    gaps.add("detached_worktree_review")
                if not w["refs_observed"]:
                    gaps.add("local_refs_incomplete")
                if w["gitmodules_marker"] or w["index_gitlinks"]:
                    gaps.add("submodule_scope_unverified")
                for kind,number in (w["changes"] or {}).items():
                    if number:
                        gaps.add("uncommitted_local_changes")
                    counts[kind+"Paths"]+=number
    if not scopes:
        gaps.add("no_repositories_declared")


def config_refs(root, items, counts, gaps):
    roles=Counter()
    seen=set()
    for row in items:
        require(isinstance(row,dict) and set(row)=={"role","path"} and row["role"] in CONFIG_ROLES,
                "invalid config declaration")
        path=declared(root,row["path"],allow_final_symlink=True)
        require(path not in seen,"duplicate config location")
        seen.add(path)
        roles[row["role"]]+=1
        try:
            info=path.lstat()
        except FileNotFoundError:
            counts["missingConfigReferences"]+=1
            gaps.add("missing_declared_config_reference")
            continue
        if stat.S_ISLNK(info.st_mode):
            counts["symbolicConfigReferences"]+=1
            gaps.add("config_link_target_not_opened")
        elif stat.S_ISREG(info.st_mode):
            counts["regularConfigReferences"]+=1
        else:
            gaps.add("unsupported_config_reference")
    if not roles:
        gaps.add("no_config_references_declared")
    return dict(roles)


def snapshot_files(main, dest, limit):
    # Never open source SQLite with the engine. Even a read-only connection to
    # a WAL database can create a shared-memory sidecar on writable mounts.
    paths={suffix:Path(str(main)+suffix) for suffix in ("","-wal","-journal")}
    def shape(path):
        try:
            info=path.lstat()
        except FileNotFoundError:
            return None
        require(stat.S_ISREG(info.st_mode),"unexpected database or sidecar file")
        return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns
    before={suffix:shape(path) for suffix,path in paths.items()}
    require(before[""] and sum(v[2] for v in before.values() if v)<=limit,"missing or oversized database")
    # A rollback journal can represent an interrupted write. Leave its
    # recovery to the original DB owner, never guess its disposition here.
    require(not before["-journal"] or before["-journal"][2]==0,"possibly hot rollback journal")
    for suffix,metadata in before.items():
        if metadata is None or suffix=="-journal":
            continue
        fd=os.open(paths[suffix],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as source, Path(str(dest)+suffix).open("xb") as out:
            info=os.fstat(source.fileno())
            require(stat.S_ISREG(info.st_mode) and (info.st_dev,info.st_ino,info.st_size)==metadata[:3],
                    "source database identity changed")
            remaining=metadata[2]
            while remaining:
                data=source.read(min(1<<20,remaining))
                require(data,"database truncated during copy")
                out.write(data)
                remaining-=len(data)
            require(not source.read(1),"database grew during copy")
    require(before=={s:shape(v) for s,v in paths.items()},"database changed during observation")


def semantic(image, counts, gaps):
    with recovery.closed_database(image) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        def has(name,fields):
            if name not in tables or not fields<={r[1] for r in db.execute("PRAGMA table_info("+name+")")}:
                gaps.add("operational_semantic_tables_incomplete")
                return False
            return True
        if has("sobol_model_attempts",{"state"}):
            counts["unsettledModelAttempts"]+=db.execute(
                "SELECT count(*) FROM sobol_model_attempts WHERE state IS NOT 'settled'").fetchone()[0]
        if has("sobol_tool_reservations",{"invocation_id","work_order_id"}):
            counts["toolReservationRecords"]+=db.execute("SELECT count(*) FROM sobol_tool_reservations").fetchone()[0]
        if has("sobol_delegation_grants",{"state","units","returned"}):
            open_grants,units=db.execute("""SELECT count(*),coalesce(sum(units-returned),0)
                FROM sobol_delegation_grants WHERE state IS NOT 'closed'""").fetchone()
            counts["unclosedDelegationGrants"]+=open_grants
            counts["unclosedGrantUnits"]+=units
        if has("sobol_org_branches",{"base","imported"}):
            inherited=db.execute("SELECT count(*) FROM sobol_org_branches WHERE base IS NOT NULL OR imported IS NOT NULL").fetchone()[0]
            if inherited:
                counts["inheritedBranches"]+=inherited
                gaps.add("inherited_branch_requires_native_projection")
        if has("sobol_org_events",{"branch","subject","kind","rev","value"}) and has("sobol_org_versions",{"digest","body"}):
            # Only the latest locally recorded fact for each branch/subject.
            # Join to closed SQLite data without extracting any credentials,
            # messages, artifact bodies or config values into an output file.
            rows=db.execute("""WITH latest AS (
                    SELECT branch,subject,max(rev) AS rev FROM sobol_org_events WHERE kind='put' GROUP BY branch,subject)
                SELECT json_extract(v.body,'$.kind'),json_extract(v.body,'$.state'),count(*) FROM latest l
                JOIN sobol_org_events e ON (e.branch,e.subject,e.rev)=(l.branch,l.subject,l.rev)
                LEFT JOIN sobol_org_versions v ON v.digest=e.value GROUP BY 1,2""")
            for kind,state,n in rows:
                if kind is None:
                    gaps.add("unreadable_organization_fact")
                    continue
                counts["latestLocallyRecordedEntities"]+=n
                if kind in FINISHED and state not in FINISHED[kind]:
                    counts["unresolved"+kind.title()+"Records"]+=n
    if any(counts.get(k,0) for k in ("unsettledModelAttempts","unclosedDelegationGrants","unresolvedEffectRecords",
           "unresolvedLeaseRecords","unresolvedAuthorityRecords","unresolvedBudgetRecords","toolReservationRecords")):
        gaps.add("operational_obligations_require_reconciliation")


def inspect(root, manifest, lock, scratch, limit=2<<30):
    root=root.resolve(strict=True)
    require(root.is_dir() and not scratch.resolve().is_relative_to(root),"writable scratch must be outside source")
    require(set(manifest)=={"format","repositories","databases","configReferences"} and
            manifest["format"]=="sobol.closed-mount-input/v1" and all(isinstance(manifest[k],list) and
            len(manifest[k])<=256 for k in ("repositories","databases","configReferences")) and
            len(set(manifest["databases"]))==len(manifest["databases"]),"unsupported manifest")
    counts=Counter()
    # A closed local mount establishes neither remote refs nor a live writer
    # fence. Neither absence is interpreted as a clean/empty production state.
    gaps={"current_remote_refs_unobserved","live_writer_and_effect_boundary_unverified",
          "external_financial_commitments_unverified","configuration_completeness_unverified"}
    scan_repos(root,manifest["repositories"],counts,gaps)
    roles=config_refs(root,manifest["configReferences"],counts,gaps)
    if not manifest["databases"]:
        gaps.add("no_databases_declared")
    with tempfile.TemporaryDirectory(dir=scratch,prefix="sobol-preflight-") as temp:
        for index,value in enumerate(manifest["databases"]):
            path=declared(root,value)
            counts["declaredDatabases"]+=1
            folder=Path(temp)/str(index)
            folder.mkdir(mode=0o700)
            try:
                image=folder/"observation.sqlite"
                snapshot_files(path,image,limit)
                store=folder/"recovery-kits"
                backup=recovery.retain(image,lock,store)
                sealed=store/backup["anchor"]
                recovery.kit_record(sealed,backup["anchor"])
                counts["verifiedT3Backups"]+=1
                counts["orchestrationFacts"]+=backup["database"]["event_rows"]
                counts["nativeBindings"]+=backup["database"]["binding_rows"]
                semantic(sealed/"statev2.sqlite",counts,gaps)
            except (ValueError,KeyError,OSError,sqlite3.Error,TimeoutError):
                counts["unqualifiedDatabases"]+=1
                gaps.add("unknown_changing_or_unreadable_database")
    return {"format":"sobol.mounted-preflight.v1","decision":"hold","coverage":"declared-offline-scope",
            "counts":dict(sorted(counts.items())),"configReferenceKinds":roles,"gaps":sorted(gaps),
            "declaredApplicationConfigValuesRead":False,"servicesStarted":0,"productionActivated":False}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mount",type=Path)
    parser.add_argument("private_manifest",type=Path)
    parser.add_argument("candidate_lock",type=Path)
    parser.add_argument("--scratch",type=Path,required=True)
    parser.add_argument("--max-database-bytes",type=int,default=2<<30)
    args=parser.parse_args()
    try:
        require(args.private_manifest.stat().st_size<=1<<20 and args.max_database_bytes>0,"unsupported input size")
        manifest=json.loads(args.private_manifest.read_bytes(),object_pairs_hook=unique_fields)
        report=inspect(args.mount,manifest,args.candidate_lock,args.scratch,args.max_database_bytes)
        print(json.dumps(report,sort_keys=True))
    except (KeyError,ValueError,OSError,TypeError,sqlite3.Error):
        parser.exit(2,"offline preflight blocked; verify the declared mount, input profile and scratch location\n")
