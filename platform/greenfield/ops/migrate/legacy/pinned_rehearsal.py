#!/usr/bin/env python3
"""Rehearse a portable migration and return using only the private disabled passport fixture."""
import argparse
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace

sys.dont_write_bytecode = True
from pinned_passports import CODEC, ident, require
from import_capture import canonical, load, read
from rehearsal import fenced_switch as fence


def ro(path):
    return contextlib.closing(sqlite3.connect(path.resolve(strict=True).as_uri()+"?mode=ro",uri=True))


def native_facts(db_file, branch):
    current, events = {}, []
    with ro(db_file) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        require(db.execute("PRAGMA application_id").fetchone()[0] == 0x53423546 and
                db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and
                db.execute("PRAGMA foreign_key_check").fetchone() is None, "invalid private fixture")
        require(db.execute("SELECT branch FROM sobol_org_branches").fetchall()==[(branch,)],"foreign source branch")
        receipts = {r[0]:r[1:] for r in db.execute("SELECT request,digest,reply FROM sobol_org_receipts")}
        rows=db.execute("""SELECT e.rev,e.kind,e.subject,e.value,v.body FROM sobol_org_events e
            LEFT JOIN sobol_org_versions v ON v.digest=e.value WHERE e.branch=? ORDER BY e.rev""",(branch,))
        for at,kind,key,version,body in rows:
            require(at==len(events)+1 and kind=="put" and hashlib.sha256(body.encode()).hexdigest()==version,
                    "source fact or payload mismatch")
            ent=load(body.encode())
            require(ent["key"]==key and ent["state"]=="legacy-disabled" and ent["kind"]=="matryoshka" and
                    not ({"model","text","binding","budget","lease"} & ent.keys()),"unexpected active source")
            events.append((at,key,version))
            current[key]=ent
        require(len(receipts)==len(events),"missing or extra native mutation receipt")
        acknowledged={}
        for request,(command_digest,answer) in receipts.items():
            result=load(answer.encode())
            at=result["at"]
            require(isinstance(at,int) and 0<at<=len(events) and at not in acknowledged and
                    result["branch"]==branch and events[at-1]==(at,result["key"],result["digest"]),
                    "mutation receipt does not match a source fact")
            payload=load(db.execute("SELECT body FROM sobol_org_versions WHERE digest=?",(result["digest"],)).fetchone()[0].encode())
            require(result["id"]==payload.pop("origin"),"mutation receipt origin differs")
            command={"op":"put","request":request,"branch":branch,"expected":at-1,"entity":payload}
            require(hashlib.sha256(canonical(command).rstrip(b"\n")).hexdigest()==command_digest,
                    "mutation receipt does not bind source command")
            acknowledged[at]=True
    return current,len(events)


def git(repo,*args,data=None):
    env={"PATH":os.defpath,"GIT_CONFIG_GLOBAL":os.devnull,"GIT_CONFIG_NOSYSTEM":"1","GIT_NO_REPLACE_OBJECTS":"1",
         "GIT_NO_LAZY_FETCH":"1","GIT_ALLOW_PROTOCOL":"","LC_ALL":"C"}
    return subprocess.check_output(["git","--git-dir",repo,"-c","core.hooksPath=/dev/null",*args],
                                 env=env,input=data,stderr=subprocess.DEVNULL)


def init_git(path):
    path.mkdir(mode=0o700)
    git(path,"init","--bare","--quiet","--template=")


def derived_objects(entities, stage, source):
    seen=set()
    for entity in entities.values():
        require([r["kind"] for r in entity["refs"]]==["passport-facts","quarantined-fields"],
                "unexpected source pins")
        for ref in entity["refs"]:
            oid=ref["oid"]
            if oid in seen:
                continue
            seen.add(oid)
            require(git(stage,"rev-parse","--verify","refs/sobol/legacy-assets/"+oid).decode().strip()==oid and
                    git(stage,"cat-file","-t",oid).strip()==b"blob","source evidence pin unavailable")
            data=git(stage,"cat-file","blob",oid)
            require(git(source,"hash-object","-w","--stdin",data=data).decode().strip()==oid,"derived object changed")
    return seen


def inventory_status(inventory):
    # This worker reads historical technical passports only. Even complete
    # coverage of that scope cannot establish any current machine contour.
    require(inventory.get("repositories") and isinstance(inventory.get("live_inventory_complete"),bool),
            "unknown historical inventory profile")
    return {"observed":"historical-passports","currentEvidence":{k:"unverified" for k in
                ("allLocalAndRemoteRefs","dirtyAndDetachedWorktrees","installedConfigAndSecretsInventory",
                 "liveSessionsLeasesAndBudgets","irreversibleEffectsAndExternalCommitments")},
            "decision":"hold","activation":False}


def run(stage,dataset,t3,portable,inventory,*,fault=None):
    branch="e1-passports-"+ident(CODEC,dataset)[:16]
    orig=stage/"passports.sqlite"
    imported,evcount=native_facts(orig,branch)
    require(imported,"empty private stage")
    with tempfile.TemporaryDirectory(prefix="sobol-passport-rehearsal-") as folder:
        work=Path(folder)
        src,child=work/"original.sqlite",work/"child.sqlite"
        source_git,target_git=work/"source.git",work/"child.git"
        with ro(orig) as old, contextlib.closing(sqlite3.connect(src)) as dest:
            old.backup(dest)
        init_git(source_git);init_git(target_git)
        refs=derived_objects(imported,stage/"legacy-assets.git",source_git)
        options=SimpleNamespace(server=None,t3=t3,node=os.environ.get("SOBOL_TEST_NODE","node"),token_fd=None,
                                database=src,git_repo=source_git,bundle=work/"private.bundle")
        do=lambda cfg,**cmd:portable.native(cfg,cmd)
        before=do(options,op="view",branch=branch)
        def parse_view(view):
            by_key={e["key"]:e for e in view["entities"]}
            require(len(by_key)==len(view["entities"]),"duplicated instance")
            for entity in by_key.values():
                require(entity["links"]==[] and entity["parentId"]==
                        (by_key[entity["parent"]]["id"] if entity["parent"] else None),"remapped parent mismatch")
            return {k:{field:value for field,value in e.items() if field not in ("id","parentId")} for k,e in by_key.items()}
        require(parse_view(before)==imported and before["at"]==evcount,"source facts and ordinary view diverged")
        point=do(options,op="checkpoint",branch=branch,request="private-source-checkpoint",expected=evcount)
        options.point=point["checkpoint"]
        receipt=portable.save_native(options)
        alt=SimpleNamespace(**vars(options)); alt.database=child;alt.git_repo=target_git
        alt.branch="e2-restored";alt.request="e2-private-restore";alt.expected_sha256=receipt["bundleSha256"]
        first=portable.restore_native(alt)
        require(first==portable.restore_native(alt),"duplicate restore after lost ACK")
        baseline=do(alt,op="view",branch=alt.branch)
        require(parse_view(baseline)==imported and baseline["namespace"]!=before["namespace"] and
                not ({x["id"] for x in baseline["entities"]}&{x["id"] for x in before["entities"]}),
                "restored graph or new instance IDs disagree")
        def verify_pins():
            for oid in refs:
                key="refs/sobol/checkpoints/"+receipt["checkpointDigest"]+"/"+oid
                require(git(target_git,"rev-parse","--verify",key).decode().strip()==oid and
                        git(source_git,"cat-file","blob",oid)==git(target_git,"cat-file","blob",oid),
                        "restored protected object unavailable")
        verify_pins()
        if fault:
            fault(target_git,receipt,refs)
            verify_pins()
        installation=work/"disposable-installation"
        fence.install_fixture(installation)
        target_marker="rehearsal-only-decision"
        def verify():
            source=do(options,op="view",branch=branch)
            target=do(alt,op="view",branch=alt.branch)
            graph={x["key"]:x for x in target["entities"]}
            probe=graph.pop(target_marker,None)
            plain={**target,"entities":list(graph.values())}
            require(parse_view(source)==parse_view(plain)==imported and source["at"]==evcount,
                    "simulated transfer would lose a source fact")
            if probe:
                require(probe["kind"]=="decision" and probe["state"]=="observed","unexpected trial action")
            verify_pins()
            return {"verdict":"pass","source":fence.digest(source),"target":fence.digest(target),
                    "pins":fence.digest(sorted(refs))}
        def change(frm,to,epoch):
            consent={"kind":"synthetic-fixture-decision","from":frm,"to":to,"expectedEpoch":epoch,
                     "evidenceDigest":fence.digest(verify())}
            return fence.activate(installation,f"{frm}-{to}",consent,verify)
        change("legacy","candidate",0)
        with fence.writer(installation,1,"candidate"):
            do(alt,op="put",branch=alt.branch,request="independent-trial",expected=baseline["at"],
               entity={"kind":"decision","key":target_marker,"parent":None,"state":"observed"})
        change("candidate","legacy",1)
        with fence.writer(installation,2,"legacy"):
            verify()
            require(do(options,op="view",branch=branch)==before,"returned source changed")
        require(any(x["key"]==target_marker for x in do(alt,op="view",branch=alt.branch)["entities"]),
                "return lost independent child decision")
        restored_facts,restored_rows=native_facts(orig,branch)
        require(restored_facts==imported and restored_rows==evcount,"original private stage changed")
        eligibility=inventory_status(inventory)
        return {"codec":"sobol.e2.private-passports-rehearsal.v1","sourceMutationReceipts":evcount,
                "reconciledNativeFacts":evcount,"disabledInstancesRestored":len(imported),
                "freshInstanceIdentifiers":len(imported),"comparedProtectedRefs":len(refs),
                "restoresAttempted":2,"restoredBranches":1,"testWriterTransitions":2,"independentChildFactsAfterReturn":1,
                "unverifiedCurrentContours":len(eligibility["currentEvidence"]),
                "productionCutoverAllowed":False,"liveWritersTouched":0}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("private_stage",type=Path)
    p.add_argument("inventory",type=Path)
    p.add_argument("prepared_t3",type=Path)
    p.add_argument("--dataset",required=True)
    p.add_argument("--portable",type=Path, default=Path(__file__).resolve().parents[2]/"organization/portable.py")
    args=p.parse_args()
    try:
        spec=importlib.util.spec_from_file_location("sobol_portable_ops",args.portable)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        result=run(args.private_stage,args.dataset,args.prepared_t3,module,load(read(args.inventory,16<<20)))
        print(json.dumps(result,sort_keys=True))
    except (ValueError,KeyError,TypeError,OSError,sqlite3.Error,subprocess.SubprocessError):
        p.exit(2,"private staged rehearsal blocked; check source and target evidence locally\n")
