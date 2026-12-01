"""Independently verify and sign LIFE-05 for a clean installed two-host transfer."""
import argparse
import base64
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tarfile
import zipfile

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/"ops/release"))
from assess import H2_PROFILE, canonical, key_identity, object_record, require, sha, validate_h2_delivery
from attest import sign
from lifecycle_git import verify_git

CASE="LIFE-05"
HEX=re.compile(r"[a-f0-9]{64}")


def read(path):
    require(path.is_file() and not path.is_symlink(),"missing or replaced original")
    return json.loads(path.read_bytes())



REPOSITORY = "dimkk/sobol5"
REPOSITORY_ID = 1477518656
FIRST_ATTEMPT = 1
WORKFLOW = ".github/workflows/candidate.yml"
BRANCH = "qualification/offline-bundle"
FREEZE_STEP = "Freeze the exact artifacts and publish the independent review coordinates"
UPLOAD_STEP = "Run actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02"


def gh_bytes(route, *, raw_log=False):
    command=["gh","api","--hostname","github.com"]
    if raw_log:
        command.append("--allow-escape-sequences")
    return subprocess.check_output([*command,route],timeout=90)


def assigned_origin():
    source,number=os.environ["CANDIDATE_SOURCE"],os.environ["CANDIDATE_RUN"]
    require(re.fullmatch(r"[a-f0-9]{40}",source) and re.fullmatch(r"[1-9][0-9]*",number),"invalid pinned candidate source or run")
    return source,int(number)


def read_origin_actions(expected_run):
    prefix="repos/"+REPOSITORY+"/actions/runs/"+str(expected_run)
    attempt=prefix+"/attempts/"+str(FIRST_ATTEMPT)
    run=json.loads(gh_bytes(attempt))
    jobs=json.loads(gh_bytes(attempt+"/jobs?per_page=100"))["jobs"]
    candidates=[j for j in jobs if j["name"]=="handoff2-release-subject / freeze"]
    require(len(candidates)==1,"different authenticated freeze job")
    job=candidates[0]
    lookup=json.loads(gh_bytes(prefix+"/artifacts?name=h2-release-subject&per_page=100"))
    archives=[a for a in lookup["artifacts"] if a["name"]=="h2-release-subject"]
    require(lookup["total_count"]==len(archives)==1,"missing or ambiguous frozen artifact")
    log=gh_bytes("repos/"+REPOSITORY+"/actions/jobs/"+str(job["id"])+"/logs",raw_log=True)
    return run,job,archives[0],log


def instant(s):
    return datetime.fromisoformat(s.replace("Z","+00:00"))


def within_step(time, step):
    # The job API states seconds. Artifact and log timestamps can include fractions.
    return instant(step["started_at"])<=instant(time)<instant(step["completed_at"])+timedelta(seconds=1)


def action_anchors(origin, run, job, artifact, log, *, expected_source, expected_run):
    require(origin["format"]=="sobol.h2.lifecycle-origin.v1" and origin["repository"]==REPOSITORY
            and origin["workflow"]==run["path"]==WORKFLOW and origin["source"]==run["head_sha"]==expected_source
            and type(origin["originRun"]) is int and origin["originRun"]==run["id"]==expected_run
            and type(origin["originAttempt"]) is int and origin["originAttempt"]==run["run_attempt"]==FIRST_ATTEMPT
            and run["workflow_id"]==435373704 and run["event"]=="push" and run["head_branch"]==BRANCH
            and run["repository"]["full_name"]==REPOSITORY and run["repository"]["id"]==run["head_repository"]["id"]==REPOSITORY_ID,
            "different originating qualification run or repository")
    require(job["name"]=="handoff2-release-subject / freeze" and job["id"]==origin["jobs"]["freeze"]
            and job["run_id"]==run["id"] and job["run_attempt"]==FIRST_ATTEMPT and job["head_sha"]==expected_source
            and job["status"]=="completed" and job["conclusion"]=="success","original freeze job did not succeed")
    def step(name):
        matches=[s for s in job["steps"] if s["name"]==name]
        require(len(matches)==1 and matches[0]["status"]=="completed" and matches[0]["conclusion"]=="success",
                "missing successful original freeze or upload step")
        return matches[0]
    freeze,upload=step(FREEZE_STEP),step(UPLOAD_STEP)
    original=origin["artifacts"]["frozen"]
    assoc=artifact["workflow_run"]
    require(type(original["id"]) is int and original["id"]==artifact["id"] and original["name"]==artifact["name"]=="h2-release-subject"
            and artifact["expired"] is False and original["zipBytes"]==artifact["size_in_bytes"]>0
            and HEX.fullmatch(original["zipSha256"]) and artifact["digest"]=="sha256:"+original["zipSha256"]
            and assoc["id"]==run["id"] and assoc["repository_id"]==assoc["head_repository_id"]==REPOSITORY_ID
            and assoc["head_branch"]==BRANCH and assoc["head_sha"]==expected_source and within_step(artifact["created_at"],upload),
            "different immutable artifact or upload")
    records=[];uploads=[]
    for line in log.decode("utf-8-sig").splitlines():
        stamp,sep,body=line.partition(" ")
        if not sep or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z",stamp) is None:
            continue
        if body.startswith("{") and within_step(stamp,freeze):
            try:
                entry=json.loads(body)
            except ValueError:
                continue
            if isinstance(entry,dict) and set(entry)=={"manifest","profile","receiptCount","subject"}:
                records.append(entry)
        if body=="Artifact h2-release-subject.zip successfully finalized. Artifact ID "+str(artifact["id"]):
            uploads.append(within_step(stamp,upload))
    require(len(records)==1 and uploads==[True] and records[0]==origin["anchors"],"anchors or artifact disagree with original job stdout")
    anchors=records[0]
    require(anchors["profile"]==H2_PROFILE and type(anchors["receiptCount"]) is int and anchors["receiptCount"]==0
            and all(isinstance(anchors[k],str) and HEX.fullmatch(anchors[k]) for k in ("subject","manifest")),
            "original freeze was not empty or lacked release anchors")
    return anchors


def unpack_original(directory, output, pin):
    original=directory/"h2-release-subject.zip"
    archive=directory/"h2-release-subject.tar"
    require(all(p.is_file() and not p.is_symlink() for p in (original,archive)),"missing original frozen ZIP or TAR")
    with original.open("rb") as f:
        require(original.stat().st_size==pin["zipBytes"] and hashlib.file_digest(f,"sha256").hexdigest()==pin["zipSha256"],
                "frozen archive differs from authenticated Actions metadata")
    with zipfile.ZipFile(original) as z,archive.open("rb") as local:
        require(z.namelist()==["h2-release-subject.tar"] and z.getinfo("h2-release-subject.tar").file_size==archive.stat().st_size,
                "unexpected frozen archive members")
        with z.open("h2-release-subject.tar") as member:
            require(hashlib.file_digest(member,"sha256").digest()==hashlib.file_digest(local,"sha256").digest(),
                    "supplied TAR is not the original archived member")
    with tarfile.open(archive) as t:
        members=t.getmembers(); paths=[Path(m.name) for m in members]
        require(len(paths)==len(set(paths)) and all((m.isdir() or m.isfile()) and not p.is_absolute() and ".." not in p.parts
                for m,p in zip(members,paths)),"ambiguous or unsafe frozen delivery")
        t.extractall(output,members=members,filter="data")


def verified_freeze(directory, output):
    origin=read(directory/"origin.json")
    source,run=assigned_origin()
    anchors=action_anchors(origin,*read_origin_actions(run),expected_source=source,expected_run=run)
    original=origin["artifacts"]["frozen"]
    unpack_original(directory,output,original)
    require(read(output/"anchors.json")==anchors,"packaged anchors differ from the original freeze stdout")
    tree=subprocess.check_output(["git","rev-parse","--verify",source+":product"],text=True,timeout=30).strip()
    require(re.fullmatch(r"[a-f0-9]{40}",tree) and tree==origin["productTree"],"source Git product tree differs")
    return output/"dossier",anchors,{"repository":REPOSITORY,"source":source,"run":run,
            "attempt":FIRST_ATTEMPT,"freezeJob":origin["jobs"]["freeze"],"artifact":original["id"],"zipSha256":original["zipSha256"],
            "productTree":tree,"manifest":anchors["manifest"],"subject":anchors["subject"]}


def graph(entities):
    by_key={x["key"]:x for x in entities}
    require(len(by_key)==len({x["origin"] for x in entities})==len(entities),"ambiguous frozen entity")
    result={}
    for x in entities:
        edges=[]
        for link in x["links"]:
            if link.get("external"):
                edges.append((link["rel"],"external",link["external"],link["to"]))
            else:
                edges.append((link["rel"],"internal",by_key[link["to"]]["origin"]))
        result[x["origin"]]={"kind":x["kind"],"parent":None if x["parent"] is None else by_key[x["parent"]]["origin"],
                             "links":sorted(edges),"refs":sorted((r["kind"],r["oid"]) for r in x["refs"])}
    return result


def peer(inputs,role,jobs,run,attempt,head):
    directory=inputs/f"h2-installed-{role}-{attempt}"
    receipt,identity=read(directory/"receipt.json"),read(directory/"runner-identity.json")
    matches=[j for j in jobs["jobs"] if j["name"]==f"physical-installation ({role})"]
    require(len(matches)==1,"missing or duplicate assigned runner")
    job=matches[0]
    require(job["status"]=="completed" and job["conclusion"]=="success" and int(job["run_id"])==int(identity["run"])==run
            and int(job["run_attempt"])==int(identity["attempt"])==attempt and job["head_sha"]==identity["head"]==head
            and identity["role"]==role and identity["environment"]=="github-hosted" and identity["runner"] and identity["runner"]==job["runner_name"],
            "runner assignment differs from the original job")
    require(identity["jobId"]==job["id"] and identity["jobName"]==job["name"] and identity["runnerId"]==job["runner_id"],
            "per-role runner history differs from the later authenticated job list")
    require(receipt["format"]=="sobol.installed-clean-transfer.v1" and receipt["role"]==role and receipt["result"]=="complete"
            and receipt["seed"]==9001,"incomplete installed clean transfer")
    return receipt,job


def closure_faults(faults,portable,raw,roots,objects):
    require(len(faults)==2 and {f["fault"] for f in faults}=={"remove_transitive_git_object","flip_byte"},"wrong closure controls")
    request_ids=set()
    for f in faults:
        receipt=f["receipt"]
        require(f["publishedInvalidTargets"]==0 and receipt["status"]=="rejected" and receipt["error"]["code"]=="MANIFEST_INVALID"
                and receipt["resultRef"] is None and receipt["audit"]["operation"]=="state.restore"
                and receipt["audit"]["causationRequestId"]==receipt["requestId"],"corrupt restore lacks its independent native refusal")
        request_ids.add(receipt["requestId"])
        if f["fault"]=="flip_byte":
            require(f["bundleSha256"]==sha(bytes([raw[0]^1])+raw[1:]) and "wrong received bundle digest" in f["transportObservation"],
                    "first control did not flip the supplied archive byte")
        else:
            missing=f["removedGitObject"]
            require(missing in objects.keys()-roots and f["objectType"]==objects[missing]
                    and "bundle is missing a required Git object" in f["transportObservation"],"removed object is outside the actual reachable closure")
            broken={**portable,"objects":[x for x in portable["objects"] if x["oid"]!=missing]}
            require(sha(canonical(broken))==f["bundleSha256"],"different omitted-object archive")
            try:
                verify_git(broken)
            except ValueError:
                pass
            else:
                raise ValueError("the independent Git traversal accepted the missing object")
    require(len(request_ids)==2,"one native restore refusal used for two different corruptions")


def verify_admissions(donor, receiver, snapshot):
    empty={"legacyAttempts":0,"nativeOrders":0,"activations":0,"wireRequests":[],"allArrivals":[],
           "walletCharges":0,"walletHistory":[],"managedRequests":[]}
    require(canonical(receiver)==canonical({"beforeRestore":empty,"afterActivation":empty}),
            "the clean receiver admitted work or changed its wallet before or after owner activation")
    require(set(donor)=={"ordinaryRequest","calibration","atCut","afterRetirement"}
            and canonical(donor["atCut"])==canonical(donor["afterRetirement"]),
            "donor admissions changed after the frozen cut")
    meter=donor["atCut"]
    require(set(meter)==set(empty) and all(type(meter[k]) is int and meter[k]>=0
            for k in ("nativeOrders","activations","walletCharges","legacyAttempts"))
            and meter["nativeOrders"]>=1 and meter["activations"]>=1 and meter["walletCharges"]==1,
            "incomplete global native-order, activation or wallet census")
    wires=meter["wireRequests"]
    require(isinstance(wires,list) and len(wires)==2 and len(set(wires))==2 and all(isinstance(d,str) and HEX.fullmatch(d) for d in wires)
            and wires[0]==donor["ordinaryRequest"] and canonical(meter["allArrivals"])==
            canonical([{"ordinal":1,"bodySha256":wires[0]},{"ordinal":2,"bodySha256":wires[1]}]),
            "ordinary and managed provider traffic differs from the accepted and rejected arrival ledger")
    calibration=donor["calibration"]
    require(set(calibration)=={"workOrderId","activation"} and all(isinstance(v,str) and v for v in calibration.values())
            and isinstance(meter["managedRequests"],list) and len(meter["managedRequests"])==1,"missing native calibration identity")
    physical=meter["managedRequests"][0]
    require(set(physical)=={"attemptId","bodySha256","workOrderId","activation","settlement"}
            and all(physical[k]==v for k,v in calibration.items()) and isinstance(physical["attemptId"],str) and physical["attemptId"]
            and physical["bodySha256"]==wires[1] and canonical(physical["settlement"])==b"[17,5]",
            "second provider body does not belong to the independently observed funded native activation")
    orders=[e for e in snapshot["entities"] if e["kind"]=="order" and
            json.loads(e["text"])["officeV1"]["title"]=="Check the standalone recording installation"]
    require(len(orders)==1,"missing or duplicate frozen calibration work order")
    def b64(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    expected_order="s5."+b64(bytes.fromhex(snapshot["sourceId"]))+"."+b64(orders[0]["key"].encode())
    require(calibration["workOrderId"]==expected_order,"native calibration refers to a different exported work order")
    def amount(money, tokens):
        return {"money":{"currency":"XTS","minorUnits":money},"tokens":tokens,"wallTimeMs":None}
    # The installed fixture sets ceilings of 256 input and 64 output tokens. The owner
    # funds this one calibration with rates of 1 and 4 XTS minor units per token.
    reserved,settled=amount(256+4*64,256+64),amount(17+4*5,17+5)
    history=[{"attemptId":physical["attemptId"],"action":action,"amount":value}
             for action,value in (("reserve",reserved),("settle",settled))]
    require(canonical(meter["walletHistory"])==canonical(history),
            "native charge history lacks the exact reservation and settlement for the managed posted body")
    wallets=[json.loads(e["text"])["officeBudget"] for e in snapshot["entities"] if e["kind"]=="budget"]
    source_wallets=[w for w in wallets if w.get("branch")==snapshot["source"]]
    require(len(source_wallets)==1 and source_wallets[0]["currency"]=="XTS" and
            source_wallets[0]["inputRate"]==1 and source_wallets[0]["outputRate"]==4 and
            canonical(source_wallets[0]["spent"])==canonical(settled) and
            canonical(source_wallets[0]["reserved"])==canonical(amount(0,0)),
            "the exported source wallet does not retain the settled calibration")


def evidence(inputs,runtime,jobs,run,attempt,head):
    donor,dj=peer(inputs,"donor",jobs,run,attempt,head)
    recipient,rj=peer(inputs,"receiver",jobs,run,attempt,head)
    distinct_assignment=(dj["runner_id"]!=rj["runner_id"] if dj.get("runner_id") and rj.get("runner_id")
                         else dj["runner_name"]!=rj["runner_name"])
    require(dj["id"]!=rj["id"] and distinct_assignment,"donor and receiver were not assigned distinct runners")
    for item in (donor,recipient):
        require((item["runtimeSha256"],item["generation"])==(runtime["tarSha256"],runtime["generation"]),"different shipped executable")
    for k in ("bootSha256","installationSha256"):
        require(HEX.fullmatch(donor["machine"][k]) and HEX.fullmatch(recipient["machine"][k])
                and donor["machine"][k]!=recipient["machine"][k],"same OS boot or native application installation")
    sd=donor["observation"];rr=recipient["observation"]
    package=inputs/f"h2-cutover-portable-{attempt}"
    for name in ("portable.json","manifest.json","signer.pem","signature.bin"):
        p=package/name;require(p.is_file() and not p.is_symlink(),"absent portable transport member")
    pins=read(inputs/f"h2-cutover-source-{attempt}/source.json")
    target=read(inputs/f"h2-cutover-target-{attempt}/target.json")["target"]
    activated=read(inputs/f"h2-cutover-activated-{attempt}/activated.json")
    manifest,portable=read(package/"manifest.json"), read(package/"portable.json")
    raw=(package/"portable.json").read_bytes()
    require(sd["sourcePin"]==pins and activated==rr and manifest["producer"]==donor["machine"]==rr["producer"]
            and recipient["machine"]==rr["receiver"],"different source or recipient")
    require(manifest["schema"]=="sobol.independent-portable-transfer.v1" and manifest["seed"]==9001
            and (manifest["runtimeSha256"],manifest["generation"])==(runtime["tarSha256"],runtime["generation"])
            and portable["format"]=="sobol.portable.v1" and pins["phase"]=="source-export-survived-sigkill"
            and sha(raw)==manifest["bundleSha256"]==pins["bundleSha256"]==rr["bundleSha256"]
            and sha((package/"manifest.json").read_bytes())==pins["manifestSha256"]==rr["manifestSha256"]
            and sha((package/"signer.pem").read_bytes())==pins["signerSha256"],"signed transfer pins differ")
    donor_signer=key_identity(package/"signer.pem")
    subprocess.run(["openssl","pkeyutl","-verify","-pubin","-inkey",package/"signer.pem","-rawin","-in",package/"manifest.json",
                    "-sigfile",package/"signature.bin"],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    roots,objects=verify_git(portable)
    snapshot=portable["snapshot"];origin=portable["officeOrigin"];native=pins["native"];seal=native["seal"];seal_sha=pins["sealDigest"]
    require(snapshot["digest"]==sha(canonical({k:v for k,v in snapshot.items() if k!="digest"})) and snapshot["scope"]=="subtree"
            and snapshot["root"] is None and origin["nativeDigest"]==seal["nativeDigest"]==snapshot["digest"]
            and origin["namespace"]==snapshot["sourceId"]==seal["sourceNamespace"] and origin["branchId"]==snapshot["source"]==seal["sourceBranch"]
            and manifest["cut"]["branchId"]==seal["sourceBranch"]==sd["scope"]["branchId"] and sd["scope"]["rootId"] is None
            and sd["scope"]["extent"]=="subtree" and origin["organizationId"]==seal["sourceOrg"]==sd["scope"]["organizationId"]
            and manifest["cut"]["commitSeq"]==origin["commitSeq"]==seal["sourceSeq"] < manifest["exportCommitSeq"]
            and manifest["cut"]["branchRevision"]==origin["branchRevision"]==snapshot["at"]==seal["sourceRev"]
            and origin["checkpointDigest"]==manifest["checkpoint"]["digest"]==seal["checkpointDigest"]
            and origin["checkpointId"]==manifest["checkpoint"]["id"]==seal["checkpointId"],"checkpoint, exported source or native seal differs")
    require(seal["schemaVersion"]=="sobol.cutover.retirement.v1" and seal["manifestDigest"]=="sha256:"+manifest["bundleSha256"]
            and rr["native"]==native and native["sealDigest"]==seal_sha=="sha256:"+sha(canonical(seal))
            and seal["target"]==native["target"]==target and target["schemaVersion"]=="sobol.cutover.target.v1"
            and seal["sourceAuthority"]==origin["authority"]!=target["authority"],"different authenticated native cutover or reservation")
    sdpre=sd["preRetireStatus"];sdpost=sd["postRestartStatus"]
    require(sdpre["authority"]==sdpost["authority"]==seal["sourceAuthority"] and sdpre["branch"]==sdpost["branch"]==seal["sourceBranch"]
            and sdpre["phase"]=="local" and sdpre["sealDigest"] is None
            and sdpre["generation"]==seal["sourceGeneration"]<native["retiredGeneration"]==sdpost["generation"]
            and sdpost["phase"]=="source-retired" and sdpost["sealDigest"]==seal_sha,"donor is not retired at the fenced generation")
    export_restart,retirement_restart=sd["exportRestart"],sd["restart"]
    for restart in (export_restart,retirement_restart):
        require(restart["signal"]=="SIGKILL" and restart["exitCode"]==-9 and
                all(type(restart[k]) is int and restart[k]>0 for k in ("stoppedPid","readyPid"))
                and restart["stoppedPid"]!=restart["readyPid"],"missing cold donor process transition")
    require(export_restart["readyPid"]==retirement_restart["stoppedPid"],
            "the donor recovered after export is not the donor later restarted after retirement")
    denial=sd["staleResume"];request=denial["request"];response=denial["response"]
    require(request["operation"]=="scope.resume" and request["input"]["scope"]==sd["scope"]
            and request["input"]["expected"]=={"activationGeneration":sdpost["generation"],"policyRevision":sdpost["policyRevision"],"branchRevision":sdpost["branchRevision"]}
            and ((response.get("_tag")=="Failure" and response.get("cause")==[{"_tag":"Fail","error":"BINDING_STALE"}])
                 or (response.get("_tag")=="Success" and (response.get("value") or {}).get("error",{}).get("code")=="BINDING_STALE")),
            "cold donor did not refuse this exact resume")
    old=sd["oldSession"]
    require(old["tool"]=="sobol_organization_get" and old["arguments"]=={"scope":sd["scope"],"args":{},"readPoint":{"mode":"live"}} and
            (old["response"].get("message")=="FORBIDDEN" or (old["response"].get("error") or {}).get("code")=="FORBIDDEN"),"retired observer retained access")
    asset=sd["gitAsset"]
    record,=[x for x in snapshot["entities"] if x["key"]=="clean-transfer-record" and x["origin"]==asset["recordOrigin"]]
    require(record["refs"]==[{"kind":"workspace-tree","oid":asset["tree"]}] and asset["tree"]==rr["gitTree"] and
            asset["tree"] in roots and objects[asset["tree"]]=="tree" and objects.get(asset["blob"])=="blob"
            and asset["afterRevision"]==asset["beforeRevision"]+1<=manifest["cut"]["branchRevision"],"different original Git history")
    src={o["oid"]:base64.b64decode(o["base64"], validate=True) for o in portable["objects"]}
    require(src[asset["tree"]]==b"100644 report.txt\0"+bytes.fromhex(asset["blob"]) and sha(src[asset["blob"]])==asset["sha256"]==rr["payloadSha256"],
            "the intended filename and copied recipient payload do not refer to the donor tree")
    stats=rr["restoredGraph"];restored=rr["restoreReceipt"];recv=rr["scope"]
    projection=graph(snapshot["entities"])
    require(stats["phase"]=="restored-native-semantic-graph" and stats["receipt"]==restored and restored["status"]=="succeeded"
            and restored["audit"]["operation"]=="state.restore" and restored["resultRef"]["scope"]==recv
            and stats["entities"]==len(projection) and stats["graphSha256"]==sha(canonical(projection))
            and stats["objectReferences"]==sum(len(v["refs"]) for v in projection.values())
            and stats["links"]==sum(len(v["links"]) for v in projection.values()) and stats["branchRevision"]==restored["resultRef"]["branchRevision"]
            and stats["executionState"]=="paused" and stats["resourceGroups"]==0 and stats["authorityCounts"]==
                {"activeWorkers":0,"fundingAuthorizations":0,"grants":0,"modelCharges":0}
            and rr["entityCount"]==manifest["entityCount"]==pins["entityCount"] and manifest["semanticSha256"]==pins["semanticSha256"],
            "restored paused native graph differs from the signed original")
    before,after,ack=rr["beforeActivation"],rr["afterActivation"],rr["activated"]
    post=rr["postActivationBranch"]
    require(before["phase"]=="restore-awaiting-cutover" and before["authority"]==after["authority"]==ack["authority"]==target["authority"]
            and before["branch"]==after["branch"]==recv["branchId"] and before["generation"]<ack["generation"]==after["generation"]
            and ack["phase"]==after["phase"]=="receiver-authorized" and ack["sealDigest"]==after["sealDigest"]==seal_sha
            and post["id"]==recv["branchId"] and post["organizationId"]==recv["organizationId"]
            and post["activationGeneration"]==after["generation"] and post["executionState"]=="paused","owner activation or its paused state is missing")
    verify_admissions(sd["admissions"],rr["admissions"],snapshot)
    closure_faults(rr["closureFaults"],portable,raw,roots,objects)
    return {"roleAssignments":{"donor":dj["id"],"receiver":rj["id"]},"donorManifestSigner":donor_signer,"entityCount":stats["entities"],"gitRoots":len(roots),"reachableObjects":len(objects),
            "restoredRelations":stats["links"],"restoredObjectReferences":stats["objectReferences"],
            "observations":["separate installed Linux machines","original manifest signature and native retirement seal","whole checkpoint and reachable Git closure",
                            "two rejected mutations published no target","paused restore followed by explicit owner activation","retired donor denied resume after cold restart"]}


def reject_controls(inputs,runtime,jobs,run,attempt,head):
    donor=f"h2-installed-donor-{attempt}/receipt.json"
    recipient=f"h2-installed-receiver-{attempt}/receipt.json"
    observed=read(inputs/donor)["observation"]
    disconnected_pid=max(observed["exportRestart"]["stoppedPid"],observed["restart"]["stoppedPid"])+1
    corruptions=[
        (donor,("observation","postRestartStatus","phase"),"local"),
        (donor,("observation","exportRestart","readyPid"),disconnected_pid),
        (donor,("observation","staleResume","request","operation"),"scope.pause"),
        (donor,("observation","preRetireStatus","generation"),-1),
        (donor,("observation","admissions","afterRetirement","walletCharges"),2),
        (donor,("observation","admissions","ordinaryRequest"),"f"*64),
        (donor,("observation","admissions","calibration","workOrderId"),"other-work"),
        (donor,("observation","admissions","calibration","activation"),"other-activation"),
        (recipient,("observation","admissions","afterActivation","nativeOrders"),1),
        (recipient,("observation","postActivationBranch","executionState"),"running"),
        (f"h2-cutover-source-{attempt}/source.json",("sealDigest",),"sha256:"+"0"*64),
        (f"h2-installed-receiver-{attempt}/runner-identity.json",("run",),"0"),
    ]
    tested=[]
    for name,pointer,replacement in corruptions:
        with tempfile.TemporaryDirectory(dir=inputs.parent) as work:
            clone=Path(work)/"inputs"
            shutil.copytree(inputs,clone,copy_function=os.link)
            path=clone/name;value=read(path);field=value
            for key in pointer[:-1]:
                field=field[key]
            require(field[pointer[-1]]!=replacement,"inert reviewer substitution")
            field[pointer[-1]]=replacement
            path.unlink()
            path.write_bytes(canonical(value))
            try:
                evidence(clone,runtime,jobs,run,attempt,head)
            except (ValueError,subprocess.CalledProcessError):
                tested.append(name+"#/"+"/".join(pointer))
            else:
                raise ValueError("reviewer accepted altered primary " + name)
    return tested


def frozen_identity(frozen,anchors,source):
    subject_pin, manifest_pin=anchors["subject"],anchors["manifest"]
    require(object_record(frozen/"manifest.json",manifest_pin)=={"format":"sobol.release-dossier/v1","subject":subject_pin,"receipts":[]},
            "different original frozen subject or populated manifest")
    subject=object_record(frozen/"subject.json",subject_pin)
    require(subject["profile"]==H2_PROFILE and subject["registry"]==sha((HERE.parents[2]/"ops/release/h2-registry.json").read_bytes()),
            "unexpected release registry")
    scope=subject["inputs"]["migrationScope"]
    require(object_record(frozen/"objects"/scope,scope)["source"]==source,"wrong source")
    return subject


def signed_review(frozen,args,anchors,release_origin):
    source=release_origin["source"]
    subject_pin=anchors["subject"]
    subject=frozen_identity(frozen,anchors,source)
    runtime,worker=validate_h2_delivery(frozen,subject["inputs"])
    run=int(os.environ["GITHUB_RUN_ID"]);attempt=int(os.environ["GITHUB_RUN_ATTEMPT"]);head=os.environ["GITHUB_SHA"]
    require(os.environ["GITHUB_REPOSITORY"]=="dimkk/sobol5" and re.fullmatch(r"[a-f0-9]{40}",head)
            and run>0 and attempt>0,"unexpected review invocation")
    jobs=read(args.inputs/"jobs.json")
    facts=evidence(args.inputs,runtime,jobs,run,attempt,head)
    rejected=reject_controls(args.inputs,runtime,jobs,run,attempt,head)
    source_files=[HERE/"review_lifecycle_transfer.py",HERE/"lifecycle_git.py",HERE.parent/"clean_lifecycle_transfer.py",
                  HERE.parent/"installed.py",HERE.parent/"handoff_host.py",HERE.parent/"start_cutover.sh",
                  HERE.parent/"rendezvous.py",HERE.parent/"fixtures/organization.fixture.v1.json"]
    test_inputs={str(f.relative_to(HERE.parent)):sha(f.read_bytes()) for f in source_files}
    role_files=[f"h2-installed-{role}-{attempt}/{name}" for role in ("donor","receiver") for name in ("receipt.json","runner-identity.json")]
    names=["jobs.json",*role_files,f"h2-cutover-source-{attempt}/source.json",f"h2-cutover-target-{attempt}/target.json",
           f"h2-cutover-activated-{attempt}/activated.json",*[f"h2-cutover-portable-{attempt}/"+name for name in
               ("portable.json","manifest.json","signer.pem","signature.bin")]]
    originals={k:sha((args.inputs/k).read_bytes()) for k in names}
    report={"format":"sobol.h2.clean-transfer-observation.v1","source":source,"subject":subject_pin,"criterion":CASE,"outcome":"pass",
            "verifierSource":head,"releaseOrigin":release_origin,"run":run,"attempt":attempt,"seed":9001,"inputs":test_inputs,"artifacts":originals,
            "confirmed":facts,"negativeControls":rejected}
    args.output.parent.mkdir(exist_ok=True,parents=True)
    require(not args.output.exists(),"output already exists")
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        stage=Path(temp)/"review";stage.mkdir()
        note=stage/"observation.json";note.write_bytes(canonical(report))
        idx=stage/(CASE+".index.json")
        idx.write_bytes(canonical({"format":"sobol.h2-execution.v1","subject":subject_pin,"source":source,"criterion":CASE,"installed":True,
            "runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],"seed":9001,
            "observations":[sha(note.read_bytes())],"counts":{"executed":1,"assertions":len(facts["observations"]),"failed":0,"skipped":0}}))
        key=Path(temp)/"private";public=stage/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",public],check=True)
        signer=key_identity(public);require(signer not in subject["producerKeys"],"reviewer also signed the build")
        trust=stage/"trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{signer:{"publicKey":public.read_text(),"criteria":[CASE]}}}))
        trust_pin=sha(trust.read_bytes())
        rec=stage/(CASE+".receipt.json")
        receipt=sign(frozen,subject_pin,H2_PROFILE,trust,trust_pin,signer,key,CASE,"pass",[idx],rec)
        pack=stage/"review.json"
        pack.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"source":source,"subject":subject_pin,
            "reviewer":signer,"trust":{"path":"trust.json","sha256":trust_pin},"evidence":{idx.name:sha(idx.read_bytes()),note.name:sha(note.read_bytes())},
            "receipts":{rec.name:receipt}}))
        result={"criterion":CASE,"outcome":"pass","review":sha(pack.read_bytes()),"trust":trust_pin,"receipt":receipt}
        stage.rename(args.output)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("frozen","inputs","output"):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        frozen,anchors,origin=verified_freeze(args.frozen,Path(work))
        print(json.dumps(signed_review(frozen,args,anchors,origin),sort_keys=True))
