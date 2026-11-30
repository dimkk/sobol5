"""Attest MODEL-02 only when both native command campaigns and the installed effect race share one subject."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from review_physical import anchor, HERE, FIXTURE, ELF
from reviewer_race_observations import audit
from physical_observations import require, verify_pause
from assess import H2_PROFILE,canonical,key_identity,sha,read_pinned
from attest import sign

CRITERION="MODEL-02"


def review(args):
    dossier,subject,runtime,worker,closure,_=anchor(args)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    domain_raw=read_pinned(args.domain,args.domain_sha,32<<20)
    reviewer_raw=read_pinned(args.reviewer,args.reviewer_sha,32<<20)
    tap_raw=read_pinned(args.fixture_tap,args.tap_sha)
    pause_raw=read_pinned(args.pause,args.pause_sha)
    require(sha(args.node.read_bytes())==closure["files"]["bin/node"][0],"qualification used a different Node binary")
    fixture=json.loads(FIXTURE.read_bytes())
    domain=json.loads(domain_raw)
    reviewer=json.loads(reviewer_raw)
    pause=json.loads(pause_raw)
    require(pause["harnessSource"]==args.source and pause["observerSha256"]==sha((HERE/"installed_pause_race.py").read_bytes()) and
            pause["deliverySha256"]==subject["inputs"]["runtimeDelivery"] and pause["fixtureSha256"]==sha(FIXTURE.read_bytes()) and
            pause["node"]==closure["files"]["bin/node"][0],"installed effect witness differs from candidate or fixture")
    params=runtime["generation"],runtime["tarSha256"],closure["files"][ELF][0],fixture
    effect=verify_pause(pause,*params)
    altered=deepcopy(pause)
    altered["cases"][1]["providerBodyDigests"].append("0"*64)
    try:
        verify_pause(altered,*params)
    except ValueError:
        pass
    else:
        raise ValueError("extra body after pause did not invalidate the observation")
    publication=audit(reviewer,args.source,args.node,args.fixture_tap)
    with tempfile.TemporaryDirectory() as tmp:
        result=Path(tmp)/"domain.json"
        subprocess.run([sys.executable,"-B",str(HERE/"concurrent_observations.py"),str(args.domain),"--source",args.source,
                        "--node",str(args.node),"--output",str(result)],check=True,stdout=subprocess.DEVNULL)
        commands=json.loads(result.read_bytes())
    require(len(commands["raceCounts"])==10 and commands["observationSha256"]==args.domain_sha
            and publication["source"]==domain["source"]==args.source,"incomplete native command campaigns")
    out=args.output
    out.mkdir()
    raw={"concurrent-office.json":domain_raw,"reviewer-races.json":reviewer_raw,"fixture.tap":tap_raw,"installed-pause.json":pause_raw}
    evidence={}
    for name,data in raw.items():
        (out/name).write_bytes(data)
        evidence[name]=sha(data)
    index=out/(CRITERION+".index.json")
    controls=[*commands["negativeControls"],*publication["rejectedChanges"],"extra actual provider body after committed pause"]
    histories=commands["histories"]+len(publication["records"])+effect["nativeOrganizations"]
    index.write_bytes(canonical({"format":"sobol.h2-execution.v1","subject":args.subject,"source":args.source,"criterion":CRITERION,
        "runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],"installed":True,
        "counts":{"executed":histories,"assertions":histories+len(controls),"failed":0,"skipped":0},
        "nativeCommandSchedules":commands["raceCounts"],"nativeReviewerSchedules":publication["records"],
        "installedPhysicalCalls":effect["physicalCalls"],"independentlyRejectedChanges":controls,"observations":list(evidence.values())}))
    evidence[index.name]=sha(index.read_bytes())
    trust=out/"trust.json"
    with tempfile.TemporaryDirectory() as tmp:
        key,public=Path(tmp)/"review.key",out/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",public],check=True)
        signer=key_identity(public)
        require(signer not in subject["producerKeys"],"producer cannot attest concurrent observations")
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{signer:{"publicKey":public.read_text(),"criteria":[CRITERION]}}}))
        trust_sha=sha(trust.read_bytes())
        receipt=out/(CRITERION+".receipt.json")
        verified=sign(dossier,args.subject,H2_PROFILE,trust,trust_sha,signer,key,CRITERION,"pass",[index],receipt)
    report=out/"review.json"
    report.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"source":args.source,
        "subject":args.subject,"reviewer":signer,"trust":{"path":trust.name,"sha256":trust_sha},"evidence":evidence,"receipts":{receipt.name:verified}}))
    return {"subject":args.subject,"reviewSha256":sha(report.read_bytes()),"trustSha256":trust_sha}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for key in ("frozen","output","domain","reviewer","fixture-tap","pause","node"):
        p.add_argument("--"+key,type=Path,required=True)
    for key in ("source","subject","manifest","domain-sha","reviewer-sha","tap-sha","pause-sha"):
        p.add_argument("--"+key,required=True)
    print(json.dumps(review(p.parse_args()),sort_keys=True))
