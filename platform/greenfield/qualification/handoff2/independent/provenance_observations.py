"""Execute and verify generated pagination, retry and signed acceptance properties."""
import argparse
import base64
import copy
import hashlib
import json
from pathlib import Path
import os
import subprocess
import tempfile

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf8")

def digest(data):
    return hashlib.sha256(data).hexdigest()

def plans(cfg):
    for seed in cfg["seedSet"]:
        state=seed
        def pick(n):
            nonlocal state
            state^=(state<<13)&0xffffffff
            state^=state>>17
            state^=(state<<5)&0xffffffff
            return state%n
        for seq in range(cfg["sequencesPerSeed"]):
            yield {"seed":seed,"sequence":seq,"limit":1+pick(6),"extra":2+pick(9),"retries":1+pick(4),
                   "verdict":"accepted" if pick(2) else "rejected"}

def inputs(repo):
    return (repo/"product/apps/server/src/sobol/officeAcceptance.native.test.ts",
            repo/"platform/greenfield/qualification/handoff2/fixtures/generated-campaign.v1.json")

def verify_case(r, case, scratch):
    require(r["generated"]==case and r["verdict"]==case["verdict"],"different generated acceptance case")
    ids=r["frozenIds"]
    def entity_key(identifier):
        prefix,namespace,encoded=identifier.split(".")
        require(prefix=="s5" and namespace,"invalid native instance")
        return base64.urlsafe_b64decode(encoded+"="*(-len(encoded)%4)).decode()
    keys=[entity_key(i) for i in ids]
    require(keys==sorted(keys) and set("generated-"+str(i) for i in range(case["extra"]))<=set(keys),"wrong original organization cut")
    pages=r["pages"]
    require(len(ids)==len(set(ids)) and len(pages)>1 and [i for p in pages for i in p["ids"]]==ids,"changed frozen page membership")
    require(all(len(p["ids"])==case["limit"] for p in pages[:-1]) and 0<len(pages[-1]["ids"])<=case["limit"],"wrong page boundaries")
    cut=pages[0]["cut"]
    decision=r["decision"]
    require(all(p["cut"]==cut for p in pages) and cut<decision["commit"]==decision["ref"]["commitSeq"],"mixed pagination cut")
    require(len(r["retries"])==case["retries"] and all(x=={k:decision[k] for k in ("request","operation","commit")} for x in r["retries"]),"retry created a second receipt")
    body=r["signedBody"]
    require(body["format"]=="sobol.verdict.v1" and body["decision"]==("accepted" if r["verdict"]=="accepted" else "repair"),"different native signed verdict")
    require(body["binding"]["workOrderId"]==r["producerId"] and body["binding"]["generation"]==1 and body["binding"]["plan"]==r["plan"],"changed signed binding")
    historical=r["historical"]
    require(historical["independence"]=="verified" and historical["mode"]=="independent" and
            historical["validForReadPoint"] is True and r["current"]["valid"] is False,"wrong retained acceptance state")
    bound={"id":decision["ref"]["id"],"producerWorkOrderId":r["producerId"],"reviewWorkOrderId":r["reviewerId"],
           "artifactRef":r["artifactRef"],"criteriaRef":r["criteriaRef"],"evidenceRef":r["real"],"decision":r["verdict"]}
    require(all(historical[k]==value for k,value in bound.items()) and r["current"]["id"]==bound["id"],
            "different native decision or evidence event")
    require(entity_key(r["artifactRef"]["id"])=="result" and entity_key(r["criteriaRef"]["id"])=="criteria" and
            type(r["criteriaRef"]["revision"]) is int and r["criteriaRef"]["revision"]>0 and
            r["criteriaRef"]["digest"]=="sha256:"+body["binding"]["criteria"],"different retained criteria identity")
    for text,oid,field in (("artifact","artifactOid","artifact"),("criterion","criteriaOid","criteria"),("input","inputOid","input")):
        raw=r[text].encode()
        git=b"blob "+str(len(raw)).encode()+b"\0"+raw
        require(r[oid] in (hashlib.sha1(git).hexdigest(),digest(git)) and body["binding"][field]==digest(raw),"changed bound Git bytes")
    require(historical["artifactRef"]["digest"]=="sha256:"+body["binding"]["artifact"],"wrong historical artifact")
    pair=body["evidence"]
    require(pair["producer"]["workOrderId"]==r["producerId"] and pair["reviewer"]["workOrderId"]==r["reviewerId"] and
            all(pair["producer"][k]!=pair["reviewer"][k] for k in ("workOrderId","runId","attemptId","threadId","nativeSessionId")),"overlapping review identity")
    if r["verdict"]=="rejected":
        png=base64.b64decode(r["repairPng"],validate=True)
        assets=pair["repair"]["assets"]
        git=b"blob "+str(len(png)).encode()+b"\0"+png
        require(png.startswith(b"\x89PNG\r\n\x1a\n") and len(assets)==1 and assets[0]["digest"]=="sha256:"+digest(png)
                and assets[0]["oid"] in (hashlib.sha1(git).hexdigest(),digest(git)), "changed rejection image bytes")
    require(historical["reviewerIdentityRef"]==digest(b"workerR"),"changed reviewer identity")
    pub=scratch/"key.pem"
    pub.write_text(r["publicKey"])
    msg=scratch/"body"
    msg.write_bytes(canonical(body))
    sig=scratch/"sig"
    sig.write_bytes(base64.b64decode(r["signature"],validate=True))
    require(subprocess.run(["openssl","pkeyutl","-verify","-pubin","-inkey",pub,"-rawin","-in",msg,"-sigfile",sig],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0,"invalid native review signature")
    require(r["real"]["digest"]=="sha256:"+digest(canonical({"body":body,"signature":r["signature"]})),"wrong signed evidence reference")
    return len(pages),len(r["retries"])

def validate_provenance(repo, source, report):
    native,fixture=inputs(repo)
    require(report["format"]=="sobol.generated-provenance.v1" and report["source"]==source and
            report["nativeTest"]==digest(native.read_bytes()) and report["fixture"]==digest(fixture.read_bytes()),"stale provenance source or fixture")
    cases=list(plans(json.loads(fixture.read_bytes())["generator"]))
    records=report["records"]
    require(len(records)==len(cases),"incomplete provenance campaign")
    pages=retries=0
    with tempfile.TemporaryDirectory() as temp:
        scratch=Path(temp)
        for r,c in zip(records,cases,strict=True):
            p,n=verify_case(r,c,scratch)
            pages+=p
            retries+=n
        for label,change in (
            ("page",lambda v:v["pages"][0]["ids"].pop()),
            ("retry",lambda v:v["retries"][0].update(commit=-1)),
            ("key",lambda v:v.update(publicKey=records[1]["publicKey"])),
            ("event",lambda v:v["real"].update(id="unrelated-event")),
            ("decision",lambda v:v["decision"]["ref"].update(id="unrelated-decision")),
            ("criteria",lambda v:v["criteriaRef"].update(revision=-1)),
            ("bytes",lambda v:v.update(artifact="different bytes")),
            ("current",lambda v:v["current"].update(valid=True))):
            changed=copy.deepcopy(records[0])
            change(changed)
            try:
                verify_case(changed,cases[0],scratch)
            except ValueError:
                continue
            raise ValueError("surviving provenance control: "+label)
    return {"provenanceSchedules":len(cases),"signedVerdicts":len(cases),"fixedPages":pages,"idempotentRetries":retries}

def execute(repo, reports, node, prepared=None):
    native,fixture=inputs(repo)
    test_entry=native
    if prepared:
        pin=subprocess.check_output(["git","-C",repo,"rev-parse","HEAD:product"],text=True).strip()
        tree=subprocess.check_output(["git","-C",prepared,"write-tree"],text=True).strip()
        require(pin==tree,"prepared product tree mismatch")
        subprocess.run(["git","-C",prepared,"diff","--quiet","--"],check=True)
        test_entry=prepared/native.relative_to(repo/"product")
        require(test_entry.read_bytes()==native.read_bytes(),"prepared native acceptance source differs")
    reports.mkdir(exist_ok=True,parents=True)
    runs=reports/"provenance-cases"
    runs.mkdir()
    cases=list(plans(json.loads(fixture.read_bytes())["generator"]))
    with tempfile.TemporaryDirectory() as temp:
        plan=Path(temp)/"plans.json"
        plan.write_bytes(canonical(cases))
        with (reports/"provenance.tap").open("wb") as tap:
            subprocess.run([node,"--test","--test-reporter=tap",test_entry],cwd=repo,stdout=tap,stderr=subprocess.STDOUT,check=True,
                           env={**os.environ,"SOBOL_ACCEPTANCE_CASES":str(plan),"SOBOL_ACCEPTANCE_REPORTS":str(runs)})
    source=subprocess.check_output(["git","-C",repo,"rev-parse","HEAD"],text=True).strip()
    data={"format":"sobol.generated-provenance.v1","source":source,"nativeTest":digest(native.read_bytes()),"fixture":digest(fixture.read_bytes()),
          "records":[json.loads((runs/(str(c["seed"])+"-"+str(c["sequence"])+".json")).read_bytes()) for c in cases]}
    counts=validate_provenance(repo,source,data)
    (reports/"provenance.json").write_bytes(canonical(data))
    print(json.dumps(counts))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for flag in ("repo","reports","node"):
        p.add_argument("--"+flag,type=Path,required=True)
    p.add_argument("--prepared",type=Path)
    a=p.parse_args()
    execute(a.repo,a.reports,a.node,a.prepared)
