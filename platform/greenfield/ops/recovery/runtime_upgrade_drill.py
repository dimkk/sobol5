#!/usr/bin/env python3
"""Exercise two real Node patch releases against one isolated native T3 history."""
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
import urllib.parse
import urllib.request

sys.dont_write_bytecode = True

from recovery import canonical, closed_database, digest, require, restore, retain
from runtime_health import port, read_when_ready, stop
import runtime_switch


def failed_schema_trial(database, lock, store, artifacts, oid, payload, branch, expected_versions):
    """Inject a partially committed migration into a disposable copy of a retained native database."""
    record = retain(database, lock, store)
    anchor = record["anchor"]
    kit = store / anchor
    shadow = store / "migration-trial.sqlite"
    shutil.copyfile(kit / "statev2.sqlite", shadow)
    with contextlib.closing(sqlite3.connect(shadow)) as trial:
        trial.execute("ALTER TABLE sobol_org_events RENAME TO rejected_events")
        trial.commit()
        try:
            trial.execute("SELECT rev FROM sobol_org_events").fetchall()
        except sqlite3.OperationalError as error:
            require("no such table" in str(error), "unexpected migration failure")
        else:
            raise ValueError("injected state migration unexpectedly passed")
    quarantine = store / "recovered"
    restore(kit, anchor, quarantine)
    image = quarantine / "statev2.sqlite"
    require(digest(image) == digest(kit / "statev2.sqlite") != digest(shadow), "wrong restored database image")
    with closed_database(image) as restored:
        events = restored.execute(
            "SELECT e.rev,e.kind,e.subject,e.value,v.body FROM sobol_org_events e "
            "LEFT JOIN sobol_org_versions v ON e.value=v.digest WHERE e.branch=? ORDER BY e.rev",
            (branch,)).fetchall()
        require(len(events) == len(expected_versions) == 2, "failure recovery changed the event count")
        for revision, (event, expected) in enumerate(zip(events, expected_versions), start=1):
            number, kind, subject, version, body = event
            require(number == revision and kind == "put" and subject == expected["key"] and
                    version == expected["digest"] and hashlib.sha256(body.encode()).hexdigest() == version and
                    json.loads(body) == expected["entity"], "recovered native fact differs from acknowledged work")
    pinned = subprocess.check_output(["git","-C",artifacts,"rev-parse","refs/sobol/assets/" + oid], text=True).strip()
    require(pinned == oid and subprocess.check_output(["git","-C",artifacts,"cat-file","blob",oid]) == payload,
            "referenced artifact missing after failed migration")
    return {"failure":"missing native event table after committed rename", "activated":False,
            "retainedManifestSha256":anchor, "recoveredDatabaseSha256":digest(image),
            "rejectedDatabaseSha256":digest(shadow), "restoredRevisions":[1,2],
            "restoredVersions":[item["digest"] for item in expected_versions],
            "gitArtifact":oid, "artifactSha256":hashlib.sha256(payload).hexdigest()}


def drill(a, anchor_a, b, anchor_b, *, select_target=None):
    a, b = a.resolve(strict=True), b.resolve(strict=True)
    steps = []
    with tempfile.TemporaryDirectory(prefix="sobol-upgrade-") as tmp:
        home = Path(tmp) / "install"
        runtime_switch.init(home)
        dbfile = home / "state/t3/userdata/statev2.sqlite"
        versions = []
        expected_versions = []
        schema_trial = None
        artifacts = home / "state/artifacts.git"
        payload = b"offline engineering artifact at generation B\n"
        oid = None
        for index, (generation, anchor, other, next_anchor) in enumerate(((a,anchor_a,b,anchor_b),
                                                                           (b,anchor_b,a,anchor_a),
                                                                           (a,anchor_a,b,anchor_b))):
            select = select_target if index == 1 and select_target else runtime_switch.select
            current = select(home,generation,anchor,index)
            listen = port()
            secret = secrets.token_hex(32)
            with contextlib.ExitStack() as stack:
                bootstrap = stack.enter_context(tempfile.TemporaryFile())
                bootstrap.write(canonical({"mode":"desktop","host":"127.0.0.1","port":listen,
                    "t3Home":str(home / "state/t3"),"noBrowser":True,"tailscaleServeEnabled":False,
                    "tailscaleServePort":443,"desktopBootstrapToken":secret,"shellEnvironmentPrepared":True}))
                bootstrap.seek(0)
                log = stack.enter_context(tempfile.TemporaryFile())
                proc = subprocess.Popen([sys.executable,"-B",Path(__file__).with_name("runtime_switch.py"),
                    "serve",home,"--epoch",str(current["epoch"]),"--expect",anchor,"--port",str(listen),
                    "--bootstrap-fd",str(bootstrap.fileno())], stdout=log, stderr=log,
                    start_new_session=True,pass_fds=(bootstrap.fileno(),))
                stack.callback(stop,proc)
                url = f"http://127.0.0.1:{listen}"
                form = urllib.parse.urlencode({"grant_type":"urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token_type":"urn:t3:params:oauth:token-type:environment-bootstrap",
                    "requested_token_type":"urn:ietf:params:oauth:token-type:access_token","subject_token":secret}).encode()
                token = read_when_ready(proc,urllib.request.Request(url+"/oauth/token",data=form),log)["access_token"]
                executable = Path(f"/proc/{proc.pid}/exe").resolve(strict=True)
                require(executable.samefile(generation / "bin/node"), "T3 process did not execute this generation's Node")
                binary = digest(executable)
                version = subprocess.check_output([executable,"--version"],text=True).strip()
                versions.append(version)
                try:
                    runtime_switch.select(home,other,next_anchor,index+1)
                except BlockingIOError:
                    pass
                else:
                    raise ValueError("live T3 did not fence generation replacement")
                def organization(command):
                    req = urllib.request.Request(url+"/api/sobol/v1/organization",data=json.dumps(command).encode(),
                        headers={"Content-Type":"application/json","Authorization":"Bearer "+token})
                    safe = command["op"] == "view" or (command["op"] == "put" and
                            isinstance(command.get("request"), str) and type(command.get("expected")) is int)
                    return read_when_ready(proc,req,log,replayable=safe)
                branch = "offline-generation-history"
                if index == 0:
                    organization({"op":"init","branch":branch})
                    identity = (dbfile.stat().st_dev, dbfile.stat().st_ino)
                require(identity == (dbfile.stat().st_dev,dbfile.stat().st_ino),"service database was replaced")
                before = organization({"op":"view","branch":branch})
                prior = [f"accepted-{i}" for i in range(index)]
                require(before["at"] == index and sorted(x["key"] for x in before["entities"]) == prior,
                        "earlier native fact missing after generation change")
                refs = []
                if index == 1:
                    oid = subprocess.check_output(["git","-C",artifacts,"hash-object","-w","--stdin"],input=payload).decode().strip()
                    refs = [{"kind":"artifact","oid":oid}]
                key = f"accepted-{index}"
                entity = {"key":key,"kind":"decision","parent":None,"state":"recorded","refs":refs,"links":[]}
                ack = organization({"op":"put","branch":branch,"request":key,"expected":index,"entity":entity})
                expected = {**entity, "origin":ack["id"]}
                expected_sha = hashlib.sha256(json.dumps(expected,sort_keys=True,separators=(",",":")).encode()).hexdigest()
                require(ack["digest"] == expected_sha, "T3 acknowledged a different entity than requested")
                expected_versions.append({"key":key,"digest":expected_sha,"entity":expected})
                after = organization({"op":"view","branch":branch})
                require(after["at"] == index+1 and sorted(x["key"] for x in after["entities"]) == prior + [key],
                        "native history failed to advance")
                expected_projection = [
                    {**item["entity"],"id":item["entity"]["origin"],"parentId":None} for item in expected_versions]
                require(sorted(after["entities"],key=lambda item:item["key"]) == expected_projection,
                        "replayed entity differs from the frozen accepted decision")
                if index == 1:
                    schema_trial = failed_schema_trial(dbfile, generation / "components/evidence/candidate.lock.json",
                        Path(tmp) / "retained",artifacts,oid,payload,branch,expected_versions)
                    require(organization({"op":"replay","branch":branch}) == after,
                            "active writer changed after failed shadow migration")
                if index == 2:
                    recovered = next(item for item in after["entities"] if item["key"] == "accepted-1")
                    require(recovered["refs"] == [{"kind":"artifact","oid":oid}], "binary rollback lost the artifact")
                steps.append({"epoch":current["epoch"],"generation":anchor,"nodeVersion":version,"nodeSha256":binary,
                              "revisionBefore":index,"revisionAfter":after["at"],"liveSwitchFenced":True})
        require(versions == ["v26.13.0","v26.13.1","v26.13.0"] and
                steps[0]["nodeSha256"] == steps[2]["nodeSha256"] != steps[1]["nodeSha256"] and anchor_a != anchor_b,
                "upgrade drill requires physically distinct locked Node releases")
    return {"verdict":"pass","changed":"node-linux-x64 patch","sameQualifiedNativeTrees":True,
            "sameDatabaseInode":True,"modelCalls":0,"failedSchemaTrial":schema_trial,"steps":steps}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("older",type=Path)
    p.add_argument("older_anchor")
    p.add_argument("newer",type=Path)
    p.add_argument("newer_anchor")
    args = p.parse_args()
    try:
        result = drill(args.older,args.older_anchor,args.newer,args.newer_anchor)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        p.exit(1,f"Native upgrade rehearsal stopped: {exc}\n")
    print(json.dumps(result,sort_keys=True))
