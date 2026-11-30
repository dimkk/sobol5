#!/usr/bin/env python3
"""Upgrade or recover one stopped, installed Sobol application on Linux."""
import argparse
import contextlib
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
import uuid

from application_upgrade import identify
from component_stage import T3
from recovery import canonical, digest, flush, inspect_db, publish, require, retain
import runtime_switch as selector

DB = Path("t3/userdata/statev2.sqlite")
HOLD = re.compile(r"product-transitions/([a-f0-9-]{36})/intent\.json")
HEX = re.compile(r"[a-f0-9]{64}")


def read_database(state):
    return contextlib.closing(sqlite3.connect((state / DB).absolute().as_uri()+"?mode=ro", uri=True))


def native_state(state, *, drain=False):
    with read_database(state) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if drain:
            checks = {
                "orchestration_v2_projection_runs": "status NOT IN ('completed','failed','cancelled','interrupted','rolled_back')",
                "orchestration_v2_projection_run_attempts": "status NOT IN ('completed','failed','cancelled','interrupted')",
                "orchestration_v2_effect_outbox": "status IN ('pending','running')",
                "sobol_control_native_orders": "attempt IS NOT NULL AND (settled!=1 OR sealed_tree IS NULL)",
                "sobol_control_activations": "status IN ('preparing','ready')",
            }
            for table, condition in checks.items():
                if table in tables:
                    require(not db.execute(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1").fetchone(),
                            "drain native execution before switching: "+table)
        migrations = db.execute("SELECT migration_id,name FROM effect_sql_migrations ORDER BY migration_id").fetchall()
        # These are canonical native events with immutable values, including old organization IDs.
        evidence = hashlib.sha256()
        if "sobol_org_events" in tables:
            for row in db.execute("SELECT branch,rev,kind,subject,value FROM sobol_org_events ORDER BY branch,rev"):
                evidence.update(canonical(row))
        return {"migrations":migrations,"organizationEventsSha256":evidence.hexdigest()}


def private(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid==os.getuid() and info.st_mode&0o077==0,
            "expected private owned state directory")


def entries(state):
    for base, dirs, names in os.walk(state, followlinks=False):
        for name in sorted(dirs+names):
            path = Path(base)/name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                target = os.readlink(path)
                require(not os.path.isabs(target) and path.resolve(strict=False).is_relative_to(state.resolve()),
                        "state contains a link outside the snapshot")
            else:
                require(stat.S_ISDIR(mode) or stat.S_ISREG(mode),"state contains a live socket or special file")
            yield path


def state_digest(state):
    """Recheck the exact migrated payload after a power loss or a lost acknowledgement."""
    h=hashlib.sha256()
    for path in sorted(entries(state),key=lambda p:p.relative_to(state).as_posix()):
        mode=path.lstat().st_mode
        value=os.readlink(path) if stat.S_ISLNK(mode) else digest(path) if stat.S_ISREG(mode) else None
        h.update(canonical([path.relative_to(state).as_posix(),mode,value]))
    return h.hexdigest()


def write_record(path, value):
    path.write_bytes(canonical(value))
    path.chmod(0o400)
    flush(path)


def snapshot(root, state, source, generation):
    private(state)
    native = native_state(state,drain=True)
    home_id = selector.identifier(root)
    store = root/"product-snapshots"
    store.mkdir(mode=0o700,exist_ok=True)
    private(store)
    with tempfile.TemporaryDirectory(dir=store,prefix=".capture-") as tmp:
        stage=Path(tmp)/"snapshot"
        stage.mkdir(mode=0o700)
        image=retain(state/DB,generation/"components/evidence/candidate.lock.json",Path(tmp)/"sqlite")
        closed=Path(tmp)/"sqlite"/image["anchor"]/"statev2.sqlite"
        archive=stage/"state.tar"
        with tarfile.open(archive,"w",dereference=False) as tf:
            for item in entries(state):
                name=item.relative_to(state).as_posix()
                if name in (str(DB)+"-wal",str(DB)+"-shm",str(DB)+"-journal"):
                    continue
                # The native backup holds all committed WAL frames.
                tf.add(closed if name==str(DB) else item,arcname=name,recursive=False)
        archive.chmod(0o400)
        flush(archive)
        record={"format":"sobol.product-state.v1","installation":home_id,"epoch":source["epoch"],
                "generation":source["anchor"],"archiveSha256":digest(archive),"databaseSha256":digest(closed),
                "retainedDatabaseManifest":image["anchor"],"native":native}
        write_record(stage/"manifest.json",record)
        anchor=digest(stage/"manifest.json")
        flush(stage)
        publish(stage,store/anchor)
        verify_snapshot(root,anchor)
        return anchor


def verify_snapshot(root,anchor):
    require(HEX.fullmatch(anchor) is not None,"invalid product snapshot digest")
    directory=root/"product-snapshots"/anchor
    private(directory)
    require(digest(directory/"manifest.json")==anchor,"product snapshot manifest changed")
    record=json.loads((directory/"manifest.json").read_bytes())
    require(record["format"]=="sobol.product-state.v1" and record["installation"]==selector.identifier(root)
            and digest(directory/"state.tar")==record["archiveSha256"],"different product snapshot owner or payload")
    return record


def restore_snapshot(root,anchor,destination):
    record=verify_snapshot(root,anchor)
    destination.mkdir(mode=0o700)
    with tarfile.open(root/"product-snapshots"/anchor/"state.tar","r:") as tf:
        # Created only from validated private state. The reader independently
        # rejects unsupported names and link escapes before making any active selection.
        def private_state_filter(member, path):
            checked=tarfile.data_filter(member,path)
            if checked is None or checked.issym() or checked.islnk():
                return checked
            # data_filter deliberately leaves directory modes to the umask.
            # T3's Git, manifest and credential directories require their
            # original private permissions, including after a machine restart.
            return checked.replace(mode=member.mode & 0o777)
        tf.extractall(destination,filter=private_state_filter)
    for _ in entries(destination):
        pass
    image=destination/DB
    require(digest(image)==record["databaseSha256"],"snapshot did not restore its retained database")
    image.chmod(0o600)
    inspect_db(image)
    return record


def migrate(generation,state,prior):
    # The shipped CLI's environment-auth service opens Sqlite.layerCliConfig and
    # holds the native T3 ownership lock for its migrations. It starts no workers.
    executable=[str(generation/"bin/node"),str(generation/"components"/T3),"auth","session"]
    home=state/"t3"
    env={"PATH":os.defpath,"HOME":str(state),"T3CODE_HOME":str(home),"LANG":"C.UTF-8","CI":"1",
         "XDG_CONFIG_HOME":str(state/".config"),"XDG_STATE_HOME":str(state/".local/state"),
         "XDG_DATA_HOME":str(state/".local/share"),"XDG_CACHE_HOME":str(state/".cache")}
    # A copied descriptor may name a port reused by an unrelated installation.
    # Offline revocation must always target the cloned, native T3 database.
    (home/"userdata/server-runtime.json").unlink(missing_ok=True)
    def cli(*arguments):
        result=subprocess.run([*executable,*arguments,"--base-dir",str(home)],env=env,cwd=state,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120)
        require(result.returncode==0,"target T3 could not migrate or retire an earlier credential")
        return result.stdout
    sessions=json.loads(cli("list","--json"))
    for session in sessions:
        cli("revoke",session["sessionId"])
    require(json.loads(cli("list","--json"))==[],"previous T3 credentials remain active")
    projected=native_state(state,drain=True)
    require(projected["organizationEventsSha256"]==prior["native"]["organizationEventsSha256"],
            "native migration changed acknowledged organization events")
    with contextlib.closing(sqlite3.connect(state/DB)) as db:
        require(db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]==0,"migration database is busy")
        require(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and
                db.execute("PRAGMA foreign_key_check").fetchone() is None,"target native migration failed integrity checks")
    return {"appliedMigrations":projected["migrations"],"organizationEventsSha256":projected["organizationEventsSha256"],
            "invalidatedSessions":len(sessions)}


def inode(path):
    data=path.lstat()
    require(stat.S_ISDIR(data.st_mode),"invalid transition state directory")
    return [data.st_dev,data.st_ino]


def exchange(left,right):
    fn=ctypes.CDLL(None,use_errno=True).renameat2
    if fn(-100,os.fsencode(left),-100,os.fsencode(right),2)!=0:
        code=ctypes.get_errno()
        raise OSError(code,os.strerror(code))
    flush(left.parent)
    flush(right.parent)


def sync_tree(state):
    paths=list(entries(state))
    for path in reversed(paths):
        if not path.is_symlink():
            flush(path)
    flush(state)


def set_hold(root, transaction):
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        pointer=Path(tmp)/"fence"
        pointer.symlink_to("product-transitions/"+transaction+"/intent.json")
        os.replace(pointer,root/"current")
        flush(root)


def recover_locked(root, fault=None):
    pointer=os.readlink(root/"current")
    pending=HOLD.fullmatch(pointer)
    if not pending:
        return selector.status(root)
    journal=root/pointer
    m=json.loads(journal.read_bytes())
    require(m["installation"]==selector.identifier(root) and pending[1]==str(uuid.UUID(m["transaction"])),
            "transition belongs to another installation")
    work=root/"product-transitions"/m["transaction"]/"next"
    state=root/"state"
    target=m["next"]
    path,compatibility=selector.verified(root,Path(target["generation"]),target["anchor"])
    require(path==target["generation"] and compatibility==target["compatibility"],"target release changed before selection")
    verify_snapshot(root,m["fromSnapshot"])
    verify_snapshot(root,m["basis"])
    if fault:
        fault("fenced")
    prepared=work if inode(state)==m["sourceInode"] else state
    require(inode(prepared)==m["targetInode"] and state_digest(prepared)==m["targetStateSha256"],
            "prepared native state changed before activation")
    if prepared==work:
        exchange(state,work)
    require(inode(state)==m["targetInode"] and inode(work)==m["sourceInode"],"transition state identity mismatch")
    if fault:
        fault("exchanged")
    selector.publish_selection(root,target)
    require(selector.status(root)==target,"unexpected active generation")
    return target


def change(root,generation,anchor,expected,old_anchor,rollback=None,*,fault=None):
    with selector.fence(root), contextlib.ExitStack() as locks:
        require(not HOLD.fullmatch(os.readlink(root/"current")),"a prepared product transition requires recover")
        current=selector.status(root)
        require(expected>0 and current["epoch"]==expected and current["anchor"]==old_anchor and old_anchor!=anchor,
                "stale product source epoch or generation")
        generation=Path(generation)
        path,compatibility=selector.verified(root,generation,anchor)
        old=Path(current["generation"])
        selector.verified(root,old,old_anchor)
        # Validate release binaries and source receipts independently of filenames.
        prior_id=identify(old,old_anchor)
        target_id=identify(generation,anchor)
        require(prior_id["t3"]["tree"]!=target_id["t3"]["tree"],"use the routine selector for unchanged applications")
        authorization=current.get("productTransition",{})
        if rollback:
            basis=verify_snapshot(root,rollback)
            require(authorization.get("action")=="upgrade" and authorization.get("fromSnapshot")==rollback and
                    basis["generation"]==anchor and basis["epoch"]==expected-1,"snapshot is not the selected release's rollback point")
        state=root/"state"
        # Also fence supported native CLI database writers while capturing and publishing.
        # Old descriptors can only refer to the retired directory after exchange.
        db=locks.enter_context(contextlib.closing(sqlite3.connect((state/DB).as_uri()+"?mode=rw",uri=True,timeout=0)))
        db.execute("BEGIN IMMEDIATE")
        saved=snapshot(root,state,current,old)
        txid=str(uuid.uuid4())
        transactions=root/"product-transitions"
        transactions.mkdir(mode=0o700,exist_ok=True)
        private(transactions)
        directory=transactions/txid
        directory.mkdir(mode=0o700)
        next_state=directory/"next"
        basis=rollback or saved
        source=restore_snapshot(root,basis,next_state)
        trial=migrate(generation,next_state,source)
        record={"action":"rollback" if rollback else "upgrade","from":old_anchor,"fromSnapshot":saved,
                "basis":basis,"migration":trial}
        target={"epoch":expected+1,"anchor":anchor,"generation":path,"compatibility":compatibility,
                "productTransition":record}
        intent={"installation":selector.identifier(root),"transaction":txid,"priorPointer":os.readlink(root/"current"),
                "fromSnapshot":saved,"basis":basis,"sourceInode":inode(state),"targetInode":inode(next_state),
                "targetStateSha256":state_digest(next_state),"next":target}
        write_record(directory/"intent.json",intent)
        sync_tree(next_state)
        flush(directory)
        flush(transactions)
        set_hold(root,txid)
        return recover_locked(root,fault)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    cmd=parser.add_subparsers(dest="action",required=True)
    for name in ("upgrade","rollback","recover"):
        q=cmd.add_parser(name)
        q.add_argument("installation",type=Path)
        if name!="recover":
            q.add_argument("generation",type=Path)
            q.add_argument("--epoch",type=int,required=True)
            q.add_argument("--from",dest="prior",required=True)
            q.add_argument("--expect",required=True)
        if name=="rollback":
            q.add_argument("--snapshot",required=True)
    args=parser.parse_args()
    root=args.installation.absolute()
    if args.action=="recover":
        with selector.fence(root):
            result=recover_locked(root)
    else:
        result=change(root,args.generation.absolute(),args.expect,args.epoch,args.prior,getattr(args,"snapshot",None))
    print(json.dumps(result,sort_keys=True))


if __name__=="__main__":
    main()
