#!/usr/bin/env python3
"""Capture the public Office of the installed release, with an independent browser and socket witness."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

HERE=Path(__file__).resolve().parent
Q=HERE.parent
sys.path.insert(0,str(Q))
from installed import launch


def sha_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def listener(kit, origin):
    port=urlsplit(origin).port
    inodes=set()
    for line in Path("/proc/net/tcp").read_text().splitlines()[1:]:
        fields=line.split()
        if fields[1].upper()==f"0100007F:{port:04X}" and fields[3]=="0A":
            inodes.add("socket:["+fields[9]+"]")
    if len(inodes)!=1:raise RuntimeError("Expected exactly one listening native Office socket")
    owners=[]
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():continue
        try:
            fds=list((proc/"fd").iterdir())
            if not any(os.readlink(fd) in inodes for fd in fds):continue
            argv=[os.fsdecode(p) for p in (proc/"cmdline").read_bytes().split(b"\0") if p]
            exe=(proc/"exe").resolve(strict=True)
        except (PermissionError,FileNotFoundError,ProcessLookupError):continue
        if len(argv)<3 or exe!=(kit/"generation/bin/node").resolve() or not Path(argv[1]).is_relative_to(kit/"generation/components") or argv[2]!="serve":
            raise RuntimeError("An unexpected process owns the Office socket")
        owners.append({"pid":int(proc.name),"nodeSha256":sha_file(exe),"entry":str(Path(argv[1]).relative_to(kit/"generation")),
                       "entrySha256":sha_file(Path(argv[1])),"command":"serve","provider":"installed T3"})
    if len(owners)!=1:raise RuntimeError("Missing unique installed T3 service")
    return {"origin":origin,"address":"127.0.0.1","port":port,"owners":owners}


def run(a):
    kit=a.kit.resolve()
    runtime_sha=sha_file(a.archive)
    if runtime_sha!=a.runtime_sha256:raise ValueError("Runtime archive differs")
    out=a.output.resolve();out.mkdir()
    targets=("OFFICE_ACCEPTANCE.md","installed.py","installed_office.mjs","office_browser_profile.mjs","independent/office_primary.mjs",
             "independent/office_trace.py","independent/installed_office_primary.py")
    meta={"runtimeSha256":runtime_sha,"generation":a.generation,"source":a.source,"verifier":a.verifier,"seed":4387,
          "chromiumSha256":sha_file(a.chromium),"playwright":json.loads((a.playwright_root/"node_modules/playwright/package.json").read_text())["version"],
          "verifierFiles":{name:sha_file(Q/name) for name in targets}}
    with launch(kit,a.generation,False) as (origin,secret,session,mcp,db,restart,turn,count,witness):
        meta["listenerBefore"]=listener(kit,origin)
        import sqlite3
        def counts():
            with sqlite3.connect("file:"+str(db)+"?mode=ro",uri=True) as sql:
                return {name:sql.execute("SELECT count(*) FROM "+name).fetchone()[0] for name in
                    ("sobol_control_branches","orchestration_v2_projection_runs","orchestration_v2_projection_provider_turns")}
        meta["before"]=counts()
        if any(meta["before"].values()):raise ValueError("Receiver did not start with a fresh installation")
        command=[kit/"generation/bin/node",Q/"installed_office.mjs",a.playwright_root,a.chromium,out/"launch.png"]
        invoke=subprocess.run(command,input=json.dumps({"origin":origin,"bootstrap":secret,"primaryOffice":True})+"\n",
                              capture_output=True,text=True,timeout=220)
        for line in invoke.stderr.splitlines():
            if line.startswith("case diagnostic OF-"):print(line[:260],file=sys.stderr)
        meta["browserExit"]=invoke.returncode
        if invoke.returncode or '{"primaryOffice":true}' not in invoke.stdout:
            details=[line for line in invoke.stderr.splitlines() if line.startswith("Error: Raw browser trace ")]
            raise RuntimeError("Installed browser failed: "+invoke.stdout[-150:]+str(details[:1]))
        meta["listenerAfter"]=listener(kit,origin);meta["after"]=counts()
    members={p.name:sha_file(p) for p in sorted(out.iterdir()) if p.is_file()}
    index={"format":"sobol.h2-installed-office-primary.v1","subject":meta,"files":members}
    result=out/"index.json"
    result.write_text(json.dumps(index,sort_keys=True,separators=(",",":"))+"\n")
    print(sha_file(result))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("kit","archive","chromium","playwright-root","output"):p.add_argument("--"+name,type=Path,required=True)
    for name in ("runtime-sha256","generation","source","verifier"):p.add_argument("--"+name,required=True)
    run(p.parse_args())
