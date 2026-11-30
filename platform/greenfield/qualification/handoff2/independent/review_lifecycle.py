"""Independently inspect pinned installed observations and sign only the corresponding LIFE criteria."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/"ops/release"))
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign

MANDATE=("LIFE-02","LIFE-03","LIFE-04")
# The previous shipped runtime and generation were verified by its independent
# receiving host (Linux job 141859279680), before this candidate existed.
PRIOR_GENERATION="d6ec77392b8ee73dac5e2097610039dac73188ad17ee07f97f20274a1c2bd837"
PRIOR_TAR="70da0e38f5058ab86d3ac3c45d2d27c4e0ba851b5d5d088519538a80a23aa7e8"


def is_sha(value):
    return isinstance(value,str) and re.fullmatch(r"[a-f0-9]{64}",value) is not None


def checks(criterion, observations, anchor, closure):
    result=observations["migration" if criterion=="LIFE-02" else "transitions"]
    if result["status"] in ("incomplete","failed"):
        require(isinstance(result.get("diagnostic"),str) and result["diagnostic"],"missing execution diagnostic")
        if result["status"]=="failed":
            return {"installed behavior satisfied the exercised assertions":False}, "fail"
        return {}, "not_run"
    require(result["status"]=="observed","unexpected lifecycle execution state")
    item=result["observation"]
    if criterion=="LIFE-02":
        old=item["oldLedger"]; new=item["newLedger"]; bad=item["rejectedLedger"]
        values={"older shipping bytes":item["oldRuntimeTarSha256"]==PRIOR_TAR and item["oldGeneration"]==PRIOR_GENERATION!=anchor,
                "strict migration extension":len(new)>len(old)>0 and new[:len(old)]==old,
                "one formerly acknowledged event":len(item["originalEvents"])==1 and
                       item["originalEvents"][0][-1]==item["acknowledgedVersion"] and is_sha(item["acknowledgedVersion"]),
                "unchanged replay in same database":item["sameDatabaseInode"] is True and
                       item["beforeProjectionSha256"]==item["afterProjectionSha256"] and is_sha(item["beforeProjectionSha256"]),
                "idempotent restart":item["restartReplayed"] is True,
                "one incompatible ledger entry":bad[:-1]==new[:-1] and bad[-1]==[new[-1][0],"ForeignFixture"] and bad[-1]!=new[-1],
                "explicit native migration refusal":item["rejection"]["exit"]!=0 and
                       item["rejection"]["reason"]=="skip required schema migrations" and is_sha(item["rejection"]["logSha256"])}
    else:
        steps=item["steps"]
        require(len(steps)==3,"wrong number of installed-generation transitions")
        a,b,again=steps; trial=item["failedSchemaTrial"]
        files=closure["closure"]["files"]
        patcher=HERE.parents[2]/"ops/recovery/node_patch.py"
        values={"installed Node patcher matches reviewed source":item["installedNodePatcherSha256"]==sha(patcher.read_bytes()),
                "installed operator programs": all(item["installedToolSha256"].get(k)==files["tools/"+k][0]
                      for k in ("runtime_switch.py","runtime_upgrade_drill.py")),
                "physical A/B/A":b["generation"]==anchor and is_sha(a["generation"]) and a["generation"]==again["generation"]!=anchor and
                      a["nodeSha256"]==again["nodeSha256"]!=b["nodeSha256"] and b["nodeSha256"]==files["bin/node"][0] and
                      [s["nodeVersion"] for s in steps]==["v26.13.0","v26.13.1","v26.13.0"],
                "three monotonic selected epochs":[s["epoch"] for s in steps]==[1,2,3],
                "native writes before and after switch":all((s["revisionBefore"],s["revisionAfter"])==(i,i+1) for i,s in enumerate(steps)),
                "one native writer":all(s["liveSwitchFenced"] is True for s in steps),
                "same durable database":item["sameDatabaseInode"] is True,
                "artifact and decisions retained":re.fullmatch(r"[0-9a-f]{40}",trial["gitArtifact"]) is not None
                   and trial["artifactSha256"]==hashlib.sha256(b"offline engineering artifact at generation B\n").hexdigest()
                   and trial["restoredRevisions"]==[1,2] and len(set(trial["restoredVersions"]))==2 and all(is_sha(x) for x in trial["restoredVersions"])}
        if criterion=="LIFE-03":
            upgrade=observations["upgrade"]
            if upgrade["status"] in ("incomplete","failed"):
                require(isinstance(upgrade.get("diagnostic"),str) and upgrade["diagnostic"],"missing upgrade diagnostic")
                if upgrade["status"]=="failed":
                    values["preexisting artifact and decision survived upgrade"]=False
                    return values,"fail"
                return {},"not_run"
            require(upgrade["status"]=="observed","unexpected upgrade execution state")
            artifact=upgrade["observation"]
            body=b"retained decision artifact, committed before switching from A to B\n"
            oid=hashlib.sha1(b"blob "+str(len(body)).encode()+b"\0"+body).hexdigest()
            values.update({"previous artifact passed through selected A/B epochs":
                               artifact["fromGeneration"]==a["generation"] and artifact["toGeneration"]==anchor and artifact["epoch"]==2,
                           "one preserved pre-upgrade decision": artifact["sameDatabaseInode"] is True and
                               artifact["acknowledgedDigest"]==artifact["eventDigest"] and is_sha(artifact["eventDigest"]) and
                               artifact["oldProjectionSha256"]==artifact["newProjectionSha256"] and is_sha(artifact["oldProjectionSha256"]),
                           "pre-upgrade bytes and native Git reference remain readable on B":
                               artifact["objectId"]==artifact["referenceAfterUpgrade"]==oid and artifact["blobBeforeUpgrade"]==
                               artifact["blobAfterUpgrade"]==artifact["expectedContentSha256"]==hashlib.sha256(body).hexdigest()})
        if criterion=="LIFE-04":
            late_result=observations["rollback"]
            if late_result["status"] in ("incomplete","failed"):
                require(isinstance(late_result.get("diagnostic"),str) and late_result["diagnostic"],"missing rollback diagnostic")
                if late_result["status"]=="failed":
                    values["retired writer remained fenced after rollback"]=False
                    return values,"fail"
                return {}, "not_run"
            require(late_result["status"]=="observed","unexpected rollback execution state")
            late=late_result["observation"]
            change=late["lateSelectionWrite"]
            old_slots=change["slotsBefore"]
            slot_names={f"1-{a['generation']}",f"2-{anchor}",f"3-{a['generation']}"}

            values.update({"compatible rollback restored previous runtime":a["generation"]==late["currentAnchor"]!=late["attemptedAnchor"]==anchor,
                           "unactivated damaged trial":trial["activated"] is False and
                               trial["recoveredDatabaseSha256"]!=trial["rejectedDatabaseSha256"] and is_sha(trial["retainedManifestSha256"]),
                           "late B selection write refused with intact epochs and native history":
                               change["exit"]==1 and change["reason"]=="stale installation epoch" and is_sha(change["stderrSha256"])
                               and set(old_slots)==slot_names and all(is_sha(v) for v in old_slots.values())
                               and change["slotsAfter"]==old_slots and change["selectedEpoch"]==3 and
                               change["selectedAnchor"]==a["generation"] and change["databaseUnchanged"] is True,
                           "late B writer fenced after rollback":late["exit"]==1 and late["reason"]=="service start fenced" and
                               late["retiredEpoch"]==2 and late["currentEpoch"]==3 and is_sha(late["stderrSha256"]),
                           "latest B fact survived on writable A":late["sameDatabaseInode"] is True and
                               late["beforeEventCount"]==late["afterRejectedStartEventCount"]==1 and
                               late["afterAuthorizedWriteEventCount"]==2 and is_sha(late["committedByB"]) and is_sha(late["committedByAAfterRollback"])})
    return values,"pass" if all(values.values()) else "fail"


def reject_altered_outputs(criterion, observations, anchor, closure):
    # Apply controls only to raw real executions that passed independent review.
    # Each mutation edits one recorded fact and must invalidate its own criterion.
    mutations={
        "LIFE-02":[("migration",("oldGeneration",),anchor),
                   ("migration",("rejection","exit"),0),
                   ("migration",("afterProjectionSha256",),"altered")],
        "LIFE-03":[("transitions",("steps",1,"nodeSha256"),"altered"),
                   ("transitions",("failedSchemaTrial","artifactSha256"),"altered"),
                   ("upgrade",("blobAfterUpgrade",),"altered")],
        "LIFE-04":[("rollback",("currentEpoch",),2),
                   ("rollback",("afterRejectedStartEventCount",),2),
                   ("rollback",("lateSelectionWrite","exit"),0)],
    }
    rejected=[]
    for group,path,replacement in mutations[criterion]:
        changed=copy.deepcopy(observations)
        item=changed[group]["observation"]
        for component in path[:-1]:
            item=item[component]
        require(item[path[-1]]!=replacement,"inert reviewer control")
        item[path[-1]]=replacement
        require(checks(criterion,changed,anchor,closure)[1]=="fail","reviewer accepted altered installed evidence")
        rejected.append(".".join(map(str,(group,*path))))
    return rejected

def review(args):
    dossier=args.frozen/"dossier"
    manifest=object_record(dossier/"manifest.json",args.manifest)
    require(manifest["subject"]==args.subject,"manifest and release subject disagree")
    subject=object_record(dossier/"subject.json",args.subject)
    require(subject["profile"]==H2_PROFILE,"unexpected profile")
    inputs=subject["inputs"]
    runtime,worker=validate_h2_delivery(dossier,inputs)
    scope=object_record(dossier/"objects"/inputs["migrationScope"],inputs["migrationScope"])
    closure=json.loads(read_pinned(dossier/"objects"/inputs["runtimeClosure"],inputs["runtimeClosure"],32<<20))
    raw=read_pinned(args.observation,args.observation_sha)
    execution=json.loads(raw)
    require(execution["format"]=="sobol.h2-installed-lifecycle.v1" and execution["source"]==scope["source"]
            and execution["subject"]==args.subject and execution["generation"]==runtime["generation"]
            and execution["candidateTarSha256"]==runtime["tarSha256"] and
            execution["runnerSha256"]==sha((HERE/"installed_lifecycle.py").read_bytes()) and
            set(execution["results"])=={"migration","transitions","upgrade","rollback"},"observation does not describe this frozen execution")
    out=args.output;out.mkdir()
    witness=out/"observed.json";witness.write_bytes(raw)
    evidence={witness.name:args.observation_sha}; receipts={}; outcomes={}
    with tempfile.TemporaryDirectory() as tmp:
        key=Path(tmp)/"review.key";public=out/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",public],check=True)
        signer=key_identity(public)
        require(signer not in subject["producerKeys"],"release producer cannot attest lifecycle results")
        trust=out/"trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{
            signer:{"publicKey":public.read_text(),"criteria":list(MANDATE)}}}))
        for criterion in MANDATE:
            verdict,outcome=checks(criterion,execution["results"],runtime["generation"],closure)
            controls=reject_altered_outputs(criterion,execution["results"],runtime["generation"],closure) if outcome=="pass" else []
            index=out/(criterion+".index.json")
            index.write_bytes(canonical({"format":"sobol.h2-execution.v1","subject":args.subject,"criterion":criterion,
                "source":scope["source"],"runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],
                "installed":True,"seed":"fixed historical release and deterministic decision fixture","checks":verdict,
                "independentlyRejectedChanges":controls,
                "counts":{"executed":int(outcome!="not_run"),"assertions":len(verdict),"failed":sum(not v for v in verdict.values()),
                          "skipped":int(outcome=="not_run")},"observations":[evidence[witness.name]]}))
            evidence[index.name]=sha(index.read_bytes())
            rec=out/(criterion+".receipt.json")
            receipts[rec.name]=sign(dossier,args.subject,H2_PROFILE,trust,sha(trust.read_bytes()),signer,key,
                                    criterion,outcome,[index],rec)
            outcomes[criterion]=outcome
    report=out/"review.json"
    report.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,
             "source":scope["source"],"subject":args.subject,"reviewer":signer,
             "trust":{"path":trust.name,"sha256":sha(trust.read_bytes())},"evidence":evidence,"receipts":receipts}))
    return {"subject":args.subject,"outcomes":outcomes,"reviewSha256":sha(report.read_bytes()),"trustSha256":sha(trust.read_bytes())}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("frozen","output","observation"):p.add_argument("--"+k,type=Path,required=True)
    for k in ("manifest","subject","observation-sha"):p.add_argument("--"+k,required=True)
    print(json.dumps(review(p.parse_args()),sort_keys=True))
