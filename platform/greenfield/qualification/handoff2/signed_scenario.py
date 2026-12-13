"""Exercise signed repair and acceptance using native work, frozen artifacts and external reviewers."""
import base64
import contextlib
import hashlib
import json
import sqlite3
from pathlib import Path
import subprocess
import time
import uuid
import urllib.request

from execution_scenario import approve_bounded_command, observe_settlement, output_artifact
from handoff_host import branch_expected, canonical
from native_mcp import NoRedirect
from office_mcp_scenario import administrative_token, change_grant, owner_command, owner_browser, receive, request_id
from rendezvous import await_signal,owner_rpc,signal


def instance_key(value):
    segment=value.rsplit(".",1)[1]
    return base64.urlsafe_b64decode(segment + "="*(-len(segment)%4)).decode()


def identity(job,order):
    return {"workOrderId":order,"generation":job["generation"],"threadId":job["thread"],"runId":job["run"],
            "attemptId":job["attempt"],"nativeSessionId":job["native_session"]}


def continued_repair_ledger(database, order, prior, fixed, keeper, signed, issued, before, after):
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        jobs = db.execute("""SELECT j.thread,j.previous_thread,j.repair_marker,j.tree_oid,j.order_id,j.activation,
                    j.attempt,j.run,j.native_session,p.sealed_tree AS original_tree,
                    json_extract(j.repair_evidence,'$.report') AS signed_report
                FROM sobol_control_native_orders j JOIN sobol_control_native_orders p
                  ON p.thread=j.previous_thread AND p.order_id=j.order_id AND p.settled=1
                WHERE j.thread=? AND p.thread=? AND j.order_id=? AND j.activation=? AND j.settled=1""",
                (fixed["thread"],prior["thread"],order,issued["operationId"])).fetchall()
        physical = db.execute("""SELECT p.attempt,p.turn_attempt,p.work_order_id,p.session_id,p.generation,p.kind,
                    p.body_digest,c.settlement,j.thread,j.run
                FROM sobol_control_native_physical p JOIN sobol_control_native_orders j ON j.attempt=p.turn_attempt
                JOIN sobol_control_charges c ON c.attempt=p.attempt
                WHERE p.work_order_id=? ORDER BY p.rowid""",(order,)).fetchall()
        continuations = db.execute("""SELECT k.operation,k.attempt,p.turn_attempt,p.work_order_id,p.session_id,
                    p.body_digest,p.kind,c.settlement,j.thread,j.run
                FROM sobol_control_keeper_continuations k JOIN sobol_control_native_physical p ON p.attempt=k.attempt
                JOIN sobol_control_native_orders j ON j.attempt=p.turn_attempt
                JOIN sobol_control_charges c ON c.attempt=k.attempt WHERE k.operation=?""",(issued["operationId"],)).fetchall()
    if len(jobs)!=1 or len(continuations)!=1:
        raise AssertionError("The signed repair does not have exactly one issued job and guardian continuation")
    job = dict(jobs[0])
    raw = job.pop("signed_report")
    job["signedReportDigest"]="sha256:"+hashlib.sha256(canonical(json.loads(raw))).hexdigest()
    if (job["tree_oid"]!=job["original_tree"] or not job["tree_oid"] or job["repair_marker"]!=signed["receipt"]["resultRef"]["id"]
            or job["signedReportDigest"]!=signed["evidenceRef"]["digest"]):
        raise AssertionError("Native repair lost the signed original return or its sealed producer checkout")
    old=[p for p in physical if p["thread"]==prior["thread"] and p["turn_attempt"]==prior["attempt"]]
    new=[p for p in physical if p["thread"]==fixed["thread"] and p["turn_attempt"]==fixed["attempt"]]
    if (not old or not new or len(old)!=before["spent"] or len(physical)!=after["spent"]
            or len(old)+len(new)!=len(physical) or any(p["settlement"] is None for p in physical)):
        raise AssertionError("Canonical itemized physical spending did not carry forward on this exact order")
    continuation=dict(continuations[0])
    if (continuation["thread"]!=keeper["threadId"] or continuation["run"]!=keeper["runId"]
            or continuation["turn_attempt"]!=keeper["attemptId"]
            or continuation["work_order_id"]!=keeper["workOrderId"] or continuation["session_id"]!=keeper["nativeSessionId"]
            or continuation["kind"]!="primary" or continuation["settlement"] is None):
        raise AssertionError("The guardian's continued physical call is not the one consuming this signed resume")
    return {"issuedNativeJob":job, "guardianContinuation":continuation,
            "priorPhysicalAttempts":[dict(p) for p in old], "resumedPhysicalAttempts":[dict(p) for p in new]}


def blob(git_dir,bytes_,expected=None):
    if expected and hashlib.sha256(bytes_).hexdigest()!=expected:
        raise AssertionError("trusted owner artifact import received different bytes")
    return subprocess.check_output(["git","--git-dir",git_dir,"hash-object","-w","--stdin"],input=bytes_).decode().strip()


def finalize_signed_review(args, origin, bootstrap, owner, http, database, witness, scope, reviewer_id, record_args, read, *, expected_instance="opencode", fence_order_only=False):
    from advisor_scenario import native_office_actor
    from rendezvous import owner_rpc
    def command(operation, target, arguments):
        result = owner_rpc(args, origin, bootstrap, "Command", operation, {"scope": target,
            "requestId": request_id(), "expected": branch_expected(read, target), "args": arguments})
        if result["status"] not in {"succeeded", "running", "accepted"}:
            raise AssertionError(operation + " rejected finalizer preparation: " + str(result.get("error")))
        return result

    finalizer = command("workOrder.create", scope, {"title": "Publish the signed independent verdict",
        "description": witness.prompt + " Publish the single immutable, independently signed review.",
        "parentWorkOrderId": record_args["reviewWorkOrderId"], "assigneeId": reviewer_id, "priority": "normal",
        "criteria": {"kind": "ref", "ref": record_args["criteriaRef"]}})["resultRef"]["id"]
    local = {**scope, "rootId": finalizer, "extent": "subtree"}
    # The finalizer owns only this newly created order. In a concurrent
    # experiment, pause and resume exactly that leaf. A subtree fence would
    # deliberately invalidate the still-live advisor's original authority.
    fence = {**local, "extent": "self"} if fence_order_only else local
    command("scope.pause", fence, {"reason": "Pin the already signed finalization tuple before dispatch"})
    name = "sobol-review-finalization.json"
    document = canonical({"format": "sobol.review-finalization.v1", "args": record_args})
    stage = {"op": "control.stageInput", "scope": local, "expected": branch_expected(read, local), "requestId": request_id(),
             "workOrderId": finalizer, "reviewInputPath": name, "purpose": "review-finalization",
             "files": [{"path": name, "contentBase64": base64.b64encode(document).decode(), "executable": False}]}
    pin = owner_command(origin, owner, http, stage)
    if pin["inputs"][0]["digest"] != "sha256:" + hashlib.sha256(document).hexdigest() or owner_command(origin, owner, http, stage) != pin:
        raise AssertionError("installed reviewer finalizer did not pin the exact decision")
    owner_command(origin, owner, http, {"op":"delegation.fund", "branch": scope["branchId"], "request": request_id(),
                  "expected": branch_expected(read, scope)["branchRevision"], "order": instance_key(finalizer), "units": 4, "actions": []})
    assignment = {"scope": scope, "workOrderId": finalizer,
                  "start": lambda: command("scope.resume", fence, {"reason": "Publish this signed review with the existing reviewer budget"})}
    with native_office_actor(args, origin, bootstrap, database, witness, scope, "review-finalizer", assignment=assignment,
                             expected_instance=expected_instance) as actor:
        actor.grant(local, ["sobol:acceptance:record"])
        payload = {"scope": local, "expected": branch_expected(read, local), "requestId": request_id(), "args": record_args}
        payload, recorded, rejected = actor.call_sealed_review(payload)
        if recorded["status"] != "succeeded" or recorded["audit"]["actorRef"] != "native:" + actor.binding["threadId"]:
            raise AssertionError("the signed event was not finalized by the real native reviewer: " + str(recorded.get("error")))
        if actor.call("acceptance.record", payload) != recorded:
            raise AssertionError("the reviewer replay changed its canonical signed receipt")
        actor.revoke(local, ["sobol:acceptance:record"])
    evidence = {"phase": "native-signed-review-finalization", "decision": record_args["verdict"],
                "reviewerWorkOrderId": record_args["reviewWorkOrderId"], "reviewerId": reviewer_id, "workOrderId": finalizer,
                "signedEvidenceRef": record_args["signedEvidenceRef"], "tupleDigest": pin["inputs"][0]["digest"],
                "rejectedCommands":rejected, "command":payload, "receipt": recorded,"binding": actor.binding, "settlement": actor.settlement, "calls": actor.calls, "grants": actor.grants}
    args.verified.append(evidence)
    return recorded, evidence


def review_frozen_result(args, origin, bootstrap, owner, http, database, witness, scope, order,
                         slot, reviewer_id, input_bytes, criteria_draft, stage, producer,
                         physical, issued_plan, expected, read, send, run_order, request_review=None, *, expected_instance="opencode", fence_order_only=False):
    """Bind a native reviewer to the independent host's grade of one sealed Git result."""
    store=database.parents[2]/"artifacts.git"
    criteria=read("entity.get",scope,arguments={"entityId":order})["data"]["workOrder"]["criteriaRef"]
    request={"producerWorkOrderId":order,"artifactRef":physical["ref"],"criteriaRef":criteria}
    planned=request_review(request) if request_review else send("acceptance.request",scope,request)
    review_order=planned["resultRef"]["id"]
    send("workOrder.assign",scope,{"workOrderId":review_order,"assigneeId":reviewer_id})
    send("workOrder.update",scope,{"workOrderId":review_order,
          "description":witness.prompt+" Independently verify the frozen tally "+physical["ref"]["digest"]})
    reviewer=run_order(review_order)
    artifact_bytes=subprocess.check_output(["git","--git-dir",store,"cat-file","blob",physical["artifactOid"]])
    disclosed={"producer":identity(producer,order),"reviewer":identity(reviewer,review_order),
               "binding":{"workOrderId":order,"generation":producer["generation"],
                          "input":hashlib.sha256(input_bytes).hexdigest(),"artifact":hashlib.sha256(artifact_bytes).hexdigest(),
                          "criteria":hashlib.sha256(canonical(criteria_draft)).hexdigest(),
                          "plan":(issued_plan["planRef"]["digest"].removeprefix("sha256:") if request_review else
                                  hashlib.sha256(canonical({"steps":issued_plan["steps"]})).hexdigest())}}
    signal(args.rendezvous,"grade-"+slot+".json",{"native":disclosed,"artifactBase64":base64.b64encode(artifact_bytes).decode(),
             "database":str(database),"artifactOid":physical["artifactOid"],"workspaceTree":physical["workspaceTree"]})
    external=await_signal(args.rendezvous,"graded-"+slot+".json")
    report=external["verdict"]
    evidence=report["body"]["evidence"]
    if (report["body"]["binding"]!=disclosed["binding"] or evidence["producer"]!=disclosed["producer"]
            or evidence["reviewer"]!=disclosed["reviewer"] or report["body"]["decision"]!=expected):
        raise AssertionError("separate grader returned a different native tuple or observed outcome")
    if expected=="repair":
        png=base64.b64decode(external["pngBase64"],validate=True)
        asset=evidence["repair"]["assets"][0]
        if blob(store,png,asset["digest"].removeprefix("sha256:"))!=asset["oid"]:
            raise AssertionError("actual external PNG is not the asset bound to the signed rejection")
    receipt_oid=blob(store,canonical(report))
    criterion_oid=blob(store,canonical(criteria_draft),disclosed["binding"]["criteria"])
    app=next(x for x in stage["inputs"] if x["path"]=="app.mjs")
    command={"op":"review.submit","branch":scope["branchId"],"request":request_id(),
        "expected":branch_expected(read,scope)["branchRevision"],"order":instance_key(order),
        "result":instance_key(physical["ref"]["id"]),"criteria":instance_key(criteria["id"]),
        "key":str(uuid.uuid4()),"generation":producer["generation"],"expectedPlanRevision":issued_plan["planVersion"],
        "artifactOid":physical["artifactOid"],"criteriaOid":criterion_oid,"inputOid":app["oid"],"receiptOid":receipt_oid}
    native=owner_command(origin,owner,http,command)
    ref={"id":native["eventId"],"digest":"sha256:"+hashlib.sha256(canonical(report)).hexdigest()}
    if native["receiptRef"]!=ref["digest"] or native["decision"]!=expected:
        raise AssertionError("native review writer changed the independently signed proof")
    decision,finalization=finalize_signed_review(args,origin,bootstrap,owner,http,database,witness,scope,reviewer_id,
        {**request,"reviewWorkOrderId":review_order,"signedEvidenceRef":ref,"verdict":"accepted" if expected=="accepted" else "rejected"},read,
        expected_instance=expected_instance, fence_order_only=fence_order_only)
    resolved=read("acceptance.get",scope,arguments={"acceptanceId":decision["resultRef"]["id"]})["data"]["decision"]
    if resolved["mode"]!="independent" or resolved["independence"]!="verified":
        raise AssertionError("Office could not recover the independent signed decision")
    witness.routes.pop(review_order,None)
    retained=None
    if request_review:
        from repair_scenario import retain_bytes
        retained=retain_bytes(args,artifact_bytes,"mjs",physical["artifactOid"])
        args.verified.append({"phase":"E2E-01.S13" if slot=="a" else "E2E-01.S18",
            "slot":slot,"signerSha256":external["reviewerKeySha256"],"frozenDecision":report,
            "signedEvidenceRef":ref,"pngSha256":evidence["viewportSha256"],"retainedArtifact":retained})
    return {"producer":disclosed["producer"],"reviewer":disclosed["reviewer"],"evidenceRef":ref,
            "artifactRef":physical["ref"],"retainedArtifact":retained,"criteriaRef":criteria,"receipt":decision,"nativeFinalization":finalization,"reviewed":resolved,
            "pngSha256":evidence["viewportSha256"],"verifierSha256":external["reviewerKeySha256"],
            "nativeCommand":command,"binding":disclosed["binding"]}


def repair_and_review(args,origin,secret,database,mcp,name,read,witness,scope,order,ids,inputs,stage,prior,product,plan,draft,session_id,all_permissions,*,surface,fresh=None,transfer_base=None):
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    owner=administrative_token(origin,secret,http)
    def send(op,scope,input_args):
        payload={"scope":scope,"requestId":request_id(),"expected":branch_expected(read,scope),"args":input_args}
        reply=mcp.post("tools/call", {"name":name(op),"arguments":payload})
        result=reply.get("structuredContent")
        if reply.get("isError") or not isinstance(result,dict) or result.get("error"):
            fault=result.get("error") if isinstance(result,dict) else None
            code=fault.get("code") if isinstance(fault,dict) else None
            safe={"STALE_REVISION","GENERATION_CHANGED","POLICY_CHANGED","FORBIDDEN","MODEL_NOT_ALLOWED",
                  "BINDING_STALE","BRANCH_NOT_PAUSED","INSUFFICIENT_BUDGET","EXTERNAL_EFFECT_UNRESOLVED",
                  "SCOPE_MISMATCH","INVALID_ARGUMENT","CRITERIA_CHANGED","ARTIFACT_CHANGED"}
            args.verified.append({"phase":"reviewer-setup-refused","operation":op,
                "errorCode":code if isinstance(code,str) and code in safe else None})
            raise AssertionError("native reviewer setup refused")
        return result
    store=database.parents[2]/"artifacts.git"
    def run_order(subject):
        local={**scope,"rootId":subject,"extent":"self"}
        if send("scope.pause",local,{"reason":"Bind the independent review attempt"})["status"]!="succeeded":
            raise AssertionError("native reviewer could not enter its explicit pause")
        issued=send("scope.resume",local,{"reason":"Run the original independent review task"})
        return observe_settlement(database,subject,issued["operationId"],time.monotonic()+150,require_seal=True)

    parent = read("entity.get", scope, arguments={"entityId": order})["data"]["workOrder"]["parentWorkOrderId"]
    keeper = ids["keeper_product"]
    @contextlib.contextmanager
    def keeper_task(title, criteria):
        from advisor_scenario import native_office_actor
        def write(op, target, arguments):
            receipt = owner_rpc(args, origin, secret, "Command", op, {"scope": target, "requestId": request_id(),
                "expected": branch_expected(read, target), "args": arguments})
            if receipt["status"] not in {"succeeded", "running", "accepted"}:
                raise AssertionError(op + " refused keeper preparation: " + str(receipt.get("error")))
            return receipt
        controller = write("workOrder.create", scope, {"title": title,
            "description": witness.prompt + " " + title,
            "priority": "normal", "assigneeId": keeper, "parentWorkOrderId": parent,
            "criteria": {"kind": "ref", "ref": criteria}})["resultRef"]["id"]
        local = {**scope, "rootId": controller, "extent": "subtree"}
        write("scope.pause", local, {"reason": "Bind the product keeper to its limited native task"})
        owner_command(origin, owner, http, {"op": "delegation.fund", "branch": scope["branchId"], "request": request_id(),
            "expected": branch_expected(read, scope)["branchRevision"], "order": instance_key(controller), "units": 4, "actions": []})
        assignment = {"scope": scope, "workOrderId": controller, "start": lambda: write("scope.resume", local,
            {"reason": "Admit the separately bound task of the product guardian"})}
        with native_office_actor(args, origin, secret, database, witness, scope, "keeper", assignment=assignment) as actor:
            yield actor, local

    def request_review(slot, request):
        with keeper_task("Request an independent review of the sealed result",request["criteriaRef"]) as (actor,local):
            actor.grant(local, ["sobol:read", "sobol:acceptance:request"])
            payload = {"scope": local, "expected": branch_expected(read, local), "requestId": request_id(), "args": request}
            payload, result = actor.call_fresh("acceptance.request", payload)
            if result["status"] != "succeeded" or result["audit"]["actorRef"] != "native:" + actor.binding["threadId"]:
                raise AssertionError("the physically bound keeper could not request review for its direct child: " + str(result.get("error")))
            if actor.call("acceptance.request", payload) != result:
                raise AssertionError("replaying the keeper's request changed the committed review order")
            actor.revoke(local, ["sobol:read", "sobol:acceptance:request"])
        args.verified.append({"phase": "E2E-01.S12" if slot=="a" else "E2E-01.S17", "keeperId": keeper,
            "issuerWorkOrderId": parent, "keeperWorkOrderId": local["rootId"], "producerWorkOrderId": order, "request": request, "command":payload,
            "receipt": result, "binding": actor.binding, "settlement": actor.settlement, "calls": actor.calls, "grants": actor.grants})
        return result

    def review(slot,producer,physical,issued_plan,expected):
        return review_frozen_result(args,origin,secret,owner,http,database,witness,scope,order,slot,ids["reviewer_"+slot],
            inputs["app.mjs"],draft["args"]["criteria"]["draft"],stage,producer,physical,issued_plan,expected,
            read,send,run_order,request_review=lambda request:request_review(slot,request))
    first=review("a",prior,product,plan,"repair")
    args.verified.append({"phase":"E2E-01.S14",**{k:first["nativeFinalization"][k] for k in ("reviewerId","signedEvidenceRef","tupleDigest","command","rejectedCommands","receipt","binding","calls")}})
    args.verified.append({"phase":"actual-independent-first-review","receipt":first["receipt"]["operationId"],
                          "record":first["evidenceRef"],"png":first["pngSha256"]})
    changes=[{"id":"fix-increment","text":"Restore one hit per canvas click",
              "verify":"Use two independent browser clients, restart Node and verify both identities and totals."}]
    historic={"mode":"at","branchId":scope["branchId"],"commitSeq":first["receipt"]["commitSeq"]}
    original_plan=read("plan.get",scope,historic,{"workOrderId":order})["data"]
    if original_plan!=plan:
        raise AssertionError("the first signed verdict no longer resolves to its original issued plan")
    from native_plan_witness import record_first,match_office
    from repair_worker_witness import EDIT, REPORT, READ, forbidden_marker, hashes, scripted_repair, verify_worker
    from repair_resume_witness import await_repair_admission, resume_snapshot
    with (contextlib.nullcontext(fresh["armed"]) if fresh is not None else forbidden_marker(args.output)) as (denied_command,ledger):
        work,trace,preview=scripted_repair(order,first,denied_command)
        handler,repair_plan=record_first(order,changes,2,work,preview=preview)
        from physical_request_witness import PhysicalRequestWitness
        wire_evidence=[]
        progress={"phase":"installed-signed-repair-resume","producerWorkOrderId":order,
                  "priorProducer":identity(prior,order),"providerReservations":wire_evidence,"signedReturnId":first["receipt"]["resultRef"]["id"]}
        args.verified.append(progress)
        wire=PhysicalRequestWitness(database,order,witness,wire_evidence)
        witness.routes[order]=wire.receive(handler)
        try:
            target = {**scope,"rootId":order,"extent":"self"}
            if send("scope.pause",target,{"reason":"Retain the signed repair return on its original producer"})["status"]!="succeeded":
                raise AssertionError("the returned producer could not enter its explicit pause")
            def allowance():
                return owner_command(origin,owner,http,{"op":"delegation.inspect","branch":scope["branchId"],"order":instance_key(order)})
            before=allowance()
            progress["allowanceBefore"]=before
            model_id="t3."+hashlib.sha256(canonical(["opencode",prior["model"]])).hexdigest()
            with keeper_task("Resume the signed repair within the builder's original allowance", first["criteriaRef"]) as (actor,local):
                actor.grant(local,["sobol:read","sobol:control","sobol:model:select:"+model_id])
                payload={"scope":target,"expected":branch_expected(read,target),"requestId":request_id(),
                    "args":{"reason":"Resume the independently returned work with the original model and remaining allowance"}}
                payload,issued=actor.call_fresh("scope.resume",payload,guard_scope=local)
                if issued["status"] not in {"accepted","running","succeeded"} or issued["audit"]["actorRef"]!="native:"+actor.binding["threadId"]:
                    raise AssertionError("the live keeper could not resume its returned delegated work: "+str(issued.get("error")))
                progress.update({"keeperBinding":actor.binding,"acceptedOperationId":issued["operationId"],"keeperWorkOrderId":local["rootId"]})
                # The product requires a live issuer until the child owns its native grant.
                # Complete the guardian's paid response before asking the child to become terminal.
                deadline=time.monotonic()+150
                sealed_prior={**prior,"sealed_tree":product["workspaceTree"]}
                admitted=await_repair_admission(database,order,issued["operationId"],sealed_prior,first,actor.binding,progress,deadline)
            progress["keeperSettlement"]=actor.settlement
            approvals={cmd:[] for cmd in (REPORT,READ,EDIT)}
            def approve(row):
                # Only the actual positive tool for the current physical call may receive native approval.
                current={2:REPORT,3:READ,5:EDIT}.get(len(trace))
                if current and not approvals[current]:
                    approve_bounded_command(args,origin,secret,row,current,approvals[current])
            fixed=observe_settlement(database,order,issued["operationId"],deadline,approve)
            if any(fixed[k]!=admitted[k] for k in ("thread","run","attempt","native_session")):
                raise AssertionError("terminal signed repair does not belong to the independently observed admitted grant")
            after=allowance()
            if (before["units"]!=12 or after["units"]!=12 or before["parentOrderId"]!=parent or after["parentOrderId"]!=parent or
                    after["spent"]-before["spent"]!=len(repair_plan["requests"]) or before["available"]-after["available"]!=len(repair_plan["requests"]) or
                    fixed["attempt"]==prior["attempt"] or not fixed["native_session"]):
                raise AssertionError("the keeper renewed the child's allowance or lost its independent physical continuation")
            repair_ledger = continued_repair_ledger(database,order,prior,fixed,{**actor.binding,"workOrderId":local["rootId"]},
                                             first,issued,before,after)
            deliveries = [call for call in actor.calls if "scopeResumeDelivery" in call]
            if (len(deliveries) != 1 or deliveries[0]["physicalRequestSha256"] != repair_ledger["guardianContinuation"]["body_digest"]
                    or json.loads(deliveries[0]["scopeResumeDelivery"]["result"]["content"]) != issued):
                raise AssertionError("guardian's receiving HTTP request differs from the one-off native reserve")
            args.verified.append({"phase":"E2E-01.S15","keeperId":keeper,"keeperWorkOrderId":local["rootId"],"producerWorkOrderId":order,
                "command":payload,"receipt":issued,"signedEvidenceRef":first["evidenceRef"],"signedReturnId":first["receipt"]["resultRef"]["id"],
                "nativeLedger":repair_ledger,
                "keeperBinding":actor.binding,"calls":actor.calls,"grants":actor.grants,"settlement":actor.settlement,
                "priorProducer":identity(prior,order),"continuedProducer":identity(fixed,order),"before":before,"after":after})
        finally:
            if progress.get("acceptedOperationId"):
                try:
                    progress["lastOwnerObservation"]=resume_snapshot(database,order,progress["acceptedOperationId"])
                except sqlite3.Error as error:
                    progress["finalSnapshotError"]=type(error).__name__
            witness.routes.pop(order,None)
        fixture=json.loads(Path(__file__).with_name("organization.fixture.v1.json").read_bytes())
        measured=wire.verify(fixture,request_count=7)
        args.verified.extend(wire_evidence)
        witness_result=verify_worker(args,database,fixed,order,trace,denied_command,ledger)
        if len(trace)!=6 or any("fault" in entry for entry in trace):
            raise AssertionError("producer's stock model did not consume signed repair and make the scoped edit")
    good=Path(__file__).with_name("shared-canvas.mjs").read_bytes()
    after=output_artifact(args,database,order,scope,fixed["thread"],read,good,repair=True)
    second_plan=match_office(read,scope,order,repair_plan,database=database,physical=measured)
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        prior_reports=[json.loads(raw)["record"] for raw, in db.execute(
            "SELECT payload_json FROM orchestration_events WHERE aggregate_kind='sobol-office-review' AND correlation_id=?",(order,))]
        if not any(r["receipt"]["body"]["decision"]=="repair" and
                r["receipt"]["body"]["binding"]["artifact"]==product["ref"]["digest"].removeprefix("sha256:") for r in prior_reports):
            raise AssertionError("native decision ledger is missing the immutable signed first rejection")
        accepted=[r for r in prior_reports if r["receipt"]["body"]["decision"]=="accepted" and
                  r["receipt"]["body"]["binding"]["artifact"]==after["ref"]["digest"].removeprefix("sha256:")]
        if accepted:
            raise AssertionError("repair candidate was marked accepted before reviewer B")
    args.verified.append({"phase":"E2E-01.S16","producerWorkOrderId":order,"repairAttempt":identity(fixed,order),
        "signedRejection":first["evidenceRef"],"repairedPlan":second_plan,"physicalPlan":repair_plan,
        "worker":witness_result,"requests":trace,"physicalRequestSha256":[event["bodySha256"] for event in measured],
        "artifact":after["ref"],"accepted":bool(accepted),"grading":after["observed"]})
    final=review("b",fixed,after,second_plan,"accepted")
    args.verified.append({"phase":"E2E-01.S19",**{k:final["nativeFinalization"][k] for k in ("reviewerId","signedEvidenceRef","tupleDigest","command","rejectedCommands","receipt","binding","calls")}})
    fixed_cut={"mode":"at","branchId":scope["branchId"],"commitSeq":final["receipt"]["commitSeq"]}
    surface.prepare("S20","organization.get",scope)
    fixed_result=surface.invoke("S20","organization.get",{"scope":scope,"readPoint":fixed_cut,
        "args":{"includeInactive":True},"page":{"limit":200}})
    if fixed_result["readPoint"]["commitSeq"]!=fixed_cut["commitSeq"] or fixed_result["readPoint"]["branchId"]!=scope["branchId"]:
        raise AssertionError("the selected surface did not return the final signed decision cut")
    args.verified.append({"phase":"E2E-01.S20","variant":surface.variant,"readPoint":fixed_result["readPoint"],
                          "archiveDecisionRef":final["evidenceRef"],"organization":fixed_result["data"]})

    if (final["verifierSha256"]==first["verifierSha256"] or final["artifactRef"]==first["artifactRef"] or
            final["reviewer"]["nativeSessionId"]==first["reviewer"]["nativeSessionId"]):
        raise AssertionError("independent terminal review reused prior signer, product or native reviewer session")
    if fresh is not None:
        from repair_scenario import terminal_channels
        terminal_channels(args,origin,secret,scope,fixed_cut,fixed_result,surface,mcp,name,database)
        return {"phase":"signed-repair-world","rejection":first,"acceptance":final}
    def owner_read(op,sub,point=None,arguments=None):
        return owner_rpc(args,origin,secret,"Query",op,{"scope":sub,"args":arguments or {},"readPoint":point or {"mode":"live"}})
    def owner_write(op,sub,arguments):
        return owner_rpc(args,origin,secret,"Command",op,{"scope":sub,"args":arguments,
                         "requestId":request_id(),"expected":branch_expected(owner_read,sub)})
    past={"mode":"at","branchId":scope["branchId"],"commitSeq":stage["commitSeq"]}
    if not transfer_base or transfer_base["request"]["args"]["fromReadPoint"] != past:
        raise AssertionError("the transfer target lost its original staged-input checkpoint")
    frozen=transfer_base["receipt"]
    checkpoint={k:frozen["resultRef"][k] for k in ("id","digest")}
    fork=owner_write("branch.fork",scope,{"checkpointRef":checkpoint,"name":"Independent accepted-result target",
                       "initialState":"paused","continuation":"portable"})
    target=fork["resultRef"]["scope"]
    a=final["receipt"]["resultRef"]
    acceptance={k:a[k] for k in ("id","digest")}
    selected={"targetScope":target,"sourceScope":scope,"workOrderId":order,"artifactRef":final["artifactRef"],
              "acceptanceRef":acceptance,"reviewerIdentityRef":final["reviewed"]["reviewerIdentityRef"]}
    with owner_browser(args,origin,secret,decision=selected) as viewer:
        visual=receive(viewer)["visual"]
        if viewer.wait(timeout=30) or not visual["shots"]:
            raise AssertionError("installed Office did not render the signed independent result provenance")
    source_point={"mode":"at","branchId":scope["branchId"],"commitSeq":final["receipt"]["commitSeq"]}
    transfer=owner_write("result.transfer",target,{"source":{"scope":scope,"readPoint":source_point},"artifactRef":final["artifactRef"],
                 "acceptanceRef":acceptance,"criteriaRef":final["criteriaRef"],"targetParentId":None})
    if transfer["status"]!="succeeded":
        raise AssertionError("native owner could not transfer the independently accepted artifact")
    moved={k:transfer["resultRef"][k] for k in ("id","digest")}
    imported=owner_read("artifact.get",target,arguments={"artifactRef":moved})["data"]["artifact"]
    if imported["producerWorkOrderId"]!=order or imported["acceptanceIds"]:
        raise AssertionError("cross-branch import laundered the identity of the producer or reviewer")
    def provision(op,permissions):
        policy=owner_read("capabilities.get",scope)["data"]["policyRevision"]
        return change_grant(origin,owner,http,session_id,scope,policy,op,permissions)
    provision("control.revoke",all_permissions)
    observer=["sobol:read","sobol:history:read","sobol:evidence:read"]
    from resource_scenario import exercise_generation_close, exercise_resources
    def generation():
        return branch_expected(owner_read,scope)["activationGeneration"]
    def stimulus():
        # Change the page-one summary even when the new key sorts later.
        # This observer shares the subsequent cold-transfer donor. An extra
        # draft order here would be real pending work at whole-branch resume.
        before=branch_expected(owner_read,scope)
        receipt=owner_write("structure.change",scope,{
            "action":"create_module","name":"Directed resource observation",
            "parentId":ids["org"],"guardianId":ids["advisor"]})
        if (receipt.get("status")!="succeeded" or receipt["audit"]["operation"]!="structure.change"
                or not receipt["resultRef"]["id"]):
            raise AssertionError("independent owner did not commit the observer module")
        after=branch_expected(owner_read,scope)
        if (before["activationGeneration"]!=after["activationGeneration"] or
                before["policyRevision"]!=after["policyRevision"] or after["branchRevision"]<=before["branchRevision"]):
            raise AssertionError("subscription stimulus changed authority or did not advance the branch")
        return receipt
    def pause():
        return owner_write("scope.pause",{**scope,"rootId":ids["research"],"extent":"subtree"},
                    {"reason":"Hold the distinct research module while the independent observer records a live state change"})
    # operation.get is principal-scoped even for an observer allowed to read
    # the public verdict. The checkpoint was issued and replayed by this MCP
    # client. The acceptance command belongs to the separate native finalizer.
    if (frozen["audit"]["channel"]!="mcp" or frozen["audit"]["actorRef"]==final["receipt"]["audit"]["actorRef"]
            or frozen["operationId"]==final["receipt"]["operationId"]):
        raise AssertionError("independent operation subjects were not distinct")
    subjects={"entityId":order,"operationId":frozen["operationId"],
              "privateOperationId":final["receipt"]["operationId"],"expectedOperation":frozen,
              "checkpointId":checkpoint["id"],"artifactRef":final["artifactRef"],"acceptanceId":acceptance["id"]}
    grant=lambda:provision("control.grant",observer)
    revoke=lambda:provision("control.revoke",observer)
    resources=exercise_resources(origin,mcp,scope,subjects,grant,revoke,stimulus,foreign_scope=target,primary=args.verified)
    exercise_generation_close(mcp,scope,subjects,grant,revoke,pause,generation,args.verified)
    return {"phase":"signed-native-repair-and-acceptance","initial":first,"final":final,
            "crossBranchTransfer":{"receipt":transfer,"artifact":imported,"sourceAcceptance":acceptance,"independentViews":visual},
            "resources":resources,
            "actualNativeRepairRequests":trace,"repaired":after["ref"]}


def reattest_receiver(args,origin,secret,owner,http,scope,state,read,record):
    archive=record["independentlyAccepted"]
    source_cmd=archive["nativeCommand"]
    git_dir=state/"artifacts.git"
    def content(oid):
        return subprocess.check_output(["git","--git-dir",git_dir,"cat-file","blob",oid])
    native_receipt=content(source_cmd["receiptOid"])
    raw=content(source_cmd["artifactOid"])
    if (archive["proofRef"]["digest"]!="sha256:"+hashlib.sha256(native_receipt).hexdigest() or
            hashlib.sha256(raw).hexdigest()!=archive["binding"]["artifact"]):
        raise AssertionError("received run, signed tuple or archived Git product changed")
    binding={"format":"sobol.office.managed-reattest.v1","checkpoint":archive["nativeDigest"],
             "sourceReceiptDigest":archive["proofRef"]["digest"],"sourceSigner":"verifier:"+archive["nativeVerifierSha256"],
             "sourceDecisionOrigin":archive["sourceDecisionOrigin"],"receiverBranch":scope["branchId"],
             "manifestDigest":"sha256:"+record["bundleSha256"]}
    signal(args.rendezvous,"regrade.json",{"reattest":binding,"artifactBase64":base64.b64encode(raw).decode()})
    opinion=await_signal(args.rendezvous,"regraded.json")
    proof=opinion["receipt"]
    if (proof["body"]["binding"]!=archive["binding"] or proof["body"]["decision"]!="accepted" or
            proof["body"]["evidence"]["reattest"]!=binding or opinion["verifierSha256"]==archive["nativeVerifierSha256"] or
            proof["body"]["evidence"]["observations"]["afterRestart"]!=[2,2]):
        raise AssertionError("fresh receiver grader did not independently reattest the exact archived success")
    local_oid=blob(git_dir,canonical(proof))
    command={**source_cmd,"op":"review.reattest","branch":scope["branchId"],"request":request_id(),
             "expected":branch_expected(read,scope)["branchRevision"],"checkpoint":archive["nativeDigest"],
             "sourceReceiptOid":source_cmd["receiptOid"],"receiptOid":local_oid}
    result=owner_command(origin,owner,http,command)
    if owner_command(origin,owner,http,command)!=result:
        raise AssertionError("native restored reattestation duplicated its original witness")
    return {"phase":"independent-fresh-host-replay-and-reattest","sourceDecisionOrigin":archive["sourceDecisionOrigin"],
            "sourceReceiptSha256":archive["proofRef"]["digest"],"receiverReceiptSha256":hashlib.sha256(canonical(proof)).hexdigest(),
            "sourceVerifier":archive["nativeVerifierSha256"],"receiverVerifier":opinion["verifierSha256"],
            "observations":proof["body"]["evidence"]["observations"],"native":result}
