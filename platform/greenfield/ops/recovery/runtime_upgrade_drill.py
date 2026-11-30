#!/usr/bin/env python3
"""Exercise two real Node patch releases against one isolated native T3 history."""
import argparse
import contextlib
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

sys.dont_write_bytecode = True

from recovery import canonical, digest, require
from runtime_health import port, read_when_ready, stop
import runtime_switch


def drill(a, anchor_a, b, anchor_b):
    a, b = a.resolve(strict=True), b.resolve(strict=True)
    steps = []
    with tempfile.TemporaryDirectory(prefix="sobol-upgrade-") as tmp:
        home = Path(tmp) / "install"
        runtime_switch.init(home)
        dbfile = home / "state/t3/userdata/statev2.sqlite"
        versions = []
        for index, (generation, anchor, other, next_anchor) in enumerate(((a,anchor_a,b,anchor_b),
                                                                           (b,anchor_b,a,anchor_a),
                                                                           (a,anchor_a,b,anchor_b))):
            current = runtime_switch.select(home,generation,anchor,index)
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
                    return read_when_ready(proc,req,log)
                branch = "offline-generation-history"
                if index == 0:
                    organization({"op":"init","branch":branch})
                    identity = (dbfile.stat().st_dev, dbfile.stat().st_ino)
                require(identity == (dbfile.stat().st_dev,dbfile.stat().st_ino),"service database was replaced")
                before = organization({"op":"view","branch":branch})
                prior = [f"accepted-{i}" for i in range(index)]
                require(before["at"] == index and sorted(x["key"] for x in before["entities"]) == prior,
                        "earlier native fact missing after generation change")
                key = f"accepted-{index}"
                organization({"op":"put","branch":branch,"request":key,"expected":index,
                     "entity":{"key":key,"kind":"decision","parent":None,"state":"recorded"}})
                after = organization({"op":"view","branch":branch})
                require(after["at"] == index+1 and sorted(x["key"] for x in after["entities"]) == prior + [key],
                        "native history failed to advance")
                steps.append({"epoch":current["epoch"],"generation":anchor,"nodeVersion":version,"nodeSha256":binary,
                              "revisionBefore":index,"revisionAfter":after["at"],"liveSwitchFenced":True})
        require(versions == ["v26.13.0","v26.13.1","v26.13.0"] and
                steps[0]["nodeSha256"] == steps[2]["nodeSha256"] != steps[1]["nodeSha256"] and anchor_a != anchor_b,
                "upgrade drill requires physically distinct locked Node releases")
    return {"verdict":"pass","changed":"node-linux-x64 patch","sameQualifiedNativeTrees":True,
            "sameDatabaseInode":True,"modelCalls":0,"steps":steps}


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
