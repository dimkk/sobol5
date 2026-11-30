#!/usr/bin/env python3
"""Verify a completed offline delivery and optionally publish its engineering assets.

Download the two Actions data artifacts into separate subdirectories of DOWNLOADS:

    gh run download RUN --repo dimkk/sobol5 -D DOWNLOADS \
        -n engineering-runtime-linux-x64 -n engineering-worker-oci-linux-x64

Run this file against those files, a scratch directory with room for both,
the exact candidate commit, and the three independently reviewed SHA-256
digests. The default prints a plan with no remote writes. A subsequent explicit
--publish creates or resumes a prerelease for that commit and run.
"""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile
from urllib.parse import quote

REPO="dimkk/sobol5"
HEX=re.compile(r"[0-9a-f]{64}")
MAX_ASSET=2*(1<<30)
BUNDLE="sobol-engineering-linux-x64.tar.gz"
WORKER="worker.oci.tar"
CONFIRMED="offline-receiver.json"
ASSETS=(BUNDLE,WORKER,"extract_kit.py","README.md",CONFIRMED,"SHA256SUMS")


def need(value,message):
    if not value:
        raise ValueError(message)


def checksum(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):
            h.update(chunk)
    return h.hexdigest()


def gh(*args,data=None,missing=False):
    run=subprocess.run(["gh",*map(str,args)],input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                       env={**os.environ,"GH_PROMPT_DISABLED":"1","GH_PAGER":"cat"})
    if run.returncode:
        if missing and b"HTTP 404" in run.stderr:
            return None
        raise RuntimeError("GitHub command failed: "+run.stderr.decode(errors="replace").strip()[:350])
    return run.stdout


def api(path,body=None,*,method="PATCH",missing=False):
    args=(["--method",method,"--input","-"] if body is not None else [])+["repos/"+REPO+"/"+path]
    result=gh("api",*args,data=json.dumps(body).encode() if body is not None else None,missing=missing)
    return None if result is None else json.loads(result)


def source(commit,path):
    result=api("contents/"+path+"?ref="+commit)
    need(result["type"]=="file" and result["encoding"]=="base64","missing pinned source")
    return base64.b64decode(result["content"])


def operator_intent(path,event,ref,confirm,requested_publish):
    need(not path.is_symlink() and path.is_file() and path.stat().st_size<4096,"missing safe committed request")
    raw=path.read_bytes()
    if event=="workflow_dispatch":
        need(HEX.fullmatch(confirm) and hashlib.sha256(raw).hexdigest()==confirm,
             "manual request does not identify this exact manifest")
    else:
        need(event=="push" and ref=="refs/heads/qualification/preserve-kit","unsupported reservation event")
    def unique(fields):
        result={}
        for field,value in fields:
            need(field not in result,"duplicate intent field")
            result[field]=value
        return result
    data=json.loads(raw,object_pairs_hook=unique)
    need(set(data)=={"format","run","commit","receiver","runtime","oci","intent"} and
         data["format"]=="sobol.engineering-preservation-request.v1" and
         data["intent"] in ("verify","publish-engineering-prerelease") and type(data["run"]) is int and data["run"]>0 and
         isinstance(data["commit"],str) and re.fullmatch(r"[a-f0-9]{40}",data["commit"]) and
         all(isinstance(data[k],str) and HEX.fullmatch(data[k]) for k in ("receiver","runtime","oci")),
         "unexpected or incomplete engineering preservation request")
    data["publish"]=(data["intent"]=="publish-engineering-prerelease" and
                     (event=="push" or requested_publish=="true"))
    need(not data["publish"] or ref=="refs/heads/qualification/preserve-kit",
         "publication needs the explicit preservation branch")
    return data


def receiver(run_id,commit,expected):
    record=api("actions/runs/"+str(run_id))
    need(record["head_sha"]==commit and record["repository"]["full_name"]==REPO and
         record["head_repository"]["full_name"]==REPO and record["path"]==".github/workflows/candidate.yml" and
         record["status"]=="completed","unexpected or unfinished source workflow")
    jobs=api(f"actions/runs/{run_id}/jobs?per_page=100")["jobs"]
    accepted=[j for j in jobs if j["name"]=="independent-offline-install" and j["conclusion"]=="success"]
    need(len(accepted)==1,"fresh-host receiver has not passed")
    items=api(f"actions/runs/{run_id}/artifacts?per_page=100")["artifacts"]
    result=[a for a in items if a["name"]=="engineering-second-linux-host-verdict" and not a["expired"]]
    need(len(result)==1,"missing independent receiver artifact")
    art=result[0]
    raw=gh("api",f"repos/{REPO}/actions/artifacts/{art['id']}/zip")
    need(len(raw)==art["size_in_bytes"] and hashlib.sha256(raw).hexdigest()==art["digest"].removeprefix("sha256:"),
         "receiver ZIP differs from Actions")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        need(archive.namelist()==[CONFIRMED] and archive.getinfo(CONFIRMED).file_size <= 1<<20,
             "unexpected receiver artifact content")
        receipt=archive.read(CONFIRMED)
    need(hashlib.sha256(receipt).hexdigest()==expected,"receiver receipt differs from operator review")
    return json.loads(receipt),receipt,accepted[0]["html_url"]


def receipt_subject(receipt,expected_runtime,expected_oci):
    check=receipt["health"]
    healthy=check["health"]
    need(receipt["format"]=="sobol.second-linux-host-install.v1" and receipt["verdict"]=="pass" and
         receipt["checkoutBuilt"] is False and receipt["independentRootlessChromiumDom"] is True and
         healthy["t3Authenticated"] is True and healthy["newNativeFactRetained"] is True and
         healthy["modelAttempts"]==0 and healthy["openCodeServerInfo"]=="2.4.3" and
         check["anchor"]==receipt["runtime"]["generation"],"incomplete second-host runtime proof")
    need(receipt["runtime"]["tarSha256"]==expected_runtime and receipt["worker"]["archiveSha256"]==expected_oci and
         all(type(receipt[k]) is int and 0<receipt[k]<MAX_ASSET for k in ("runtimeTarBytes","ociTarBytes")),
         "operator subject differs from measured receiver bytes")


def verify_inputs(receipt,runtime,worker,expected_runtime,expected_oci):
    receipt_subject(receipt,expected_runtime,expected_oci)
    runtime_bytes,oci_bytes=receipt["runtimeTarBytes"],receipt["ociTarBytes"]
    for path,wanted,measured,count in ((runtime,expected_runtime,receipt["runtime"]["tarSha256"],runtime_bytes),
                                        (worker,expected_oci,receipt["worker"]["archiveSha256"],oci_bytes)):
        shape=path.lstat()
        need(stat.S_ISREG(shape.st_mode) and 0<count==shape.st_size<MAX_ASSET and wanted==measured and
             checksum(path)==wanted,"asset size or SHA differs from independent receiver")


def prepare(run_id,commit,receiver_sha,runtime_sha,oci_sha,downloads,staging):
    need(run_id>0 and re.fullmatch(r"[0-9a-f]{40}",commit) and all(HEX.fullmatch(d) for d in
         (receiver_sha,runtime_sha,oci_sha)),"invalid external identifiers")
    rec,raw,job=receiver(run_id,commit,receiver_sha)
    runtime=downloads/"engineering-runtime-linux-x64"
    oci=downloads/"engineering-worker-oci-linux-x64"
    staging.mkdir(mode=0o700)
    for name,path in ((BUNDLE,runtime/BUNDLE),(WORKER,oci/WORKER),("extract_kit.py",runtime/"extract_kit.py"),
                      ("README.md",runtime/"README.md")):
        shape=path.lstat()
        need(stat.S_ISREG(shape.st_mode) and 0<shape.st_size<MAX_ASSET,"unsupported or oversized input file")
        shutil.copyfile(path,staging/name)
    verify_inputs(rec,staging/BUNDLE,staging/WORKER,runtime_sha,oci_sha)
    for name,pin in (("extract_kit.py","offline_bundle.py"),("README.md","OFFLINE-KIT.md")):
        need((staging/name).read_bytes()==source(commit,"platform/greenfield/ops/recovery/"+pin),
             "operator file differs from exact published source")
    (staging/CONFIRMED).write_bytes(raw)
    sums="".join(f"{checksum(staging/name)}  {name}\n" for name in ASSETS if name!="SHA256SUMS")
    (staging/"SHA256SUMS").write_text(sums)
    tag=f"engineering-offline-{run_id}-{commit[:12]}"
    notes=(f"Engineering offline installation for Linux x86-64.\n\nVerified source commit `{commit}`. "
           f"The independent receiving host verified both archives and started T3, OpenCode and Chromium.\n\n"
           f"Runtime `{runtime_sha}` ({rec['runtimeTarBytes']} bytes). "
           f"Worker OCI `{oci_sha}` ({rec['ociTarBytes']} bytes).\n\n"
           f"Operator-reviewed receiver receipt `{receiver_sha}`.\n\nIndependent run: {job}\n\n"
           "Use the supplied instructions and SHA256SUMS for this engineering profile.")
    result={"format":"sobol.engineering-prerelease.v1","repository":REPO,"target":commit,"tag":tag,
            "prerelease":True,"makeLatest":False,"receiverJob":job,"assets":{
                n:{"bytes":(staging/n).stat().st_size,"sha256":checksum(staging/n)} for n in ASSETS}}
    return result,notes


def ensure_uploaded(release,plan,staging,*,upload):
    remote={}
    for asset in release["assets"]:
        name=asset["name"]
        need(name in ASSETS and name not in remote,"unexpected or duplicate release asset; inspect existing draft")
        remote[name]=asset
    for name in ASSETS:
        expected=plan["assets"][name]
        if name in remote:
            asset=remote[name]
            need(asset["state"]=="uploaded" and asset["size"]==expected["bytes"] and
                 asset.get("digest")=="sha256:"+expected["sha256"],"existing release asset differs")
        else:
            need(upload,"one or more engineering assets are absent")
            # A draft can have no public tag. Use the REST upload endpoint of
            # the exact checked release ID, including when resuming partial assets.
            release_id=release["id"]
            need(type(release_id) is int and release_id>0,"unexpected release identifier")
            endpoint=f"https://uploads.github.com/repos/{REPO}/releases/{release_id}/assets"
            need(release["upload_url"]==endpoint+"{?name,label}","unexpected release asset endpoint")
            response=json.loads(gh("api","--method","POST",endpoint+"?name="+quote(name,safe=""),
                                   "--header","Content-Type: application/octet-stream","--input",staging/name))
            need(response["name"]==name and response["state"]=="uploaded" and response["size"]==expected["bytes"] and
                 response.get("digest")=="sha256:"+expected["sha256"],"GitHub acknowledged different asset bytes")


def publish(plan,notes,staging):
    tag,commit=plan["tag"],plan["target"]
    previous_tag=api("git/ref/tags/"+tag,missing=True)
    need(previous_tag is None or (previous_tag["object"]["type"]=="commit" and previous_tag["object"]["sha"]==commit),
         "engineering tag already denotes different contents")
    # A draft can have no published tag yet. Resolve account-visible drafts
    # explicitly so a lost response or interrupted upload never creates another.
    def find_release():
        page_no=1
        found=[]
        while True:
            page=api(f"releases?per_page=100&page={page_no}")
            found.extend(r for r in page if r["tag_name"]==tag)
            if len(page)<100:
                break
            page_no+=1
        need(len(found)<=1,"duplicate release tags; inspect existing drafts")
        return found[0] if found else None
    release=find_release()
    if release is None:
        release=api("releases",{"tag_name":tag,"target_commitish":commit,"draft":True,"prerelease":True,
                    "make_latest":"false","name":"Engineering offline kit "+commit[:12],"body":notes},method="POST")
        # GitHub's paginated release list can lag draft creation. The POST
        # response identifies the durable object; further reads address that ID.
        created_id=release["id"]
        need(type(created_id) is int and created_id>0,"missing created draft identity")
        release=api("releases/"+str(created_id))
        need(release["id"]==created_id,"draft identity changed")
    need(release and release["tag_name"]==tag and release["target_commitish"]==commit and
         release["prerelease"] is True and release["body"]==notes,"release subject or status differs")
    ensure_uploaded(release,plan,staging,upload=release["draft"])
    release=api("releases/"+str(release["id"]))
    ensure_uploaded(release,plan,staging,upload=False)
    if release["draft"]:
        release=api("releases/"+str(release["id"]),{"draft":False,"prerelease":True,"make_latest":"false"})
    need(not release["draft"] and release["prerelease"] and release["tag_name"]==tag,"unexpected published release")
    ensure_uploaded(release,plan,staging,upload=False)
    latest=api("releases/latest",missing=True)
    need(not latest or latest["id"]!=release["id"],"engineering prerelease unexpectedly selected as latest")
    return release["html_url"]


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__,epilog="Download both named engineering Actions artifacts into separate subdirectories of DOWNLOADS. Default is verification without remote writes.")
    parser.add_argument("downloads",type=Path)
    parser.add_argument("--run",required=True,type=int)
    parser.add_argument("--commit",required=True)
    parser.add_argument("--receiver-sha256",required=True)
    parser.add_argument("--runtime-sha256",required=True)
    parser.add_argument("--oci-sha256",required=True)
    parser.add_argument("--scratch",required=True,type=Path,help="private filesystem with room for both transport files")
    parser.add_argument("--publish",action="store_true",help="explicitly upload and publish this verified engineering prerelease")
    args=parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(dir=args.scratch,prefix="sobol-engineering-release-") as tmp:
            stage=Path(tmp)/"frozen"
            plan,notes=prepare(args.run,args.commit,args.receiver_sha256,args.runtime_sha256,args.oci_sha256,args.downloads,stage)
            if args.publish:
                plan["publishedUrl"]=publish(plan,notes,stage)
            print(json.dumps(plan,sort_keys=True,indent=2))
    except (RuntimeError,ValueError,KeyError,TypeError,OSError,zipfile.BadZipFile) as exc:
        parser.exit(2,f"Engineering prerelease stopped: {exc}\n")
