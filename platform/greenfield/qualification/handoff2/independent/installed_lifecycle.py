"""Observe schema replay and execution-generation changes on delivered Linux kits."""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

RECOVERY = Path(__file__).resolve().parents[3] / "ops/recovery"
sys.path.insert(0, str(RECOVERY))
from offline_bundle import extract
from node_patch import ARCHIVE
from recovery import canonical, digest, require
from runtime_health import config, port, read_when_ready, stop, t3_args

OLD_TAR = "70da0e38f5058ab86d3ac3c45d2d27c4e0ba851b5d5d088519538a80a23aa7e8"


@contextlib.contextmanager
def native(generation, state, current, *, bad=False, selection=None):
    # Keep the normal native provider entry stable across restarts. No turns are requested.
    if current.is_symlink():
        current.unlink()
    current.symlink_to(generation / "bin/opencode")
    home, project, env = config(generation, state, current, engineering=False)
    listen = port()
    secret = secrets.token_hex(32)
    with tempfile.TemporaryFile() as auth, tempfile.TemporaryFile() as log:
        auth.write(canonical({"host":"127.0.0.1","port":listen,"mode":"desktop","t3Home":str(home),
            "noBrowser":True,"tailscaleServeEnabled":False,"tailscaleServePort":443,
            "desktopBootstrapToken":secret,"shellEnvironmentPrepared":True}))
        auth.seek(0)
        argv=t3_args(generation,home,project,listen)
        argv[-1:-1]=["--bootstrap-fd",str(auth.fileno())]
        if selection is not None:
            install,epoch,anchor=selection
            argv=[sys.executable,"-B",str(generation/"tools/runtime_switch.py"),"serve",str(install),
                  "--epoch",str(epoch),"--expect",anchor,"--bootstrap-fd",str(auth.fileno()),"--port",str(listen)]
        process=subprocess.Popen(argv,cwd=project,env=env,pass_fds=(auth.fileno(),),
                                 stdout=log,stderr=log,start_new_session=True)
        try:
            if bad:
                code=process.wait(timeout=45)
                log.seek(0)
                diagnostic=log.read().decode(errors="replace")
                require(code != 0 and "skip required schema migrations" in diagnostic,
                        "candidate did not explicitly reject the incompatible ledger")
                yield {"exit":code,"reason":"skip required schema migrations","logSha256":hashlib.sha256(diagnostic.encode()).hexdigest()}
            else:
                url=f"http://127.0.0.1:{listen}"
                form=urllib.parse.urlencode({"grant_type":"urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token_type":"urn:t3:params:oauth:token-type:environment-bootstrap",
                    "requested_token_type":"urn:ietf:params:oauth:token-type:access_token","subject_token":secret}).encode()
                token=read_when_ready(process,urllib.request.Request(url+"/oauth/token",data=form),log)["access_token"]
                require(Path(f"/proc/{process.pid}/exe").samefile(generation / "bin/node"),"wrong running generation")
                def org(command):
                    request=urllib.request.Request(url+"/api/sobol/v1/organization",data=canonical(command),
                        headers={"Content-Type":"application/json","Authorization":"Bearer "+token})
                    return read_when_ready(process,request,log,replayable=command["op"] in ("view","replay","put"))
                yield org
        finally:
            stop(process)


def sql(db, statement):
    with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as connection:
        return connection.execute(statement).fetchall()


LEDGER="SELECT migration_id,name FROM effect_sql_migrations ORDER BY migration_id"
EVENTS="SELECT branch,rev,kind,subject,value FROM sobol_org_events ORDER BY branch,rev"


def migration(old, candidate, root):
    state=root/"home"
    provider=root/"provider"
    db=state/"t3/userdata/statev2.sqlite"
    branch="installed-lifecycle"
    with native(old,state,provider) as org:
        org({"op":"init","branch":branch})
        ack=org({"op":"put","branch":branch,"expected":0,"request":"prior-fact",
                 "entity":{"key":"prior","kind":"decision","parent":None,"state":"recorded","links":[],"refs":[]}})
        before=org({"op":"replay","branch":branch})
    old_ledger=sql(db,LEDGER)
    original_events=sql(db,EVENTS)
    inode=db.stat().st_ino
    require(before["at"]==1 and len(before["entities"])==1 and len(original_events)==1, "old generation did not persist its fact")
    with native(candidate,state,provider) as org:
        after=org({"op":"replay","branch":branch})
    ledger=sql(db,LEDGER)
    require(ledger[:len(old_ledger)]==old_ledger and len(ledger)>len(old_ledger), "no supported forward migration applied")
    require(db.stat().st_ino==inode and after==before and sql(db,EVENTS)==original_events, "native migration changed an acknowledged fact")
    with native(candidate,state,provider) as org:
        require(org({"op":"replay","branch":branch})==after,"second replay changed")
    require(sql(db,LEDGER)==ledger,"migration was not idempotent")
    # Change precisely one recorded name in a copy of the migrated private home.
    bad=root/"incompatible"
    shutil.copytree(state,bad,symlinks=True)
    damaged=bad/"t3/userdata/statev2.sqlite"
    with contextlib.closing(sqlite3.connect(damaged)) as conn:
        conn.execute("UPDATE effect_sql_migrations SET name='ForeignFixture' WHERE migration_id=?",(ledger[-1][0],))
        conn.commit()
    invalid_ledger=sql(damaged,LEDGER)
    with native(candidate,bad,provider,bad=True) as refusal: pass
    require(sql(damaged,LEDGER)==invalid_ledger and sql(damaged,EVENTS)==original_events,"rejected startup changed durable history")
    return {"oldRuntimeTarSha256":OLD_TAR,"oldGeneration":digest(old/"runtime.json"),
            "oldLedger":old_ledger,"newLedger":ledger,"acknowledgedVersion":ack["digest"],
            "beforeProjectionSha256":hashlib.sha256(canonical(before)).hexdigest(),
            "afterProjectionSha256":hashlib.sha256(canonical(after)).hexdigest(),"sameDatabaseInode":True,
            "originalEvents":original_events,"rejectedLedger":invalid_ledger,"rejection":refusal,"restartReplayed":True}


def transitions(kit, generation, anchor, root):
    # The alternate Node package is already in the delivered kit. The stock H2 selector limits this path to its pinned patch pair.
    older=root/"prior-node-generation"
    patcher=kit/"platform/greenfield/ops/recovery/node_patch.py"
    old_anchor=invoke(patcher,generation,kit/"toolchain"/ARCHIVE,older,"--expect",anchor)["anchor"]
    result=invoke(generation/"tools/runtime_upgrade_drill.py",older,old_anchor,generation,anchor)
    result["installedNodePatcherSha256"]=digest(patcher)
    result["installedToolSha256"]={name:digest(generation/"tools"/name)
                                    for name in ("runtime_switch.py","runtime_upgrade_drill.py")}
    return result


def invoke(program,*args):
    command=[sys.executable,"-B",str(program),*map(str,args)]
    return json.loads(subprocess.check_output(command))


def upgrade_retention(generation,anchor,root):
    older=root/"prior-node-generation"
    require(older.is_dir(),"alternate installed generation was not staged")
    old_anchor=digest(older/"runtime.json")
    home=root/"upgrade-control"
    switch=generation/"tools/runtime_switch.py"
    invoke(switch,"init",home)
    invoke(switch,"select",home,older,"--expect",old_anchor,"--epoch","0")
    state=home/"state"
    provider=root/"upgrade-provider"
    repository=state/"artifacts.git"
    branch="existing-pre-upgrade-content"
    content=b"retained decision artifact, committed before switching from A to B\n"
    checksum=hashlib.sha256(content).hexdigest()
    expected_oid=hashlib.sha1(b"blob "+str(len(content)).encode()+b"\0"+content).hexdigest()
    def retained_blob():
        ref=subprocess.check_output(["git","-C",repository,"rev-parse","refs/sobol/assets/"+expected_oid],text=True).strip()
        data=subprocess.check_output(["git","-C",repository,"cat-file","blob",ref])
        require(ref==expected_oid and data==content,"content or protection ref differs from the pre-upgrade artifact")
        return hashlib.sha256(data).hexdigest()
    with native(older,state,provider,selection=(home,1,old_anchor)) as org:
        org({"op":"init","branch":branch})
        blob=subprocess.check_output(["git","-C",repository,"hash-object","-w","--stdin"],input=content).decode().strip()
        require(blob==expected_oid,"unexpected Git object name")
        ack=org({"op":"put","branch":branch,"expected":0,"request":"pre-upgrade-decision",
                 "entity":{"key":"decision-with-file","kind":"decision","parent":None,"state":"recorded",
                           "links":[],"refs":[{"kind":"artifact","oid":blob}]}})
        before=org({"op":"replay","branch":branch})
        old_payload=retained_blob()
    db=state/"t3/userdata/statev2.sqlite"
    identity=(db.stat().st_dev,db.stat().st_ino)
    events=sql(db,EVENTS)
    selected=invoke(switch,"select",home,generation,"--expect",anchor,"--epoch","1")
    with native(generation,state,provider,selection=(home,2,anchor)) as org:
        after=org({"op":"replay","branch":branch})
        new_payload=retained_blob()
    require((db.stat().st_dev,db.stat().st_ino)==identity and sql(db,EVENTS)==events and len(events)==1
            and events[0][-1]==ack["digest"],"upgrade changed the database or acknowledged event")
    require(before==after and after["at"]==1 and len(after["entities"])==1 and
            after["entities"][0]["refs"]==[{"kind":"artifact","oid":blob}],"upgrade lost the decision's artifact reference")
    return {"fromGeneration":old_anchor,"toGeneration":selected["anchor"],"epoch":selected["epoch"],
            "acknowledgedDigest":ack["digest"],"eventDigest":events[0][-1],"sameDatabaseInode":True,
            "oldProjectionSha256":hashlib.sha256(canonical(before)).hexdigest(),
            "newProjectionSha256":hashlib.sha256(canonical(after)).hexdigest(),"objectId":blob,
            "referenceAfterUpgrade":after["entities"][0]["refs"][0]["oid"],
            "expectedContentSha256":checksum,"blobBeforeUpgrade":old_payload,"blobAfterUpgrade":new_payload}


def rollback(generation,anchor,root):
    older=root/"prior-node-generation"
    require(older.is_dir(),"alternate installed generation was not staged")
    old_anchor=digest(older/"runtime.json")
    def run(script,*args):
        return invoke(generation/"tools"/script,*args)
    # Exercise an actual second B launch after B has retired and the previous compatible generation has been reselected.
    home=root/"epoch-control"
    run("runtime_switch.py","init",home)
    run("runtime_switch.py","select",home,older,"--expect",old_anchor,"--epoch","0")
    run("runtime_switch.py","select",home,generation,"--expect",anchor,"--epoch","1")
    state=home/"state"
    provider=root/"epoch-provider"
    db=state/"t3/userdata/statev2.sqlite"
    branch="late-write-qualification"
    with native(generation,state,provider,selection=(home,2,anchor)) as org:
        org({"op":"init","branch":branch})
        ack=org({"op":"put","branch":branch,"expected":0,"request":"committed-by-b",
                 "entity":{"key":"written-by-b","kind":"decision","parent":None,"state":"recorded","links":[],"refs":[]}})
        committed=org({"op":"replay","branch":branch})
    prior_events=sql(db,EVENTS)
    identity=db.stat().st_ino
    selected=run("runtime_switch.py","select",home,older,"--expect",old_anchor,"--epoch","2")
    # Re-deliver an actual state-changing selection that was valid under B's
    # old epoch. Both the selection journal and the application database must
    # keep the committed A/epoch-3 state when that late command arrives.
    def epoch_state():
        return {slot.name:digest(slot/"transition.json") for slot in (home/"epochs").iterdir()}
    before_slots=epoch_state()
    program=str(generation/"tools/runtime_switch.py")
    late_select=subprocess.run([sys.executable,"-B",program,"select",str(home),str(generation),
                               "--epoch","2","--expect",anchor],capture_output=True,timeout=120)
    selection_after=run("runtime_switch.py","status",home)
    selection_fence={"exit":late_select.returncode,
                     "reason":"stale installation epoch" if b"stale installation epoch" in late_select.stderr else "unexpected",
                     "stderrSha256":hashlib.sha256(late_select.stderr).hexdigest(),
                     "slotsBefore":before_slots,"slotsAfter":epoch_state(),"selectedEpoch":selection_after["epoch"],
                     "selectedAnchor":selection_after["anchor"],"databaseUnchanged":sql(db,EVENTS)==prior_events}
    cmd=[sys.executable,"-B",program,"serve",str(home),"--epoch","2","--expect",anchor,"--port",str(port())]
    stale=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=20)
    require(stale.returncode==1 and b"service start fenced" in stale.stderr and
            run("runtime_switch.py","status",home)==selected and db.stat().st_ino==identity and sql(db,EVENTS)==prior_events,
            "a retired writer was admitted or changed the retained history")
    with native(older,state,provider,selection=(home,3,old_anchor)) as org:
        require(org({"op":"replay","branch":branch})==committed,"compatible rollback omitted a committed B fact")
        after=org({"op":"put","branch":branch,"expected":1,"request":"writable-after-rollback",
                   "entity":{"key":"written-by-a","kind":"decision","parent":None,"state":"recorded","links":[],"refs":[]}})
    require(len(prior_events)==1 and len(sql(db,EVENTS))==2,"unexpected writes around stale writer")
    return {"lateSelectionWrite":selection_fence,"retiredEpoch":2,"currentEpoch":selected["epoch"],"currentAnchor":selected["anchor"],
                          "attemptedAnchor":anchor,"exit":stale.returncode,"sameDatabaseInode":True,
                          "beforeEventCount":1,"afterRejectedStartEventCount":1,"afterAuthorizedWriteEventCount":2,
                          "committedByB":ack["digest"],"committedByAAfterRollback":after["digest"],
                          "reason":"service start fenced","stderrSha256":hashlib.sha256(stale.stderr).hexdigest()}


def main():
    p=argparse.ArgumentParser()
    for key in ("candidate_tar","prior_tar","work","report"):
        p.add_argument(key,type=Path)
    p.add_argument("--candidate",required=True)
    p.add_argument("--generation",required=True)
    p.add_argument("--subject",required=True)
    p.add_argument("--source",required=True)
    args=p.parse_args()
    root=args.work.resolve()
    root.mkdir()
    prior=root/"prior"
    kit=root/"candidate"
    require(digest(args.prior_tar)==OLD_TAR,"wrong retained prior")
    extract(args.candidate_tar,args.candidate,kit)
    # Both inputs are checked by the independently selected, checksumming offline extractor.
    extract(args.prior_tar,OLD_TAR,prior)
    generation=kit/"generation"
    require(digest(generation/"runtime.json")==args.generation,"installed candidate generation differs")
    report={"format":"sobol.h2-installed-lifecycle.v1","source":args.source,"subject":args.subject,
            "candidateTarSha256":args.candidate,"generation":args.generation,
            "runnerSha256":digest(Path(__file__)),"results":{}}
    for name,run in (("migration",lambda:migration(prior/"generation",generation,root)),
                     ("transitions",lambda:transitions(kit,generation,args.generation,root)),
                     ("upgrade",lambda:upgrade_retention(generation,args.generation,root)),
                     ("rollback",lambda:rollback(generation,args.generation,root))):
        try:
            report["results"][name]={"status":"observed","observation":run()}
        except (ValueError,RuntimeError) as exc:
            # These checks observe production behavior and deliberately raise controlled diagnostics.
            report["results"][name]={"status":"failed","diagnostic":str(exc)[:240]}
        except urllib.error.HTTPError as exc:
            report["results"][name]={"status":"failed","diagnostic":f"installed API returned HTTP {exc.code}"}
        except subprocess.CalledProcessError as exc:
            report["results"][name]={"status":"failed","diagnostic":f"installed operator exited with code {exc.returncode}"}
        except (KeyError,OSError,subprocess.SubprocessError,sqlite3.Error) as exc:
            # Native logs and error bodies can contain ephemeral authenticators.
            report["results"][name]={"status":"incomplete","diagnostic":type(exc).__name__}
    args.report.write_bytes(canonical(report))
    print(json.dumps({k:{n:r[n] for n in ("status","diagnostic") if n in r} for k,r in report["results"].items()}))


if __name__=="__main__": main()
