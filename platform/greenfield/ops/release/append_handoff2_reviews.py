#!/usr/bin/env python3
"""Reassess an immutable Handoff 2 dossier using original detached, single-criterion reviews.

The pinned input JSON supplies source, subject, originRun, base and reviews. Each entry
identifies an approved issuer by run, attempt, verifierSource, branch, workflow,
workflowSha256, job, jobName, signStep, uploadStep, artifact, artifactName, zipBytes and zipSha256.
The base includes manifest, assessment and trust. Each review includes criterion,
review, trust, and receipt. The caller downloads original ZIPs as <artifact-id>.zip.
Use the normal candidate checkout as --stock. The resulting directory contains no raw
observations. Reapplying a later selection starts from the same immutable base.
"""
import argparse
import base64
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

REPO = "dimkk/sobol5"
REPO_ID = 1477518656
CASES = {"LIFE-05","E2E-01"}
CELLS = {("INV-06","external"),("INV-07","external"),("INV-10","external"),("INV-11","positive")}
HEX = re.compile(r"[0-9a-f]{64}")
SHA1 = re.compile(r"[0-9a-f]{40}")


def need(ok,message):
    if not ok:
        raise ValueError(message)


def canonical(o):
    return json.dumps(o,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()


def filehash(f):
    with f.open("rb") as h:
        return hashlib.file_digest(h,"sha256").hexdigest()


def read(f):
    need(f.is_file() and not f.is_symlink(),"missing regular input")
    return json.loads(f.read_bytes())


def pinned(f,h):
    need(isinstance(h,str) and HEX.fullmatch(h) and filehash(f)==h,"input digest mismatch")
    return read(f)


def put(f,o):
    f.write_bytes(canonical(o))
    return filehash(f)


def gh(route,*,raw=False):
    cmd=["gh","api","--hostname","github.com"]
    if raw:
        cmd.append("--allow-escape-sequences")
    out=subprocess.check_output([*cmd,"repos/"+REPO+"/"+route],timeout=120)
    return out if raw else json.loads(out)


def valid_plan(plan,source,run):
    need(set(plan) in ({"format","source","subject","originRun","base","reviews"},
                        {"format","source","subject","originRun","base","reviews","previousIndexSha256"}),"unexpected plan fields")
    if "previousIndexSha256" in plan:
        need(isinstance(plan["previousIndexSha256"],str) and HEX.fullmatch(plan["previousIndexSha256"]),"invalid previous index")
    need(plan["format"]=="sobol.h2.review-addendum-inputs.v1" and isinstance(source,str) and SHA1.fullmatch(source)
         and plan["source"]==source and type(run) is int and run>0 and plan["originRun"]==run
         and isinstance(plan["subject"],str) and HEX.fullmatch(plan["subject"]),"different assigned candidate source, run or subject")
    base=plan["base"];entries=plan["reviews"]
    need(base["run"]==run and base["verifierSource"]==source and base["jobName"]=="handoff2-release-assessment"
         and base["workflow"]==".github/workflows/candidate.yml" and base["artifactName"]=="h2-release-assessment",
         "different original normal assessment issuer")
    need(isinstance(entries,list) and 1<=len(entries)<=2,"one or two new scopes are required")
    claims=[x["criterion"] for x in entries]
    need(len(set(claims))==len(claims) and set(claims)<=CASES,"duplicate or unassigned criterion")
    all_inputs=[base,*entries]
    need(len({x["artifact"] for x in all_inputs})==len(all_inputs) and len({(x["run"],x["job"]) for x in all_inputs})==len(all_inputs),
         "one issuer package or job replayed as multiple authorities")
    for x in all_inputs:
        common={"run","attempt","verifierSource","branch","workflow","workflowSha256","job","jobName","signStep","uploadStep","artifact","artifactName","zipBytes","zipSha256"}
        need(set(x)==common|({"manifest","assessment","trust"} if x is base else {"criterion","review","trust","receipt"}),"unexpected issuer fields")
        need(all(type(x[k]) is int and x[k]>0 for k in ("run","attempt","job","artifact","zipBytes")) and SHA1.fullmatch(x["verifierSource"])
             and re.fullmatch(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml",x["workflow"])
             and all(isinstance(x[k],str) and x[k] for k in ("branch","jobName","signStep","uploadStep","artifactName"))
             and all(isinstance(x[k],str) and HEX.fullmatch(x[k]) for k in
                     (("zipSha256","workflowSha256","manifest","assessment","trust") if x is base else
                      ("zipSha256","workflowSha256","review","trust","receipt"))),"invalid issuer or external digest")


def authenticate(x,*,is_base):
    prefix="actions/runs/"+str(x["run"])
    endpoint=prefix+"/attempts/"+str(x["attempt"])
    run=gh(endpoint)
    need(run["id"]==x["run"] and run["run_attempt"]==x["attempt"] and run["head_sha"]==x["verifierSource"]
         and run["head_branch"]==x["branch"] and run["path"]==x["workflow"] and run["repository"]["full_name"]==REPO
         and run["repository"]["id"]==run["head_repository"]["id"]==REPO_ID,"unexpected issuer repository, run or workflow")
    if is_base:
        need(run["event"]=="push" and run["head_branch"]=="qualification/offline-bundle","original is outside the normal qualification flow")
    definition=gh("contents/"+x["workflow"]+"?ref="+x["verifierSource"])
    need(definition["encoding"]=="base64" and hashlib.sha256(base64.b64decode(definition["content"])).hexdigest()==x["workflowSha256"],
         "issuer workflow code differs from the approved immutable version")
    job=gh("actions/jobs/"+str(x["job"]))
    need(job["id"]==x["job"] and job["name"]==x["jobName"] and job["run_id"]==run["id"] and job["run_attempt"]==run["run_attempt"]
         and job["head_sha"]==run["head_sha"] and job["status"]=="completed"
         and job["conclusion"] in (("failure","success") if is_base else ("success",)),"invalid or incomplete issuer job")
    def step(name):
        matches=[s for s in job["steps"] if s["name"]==name]
        need(len(matches)==1 and matches[0]["status"]=="completed" and matches[0]["conclusion"]=="success","issuer step did not succeed")
        return matches[0]
    sign_step,upload_step=step(x["signStep"]),step(x["uploadStep"])
    artifact=gh("actions/artifacts/"+str(x["artifact"]));owner=artifact["workflow_run"]
    need(artifact["id"]==x["artifact"] and artifact["name"]==x["artifactName"] and artifact["size_in_bytes"]==x["zipBytes"]
         and artifact["digest"]=="sha256:"+x["zipSha256"] and not artifact["expired"] and owner["id"]==run["id"]
         and owner["head_sha"]==run["head_sha"] and owner["repository_id"]==owner["head_repository_id"]==REPO_ID,"unexpected original artifact")
    log=gh("actions/jobs/"+str(job["id"])+"/logs",raw=True).decode("utf-8-sig")
    from datetime import datetime,timedelta
    instant=lambda v:datetime.fromisoformat(v.replace("Z","+00:00"))
    first,last=instant(sign_step["started_at"]),instant(sign_step["completed_at"])+timedelta(seconds=1)
    ustart,uend=instant(upload_step["started_at"]),instant(upload_step["completed_at"])+timedelta(seconds=1)
    need(ustart<=instant(artifact["created_at"])<uend,"original archive was created outside its own upload step")
    records=[];uploads=[]
    for line in log.splitlines():
        stamp,sep,body=line.partition(" ")
        if not sep or re.fullmatch(r"\d{4}-\d\d-\d\dT[0-9:.]+Z",stamp) is None:
            continue
        if body=="Artifact "+x["artifactName"]+".zip successfully finalized. Artifact ID "+str(artifact["id"]):
            uploads.append(stamp)
        if not body.startswith("{") or not first<=instant(stamp)<last:
            continue
        try:
            row=json.loads(body)
        except ValueError:
            continue
        if isinstance(row,dict) and ((is_base and row.get("format")=="sobol.release-assessment/v1")
                                or (not is_base and {"review","trust"}<=row.keys())):
            records.append(row)
    need(len(records)==1 and len(uploads)==1 and ustart<=instant(uploads[0])<uend,"missing, repeated or unrelated issuer stdout or upload")
    primary=records[0]
    if is_base:
        need(hashlib.sha256(canonical(primary)).hexdigest()==x["assessment"] and primary["manifest"]==x["manifest"]
             and primary["trust"]==x["trust"],"normal assessment stdout differs from its pinned output")
    else:
        need(primary["review"]==x["review"] and primary["trust"]==x["trust"] and
             ("receipt" not in primary or primary["receipt"]==x["receipt"]) and
             ("criterion" not in primary or primary["criterion"]==x["criterion"]),"detached issuer outputs differ")
    return primary


def extract_zip(x,downloads,target,*,is_base):
    f=downloads/(str(x["artifact"])+".zip")
    need(f.is_file() and not f.is_symlink() and f.stat().st_size==x["zipBytes"] and filehash(f)==x["zipSha256"],
         "downloaded original ZIP differs from trusted Actions metadata")
    with zipfile.ZipFile(f) as z:
        names=[Path(n) for n in z.namelist()]
        need(len(names)==len(set(names)) and all(not n.is_absolute() and ".." not in n.parts for n in names)
             and all(not stat.S_ISLNK(h.external_attr>>16) for h in z.infolist()),"ambiguous or unsafe original ZIP")
        if is_base:
            need(z.namelist()==["h2-release-assessed.tar"],"unexpected normal assessed archive")
            with z.open("h2-release-assessed.tar") as stream,tarfile.open(fileobj=stream,mode="r|*") as t:
                seen=set()
                for member in t:
                    n=Path(member.name)
                    need(n not in seen and not n.is_absolute() and ".." not in n.parts and (member.isdir() or member.isfile()),"unsafe old dossier")
                    seen.add(n);t.extract(member,target,filter="data")
        else:
            z.extractall(target)
    return target


def check_transition(old,new,additions):
    expected={**old["verified"],**{k:{"receipt":v["receipt"],"outcome":v["outcome"]} for k,v in additions.items()}}
    need(set(additions)<=set(old["missing"]) and new["verified"]==expected and set(new["missing"])==set(old["missing"])-set(additions)
         and all(old[k]==new[k] for k in ("subject","profile","registry","required")) and new["required"]==146
         and new["activated"] is False,"predecessor lost a criterion, receipt or remaining scope")
    old_cov,new_cov=old["invariantCoverage"],new["invariantCoverage"]
    need(old_cov["required"]==new_cov["required"]==77 and old_cov["registry"]==new_cov["registry"] and
         new_cov["cells"].keys()==old_cov["cells"].keys(),"invariant registry changed")
    missing=[{"invariant":k,"dimension":c} for k,row in new_cov["cells"].items() for c,values in row.items() if not values]
    need(len(missing)==len(new_cov["missing"]) and {canonical(v) for v in missing}=={canonical(v) for v in new_cov["missing"]}
         and sum(len(r) for r in new_cov["cells"].values())==77,"incomplete invariant matrix")
    for invariant,rows in old_cov["cells"].items():
        need(rows.keys()==new_cov["cells"][invariant].keys(),"invariant dimensions changed")
        for dimension,previous in rows.items():
            current=new_cov["cells"][invariant][dimension]
            previous_bag=Counter(map(canonical,previous))
            current_bag=Counter(map(canonical,current))
            need(not (previous_bag-current_bag),"predecessor invariant evidence disappeared")
            for proof_bytes,n in (current_bag-previous_bag).items():
                p=json.loads(proof_bytes)
                a=additions.get("E2E-01")
                need(n==1 and a and a["outcome"]=="pass" and (invariant,dimension) in CELLS and p["invariant"]==invariant
                     and p["dimension"]==dimension and p["criterion"]=="E2E-01" and p["reviewer"]==a["signer"]
                     and p["receipt"]==a["receipt"],"unassigned invariant cell or issuer was injected")


def stock_modules(root,source):
    command=["git","-C",str(root)]
    need(subprocess.check_output([*command,"rev-parse","HEAD"],text=True).strip()==source,"wrong stock verifier revision")
    directories=["platform/greenfield/ops/release","platform/greenfield/acceptance"]
    need(not subprocess.check_output([*command,"status","--porcelain","--untracked-files=all","--",*directories]),"stock verifier checkout is modified")
    sys.path.insert(0,str(root/directories[0]))
    import assess
    from review_package import collect_review
    need(Path(assess.__file__).resolve().parent==(root/directories[0]).resolve(),"different stock assessor import")
    return assess,collect_review


def add_package(stock,collect,package,x,subject,source,authority,dossier,metadata):
    case=x["criterion"]; spec={"evidence":[],"receipts":[]}
    collect(package,x["review"],x["trust"],subject,source,{case},authority,spec)
    packet=pinned(package/"review.json",x["review"])
    need(len(packet["receipts"])==1,"multiple receipts from one scoped issuer")
    name,pin=next(iter(packet["receipts"].items()))
    need(pin==x["receipt"],"different receipt in signed review package")
    receipt=pinned(package/name,pin);body=receipt["body"];signer=packet["reviewer"]
    need(body["subject"]==subject and body["criterion"]==case and body["signer"]==signer and body["outcome"] in ("pass","fail","not_run")
         and signer not in read(dossier/"subject.json")["producerKeys"] and
         authority["reviewers"][signer]=={"publicKey":(package/"reviewer.pub").read_text(),"criteria":[case]},"unsigned, producer or mismatched claim")
    stock.openssl(canonical(body),package/"reviewer.pub",base64.b64decode(receipt["signature"],validate=True))
    for group,folder in (("receipts","receipts"),("evidence","objects")):
        for relative,h in packet[group].items():
            f=package/relative;p=dossier/folder/h
            need(filehash(f)==h,"signed package contents changed")
            if p.exists():
                need(filehash(p)==h,"content-addressed collision")
            else:
                shutil.copyfile(f,p)
    metadata.mkdir()
    for before,after in [(name,"receipt.json"),("review.json","review.json"),("trust.json","trust.json"),("reviewer.pub","reviewer.pub")]:
        shutil.copyfile(package/before,metadata/after)
    return {"signer":signer,"receipt":pin,"outcome":body["outcome"]}


def verify_previous(plan,previous,stock,dossier,origin_manifest,origin_authority,current_authority,old,additions,scratch):
    if "previousIndexSha256" not in plan:
        need(previous is None,"previous index was not independently pinned")
        return
    need(previous is not None,"missing pinned previous addendum")
    prior=pinned(previous,plan["previousIndexSha256"])
    need(prior["format"]=="sobol.h2.review-addendum.v1" and prior["source"]==plan["source"] and prior["subject"]==plan["subject"]
         and prior["base"]==plan["base"] and 0<len(prior["issuers"])<len(plan["reviews"]),"different or nonincremental addendum")
    current={x["criterion"]:x for x in plan["reviews"]}
    subset={x["criterion"]:additions[x["criterion"]] for x in prior["issuers"] if x["criterion"] in additions}
    need(len(subset)==len(prior["issuers"]) and subset==prior["additions"] and all(current.get(x["criterion"])==x for x in prior["issuers"]),
         "earlier signed package is missing or was replaced")
    man={**origin_manifest,"receipts":sorted(set(origin_manifest["receipts"])|{v["receipt"] for v in subset.values()})}
    auth={**origin_authority,"reviewers":dict(origin_authority["reviewers"])}
    for v in subset.values():
        auth["reviewers"][v["signer"]]=current_authority["reviewers"][v["signer"]]
    tp=put(scratch/"previous-trust.json",auth);mp=put(dossier/"manifest.json",man)
    need(tp==prior["trust"] and mp==prior["manifest"],"earlier trust or signed manifest no longer reproduces")
    earlier=stock.assess(dossier,mp,scratch/"previous-trust.json",tp,stock.H2_PROFILE)
    check_transition(old,earlier,subset)
    need(hashlib.sha256(canonical(earlier)).hexdigest()==prior["assessment"],"previous official assessment no longer reproduces")


def assemble(plan,stock,collect,downloads,out,previous=None,renderer=None):
    base=plan["base"];source=plan["source"];subject=plan["subject"]
    need(not out.exists(),"output already exists")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work=Path(tmp); normal=extract_zip(base,downloads,work/"normal",is_base=True);d=normal/"dossier"
        old=pinned(normal/"assessment.json",base["assessment"]);man=pinned(d/"manifest.json",base["manifest"])
        auth=pinned(normal/"engineering-trust.json",base["trust"]);release=pinned(d/"subject.json",subject)
        scope=release["inputs"]["migrationScope"]
        need(old["subject"]==subject==man["subject"] and pinned(d/"objects"/scope,scope)["source"]==source and
             stock.canonical(stock.assess(d,base["manifest"],normal/"engineering-trust.json",base["trust"],stock.H2_PROFILE))==canonical(old),
             "original normal assessment failed stock byte verification")
        old_hashes=set(man["receipts"])
        need(len(old_hashes)==len(man["receipts"])==len(old["verified"]) and
             old_hashes=={v["receipt"] for v in old["verified"].values()},"ambiguous original receipts")
        stage=work/"public";stage.mkdir()
        additions={}
        for x in sorted(plan["reviews"],key=lambda y:y["criterion"]):
            case=x["criterion"];need(case in old["missing"] and case not in additions,"existing receipt replacement or duplicate claim")
            package=extract_zip(x,downloads,work/("issuer-"+case),is_base=False)
            additions[case]=add_package(stock,collect,package,x,subject,source,auth,d,stage/case)
        need(all(filehash(d/"receipts"/h)==h for h in old_hashes),"a predecessor receipt changed")
        verify_previous(plan,previous,stock,d,man,read(normal/"engineering-trust.json"),auth,old,additions,work)
        successor={**man,"receipts":sorted(old_hashes|{x["receipt"] for x in additions.values()})}
        mp=put(d/"manifest.json",successor);shutil.copyfile(d/"manifest.json",stage/"manifest.json");tp=put(stage/"engineering-trust.json",auth)
        current=stock.assess(d,mp,stage/"engineering-trust.json",tp,stock.H2_PROFILE)
        check_transition(old,current,additions)
        ap=put(stage/"assessment.json",current)
        if renderer is not None:
            need(filehash(renderer)=="9ce2db7c111873b6ced413915ee6247607420bd2ea990436fd5085cbd89a5f93","different release matrix renderer")
            subprocess.run([sys.executable,"-B",renderer,"--assessment",stage/"assessment.json","--assessment-sha256",ap,
                            "--registry",Path(stock.__file__).parent/"h2-registry.json","--manifest",stage/"manifest.json",
                            "--trust",stage/"engineering-trust.json","--receipts",d/"receipts","--output",stage/"release-gate.md"],check=True)
        put(stage/"package-index.json",{"format":"sobol.h2.review-addendum.v1","source":source,"subject":subject,"base":base,
            "issuers":plan["reviews"],"previousIndexSha256":plan.get("previousIndexSha256"),"additions":additions,"preservedOriginalReceipts":len(old_hashes),"manifest":mp,"trust":tp,"assessment":ap})
        stage.rename(out)
    return {"subject":subject,"manifest":mp,"trust":tp,"assessment":ap,"decision":current["decision"],
            "counts":dict(Counter(v["outcome"] for v in current["verified"].values())),"missing":len(current["missing"]),
            "required":current["required"],"invariants":current["invariantCoverage"]["required"]-len(current["invariantCoverage"]["missing"])}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("plan","downloads","stock","out"):
        parser.add_argument("--"+name,required=True,type=Path)
    parser.add_argument("--plan-sha256",required=True)
    parser.add_argument("--previous-index",type=Path)
    parser.add_argument("--renderer",type=Path)
    args=parser.parse_args()
    plan=pinned(args.plan,args.plan_sha256)
    valid_plan(plan,os.environ["CANDIDATE_SOURCE"],int(os.environ["CANDIDATE_RUN"]))
    primary=authenticate(plan["base"],is_base=True)
    need(primary["subject"]==plan["subject"],"wrong normal subject")
    for x in plan["reviews"]:
        authenticate(x,is_base=False)
    stock,collect=stock_modules(args.stock,plan["source"])
    print(json.dumps(assemble(plan,stock,collect,args.downloads,args.out,args.previous_index,args.renderer),sort_keys=True))


if __name__=="__main__":
    main()
