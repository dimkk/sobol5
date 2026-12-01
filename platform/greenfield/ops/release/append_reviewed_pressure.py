"""Join the original installed pressure verdict with the previously assessed clean LIFE-05 review."""
import argparse
import base64
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

import append_handoff2_reviews as detached

SOURCE="dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb"
SUBJECT="23769b84692de34ec5749617a25ef475cb8ce17e902efb39f7bc4d85a0039e22"
RUN=46586012995
SIGN_JOB=142464344901
OBS_JOB=142437583902
LIFE_PIN="eed7cf09b891ebbcfe4ea00fd331d395c437376c27f143f8560594a359c68e12"
LIFE_ZIP=(15459478253,24204,"75ce3f85c2278a1b0327ffcf532b000734e4504f2411be6ec9459a685bed4ba8")
SIGNED_ZIP=(15461033820,12513,"506f4f1205f15951c1a230435be1179ccbee9f6277c8ade196392fad02550d1f")
RAW_ZIP=(15460334453,15777,"d1ab88c6e68bef523c07b4fa44ca8ed95ec36f936005452e507608fc7da16eb9")
REUSABLE="884d437e7c49421b587ef5bdcbf57b75363497c140e65bcdf012e4b32b81eac2"
NORMAL_MAN="0f5ed64e5b273f2e190a133a2fda5677625f5261b711eaa4eca02cedf927a45d"
NORMAL_TRUST="76188745e410d1fef1b42549d0d4809c4d77306fe4209afe227b2b39b25faf0e"
NORMAL_ASSESS="b9b1ccb8c7a55d3cf0105141b067752938aa97ed786d7fce3c8e72368ccd27c1"
RECEIPT="bb59962a49f79cba748e9f5d02cf46f38be143a9751e146da83b60455aab9755"
REVIEW="367416a7b6107a509ea2c5cb4cf9ec95fff941c4776f0b8690bb912167f5fc61"
TRUST="57efabcd00eb0777b01a0799322c615b96cf9914276969f34370186b5caee9c3"
LIFE_INDEX="79fe8161734a895f7ba122a7c784b7cd782219c1d7a8414e12907c2729c64144"
FIVE={"assessment.json","engineering-trust.json","manifest.json","package-index.json","PERF-03.receipt.json"}
need=detached.need
def digest(b):return hashlib.sha256(b).hexdigest()

def members(root,coordinate):
    ident,size,want=coordinate;p=root/(str(ident)+".zip")
    need(p.stat().st_size==size and detached.filehash(p)==want,"original ZIP bytes differ")
    with zipfile.ZipFile(p) as z:
        names=z.namelist()
        need(len(set(names))==len(names) and not any(".." in Path(n).parts or Path(n).is_absolute() for n in names),"invalid member")
        return {name:z.read(name) for name in names}

def origin():
    gh=detached.gh
    workflow=gh("contents/.github/workflows/h2-office-pressure-review.yml?ref="+SOURCE)
    need(digest(base64.b64decode(workflow["content"]))==REUSABLE,"different pressure reviewer workflow")
    for job_id,name,status,coordinate,artifact_name in (
        (SIGN_JOB,"handoff2-pressure-supplement / supplement","success",SIGNED_ZIP,"h2-pressure-supplement-1"),
        (OBS_JOB,"installed-office-pressure / packaged-office (pressure)","failure",RAW_ZIP,"installed-office-browser-pressure"),
        (142452764271,"assess","success",LIFE_ZIP,"h2-dcdc-assessment-1")):
        prior=coordinate==LIFE_ZIP
        run=46592227191 if prior else RUN
        source="8420e47d099e406b1a23a3f54d1d559b60ec8a11" if prior else SOURCE
        j=gh("actions/jobs/"+str(job_id));artifact=gh("actions/artifacts/"+str(coordinate[0]))
        need((j["name"],j["run_id"],j["run_attempt"],j["head_sha"],j["status"],j["conclusion"])==(name,run,1,source,"completed",status),"different terminal issuer")
        a=artifact["workflow_run"]
        need((artifact["id"],artifact["size_in_bytes"],artifact["digest"],artifact["name"],artifact["expired"],a["id"],a["head_sha"],a["repository_id"],a["head_repository_id"])==
             (coordinate[0],coordinate[1],"sha256:"+coordinate[2],artifact_name,False,run,source,detached.REPO_ID,detached.REPO_ID),"different archive or source")
        label=("Preserve the assessed manifest and complete release matrix" if prior else
               "Retain Chromium measurements, stable screenshots and installed generation identity" if job_id==OBS_JOB else
               "Run actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02")
        def step(n):
            steps=[s for s in j["steps"] if s["name"]==n]
            need(len(steps)==1 and steps[0]["conclusion"]=="success","required step did not succeed")
            return steps[0]
        up=step(label)
        from datetime import datetime,timedelta
        dt=lambda s:datetime.fromisoformat(s.replace("Z","+00:00"))
        inside=lambda t,s:dt(s["started_at"])<=dt(t)<dt(s["completed_at"])+timedelta(seconds=1)
        need(inside(artifact["created_at"],up),"archive outside designated upload step")
        log=gh("actions/jobs/"+str(job_id)+"/logs",raw=True).decode("utf-8-sig")
        lines=[l.partition(" ") for l in log.splitlines()]
        expected="Artifact "+artifact_name+".zip successfully finalized. Artifact ID "+str(coordinate[0])
        need(sum(body==expected and inside(t,up) for t,sep,body in lines)==1,"missing authentic finalized upload")
        if job_id==SIGN_JOB:
            signed=step("Verify the installed pressure counterexample and append it to the original assessment")
            records=[json.loads(body) for t,sep,body in lines if body.startswith("{") and inside(t,signed)]
            need(records==[{"decision":"hold","manifest":NORMAL_MAN,"required":146,"subject":SUBJECT,"trust":NORMAL_TRUST}],"different pressure stock output")

def pressure_package(stock,bundle,package):
    need(set(bundle)==FIVE and digest(bundle["assessment.json"])==NORMAL_ASSESS and digest(bundle["engineering-trust.json"])==NORMAL_TRUST
         and digest(bundle["manifest.json"])==NORMAL_MAN and digest(bundle["PERF-03.receipt.json"])==RECEIPT,"different issued pressure result")
    ix=json.loads(bundle["package-index.json"]);p=ix["package"];authority=json.loads(bundle["engineering-trust.json"])
    need(ix["format"]=="sobol.h2.pressure-supplement.v1" and ix["reviewSha256"]==REVIEW and ix["trustSha256"]==TRUST
         and p["receipts"]=={"PERF-03.receipt.json":RECEIPT},"different pressure signature")
    observed=ix["observation"]
    need((observed["source"],observed["subject"],observed["artifact"],observed["zipSha256"],observed["run"],observed["job"],observed["verdict"])==
         (SOURCE,SUBJECT,RAW_ZIP[0],RAW_ZIP[2],RUN,OBS_JOB,"fail"),"installed witness differs")
    key=p["reviewer"];scope=authority["reviewers"][key]
    need(scope["criteria"]==["PERF-03"],"wrong authority")
    package.mkdir()
    content={"review.json":stock.canonical(p),"trust.json":stock.canonical({"format":authority["format"],"reviewers":{key:scope}}),
      "reviewer.pub":scope["publicKey"].encode(),"PERF-03.index.json":stock.canonical(ix["index"]),
      "pressure-review.json":stock.canonical(observed),"PERF-03.receipt.json":bundle["PERF-03.receipt.json"]}
    need(digest(content["review.json"])==REVIEW and digest(content["trust.json"])==TRUST and
         all(digest(content[n])==h for n,h in p["evidence"].items()),"reconstituted public review bytes differ")
    for n,b in content.items():(package/n).write_bytes(b)
    return ix

def combine(stock,collect,append_pressure,plan,downloads,normal,life_package,renderer,out):
    need(not out.exists() and plan["source"]==SOURCE and plan["originRun"]==RUN and plan["subject"]==SUBJECT and [x["criterion"] for x in plan["reviews"]]==["LIFE-05"],"incorrect assignment")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        t=Path(temp); prior=members(downloads,LIFE_ZIP); issuance=members(downloads,SIGNED_ZIP)
        need(digest(prior["package-index.json"])==LIFE_INDEX and digest(renderer.read_bytes())=="9ce2db7c111873b6ced413915ee6247607420bd2ea990436fd5085cbd89a5f93","different independent predecessor or renderer")
        li=json.loads(prior["package-index.json"])
        need(li["base"]==plan["base"] and li["issuers"]==plan["reviews"] and li["preservedOriginalReceipts"]==49,"previous issuers changed")
        base=plan["base"]; pkg=t/"signed"; ix=pressure_package(stock,issuance,pkg)
        need(ix["predecessor"]=={k:base[k] for k in ("assessment","manifest","trust")},"pressure originally assessed another normal dossier")
        reproduced=t/"original-pressure"
        append_pressure(normal,base["manifest"],base["trust"],base["assessment"],pkg,REVIEW,TRUST,reproduced)
        need(all((reproduced/n).read_bytes()==issuance[n] for n in FIVE),"normal issued pressure bundle did not reproduce")
        old=stock.assess(normal/"dossier",base["manifest"],normal/"engineering-trust.json",base["trust"],stock.H2_PROFILE)
        need(stock.canonical(old)==(normal/"assessment.json").read_bytes() and digest(stock.canonical(old))==base["assessment"],"normal assessment changed")
        life=t/"life";life.mkdir();d=life/"dossier";shutil.copytree(normal/"dossier",d)
        auth=json.loads((normal/"engineering-trust.json").read_bytes())
        case=plan["reviews"][0]
        new=detached.add_package(stock,collect,life_package,case,SUBJECT,SOURCE,auth,d,t/"signed-life")
        man=json.loads((d/"manifest.json").read_bytes());man["receipts"]=sorted(man["receipts"]+[new["receipt"]])
        need(stock.canonical(man)==prior["manifest.json"] and stock.canonical(auth)==prior["engineering-trust.json"],"different LIFE-05 manifest or authority")
        for path,blob in [(d/"manifest.json",prior["manifest.json"]),(life/"engineering-trust.json",prior["engineering-trust.json"]),(life/"assessment.json",prior["assessment.json"])]:path.write_bytes(blob)
        previous=stock.assess(d,li["manifest"],life/"engineering-trust.json",li["trust"],stock.H2_PROFILE)
        need(stock.canonical(previous)==prior["assessment.json"] and digest(prior["assessment.json"])==li["assessment"],"different LIFE-05 assessment")
        detached.check_transition(old,previous,{"LIFE-05":new})
        need(all(detached.filehash(d/"receipts"/h)==h for h in man["receipts"]),"previous receipts changed")
        stage=t/"public"
        updated=append_pressure(life,li["manifest"],li["trust"],li["assessment"],pkg,REVIEW,TRUST,stage)
        need(updated["invariantCoverage"]==previous["invariantCoverage"] and len(man["receipts"])==50,"previous invariant or scope changed")
        (d/"receipts"/RECEIPT).write_bytes(issuance["PERF-03.receipt.json"])
        ap=detached.filehash(stage/"assessment.json")
        subprocess.run([sys.executable,"-B",renderer,"--assessment",stage/"assessment.json","--assessment-sha256",ap,"--registry",Path(stock.__file__).parent/"h2-registry.json","--manifest",stage/"manifest.json","--trust",stage/"engineering-trust.json","--receipts",d/"receipts","--output",stage/"release-gate.md"],check=True)
        lineage={"format":"sobol.h2.cumulative-pressure-origin.v1","source":SOURCE,"subject":SUBJECT,"normalAssessment":base,"lifeReview":case,"previousArchive":LIFE_ZIP,"previousIndex":LIFE_INDEX,"pressureOriginRun":RUN,"pressureOriginJob":SIGN_JOB,"pressureSourceJob":OBS_JOB,"installedObservation":RAW_ZIP,"signedPressureArchive":SIGNED_ZIP,"installedReceipt":RECEIPT,"preservedReceipts":len(man["receipts"]),"invariantCellsUnchanged":sum(len(r) for r in previous["invariantCoverage"]["cells"].values())}
        detached.put(stage/"input-coordinates.json",lineage)
        stage.rename(out)
        return {"source":SOURCE,"subject":SUBJECT,"decision":updated["decision"],"criteria":updated["required"],"preserved":len(man["receipts"]),"counts":dict(Counter(r["outcome"] for r in updated["verified"].values())),"missing":len(updated["missing"]),"cells":updated["invariantCoverage"]["required"]-len(updated["invariantCoverage"]["missing"]),"unchangedCells":lineage["invariantCellsUnchanged"],"files":{f.name:detached.filehash(f) for f in out.iterdir()}}

def main():
    c=argparse.ArgumentParser(description=__doc__)
    for n in ("downloads","plan","renderer","out","stock"):c.add_argument("--"+n,required=True,type=Path)
    a=c.parse_args();plan=detached.pinned(a.plan,LIFE_PIN)
    detached.valid_plan(plan,SOURCE,RUN); detached.authenticate(plan["base"],is_base=True);detached.authenticate(plan["reviews"][0],is_base=False)
    origin()
    stock,collect=detached.stock_modules(a.stock,SOURCE)
    from append_handoff2_pressure import append
    with tempfile.TemporaryDirectory(dir=a.out.parent) as w:
        t=Path(w)
        normal=detached.extract_zip(plan["base"],a.downloads,t/"normal",is_base=True)
        signed=detached.extract_zip(plan["reviews"][0],a.downloads,t/"life",is_base=False)
        print(json.dumps(combine(stock,collect,append,plan,a.downloads,normal,signed,a.renderer,a.out),sort_keys=True))
if __name__=="__main__":main()
