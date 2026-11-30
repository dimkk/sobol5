"""Submit the delayed real business receipt against its original native tool request."""
import contextlib
import hashlib
import sqlite3
import time

from handoff_host import canonical
from office_mcp_scenario import request_id
import rendezvous


def ask_for_receipt(request, business_id):
    tool = next((entry["function"] for entry in request["tools"] if entry["function"]["name"]=="question"),None)
    if not tool or "questions" not in tool.get("parameters",{}).get("properties",{}):
        raise AssertionError("stock managed OpenCode did not offer its native question tool")
    question = "What is the independent external receipt for "+business_id+"?"
    return {"name":tool["name"],"arguments":{"questions":[{"header":"External receipt","question":question,
                "options":[{"label":"Still pending","description":"The independent endpoint has not yet acknowledged."}]}]}},question


def native_order(database, order, activation):
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows = db.execute("""SELECT j.thread,j.run,j.attempt,j.native_session,j.provider_session,
              j.settled,j.sealed_tree,r.status AS run_status,t.status AS attempt_status
              FROM sobol_control_native_orders j
              LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
              LEFT JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run
              WHERE j.order_id=? AND j.activation=?""",(order,activation)).fetchall()
    if len(rows)>1:
        raise AssertionError("native late tool request belongs to multiple worker admissions")
    return dict(rows[0]) if rows else {}


def await_question(args,origin,bootstrap,database,order,activation,question_text,approve):
    until = time.monotonic()+150
    while time.monotonic()<until:
        job = native_order(database,order,activation)
        if job.get("thread") and job.get("attempt"):
            if job["run_status"] in {"interrupted","failed","cancelled","completed"}:
                raise AssertionError("real source worker ended before opening its external-receipt question")
            if not question_text:
                approve(job)
            if question_text:
                projection = rendezvous.public_rpc(args,origin,bootstrap,"orchestration.getThreadProjection",{"threadId":job["thread"]})
                pending = {r["id"]:r for r in projection["runtimeRequests"] if r["status"]=="pending" and r["kind"]=="user_input"}
                for event in projection["turnItems"]:
                    if event.get("type")!="user_input_request" or event.get("runId")!=job["run"] or event.get("requestId") not in pending:
                        continue
                    questions = [q for q in event["questions"] if q["question"]==question_text[0]]
                    native_ref = event.get("nativeItemRef") or {}
                    request = pending[event["requestId"]]
                    if (native_ref.get("driver")!="opencode" or native_ref.get("strength")!="strong" or not native_ref.get("nativeId")
                            or native_ref!=request.get("nativeRequestRef") or not event.get("providerTurnId")
                            or event["providerTurnId"]!=request.get("providerTurnId") or not job["native_session"]):
                        continue
                    if len(questions)==1 and questions[0]["id"]:
                        return job, {"thread":job["thread"],"run":job["run"],"attempt":job["attempt"],
                                "requestId":event["requestId"],"turnItemId":event["id"],"questionId":questions[0]["id"],
                                "question":question_text[0],"beforePause":"pending","workOrder":order,"activation":activation,
                                "providerTurnId":event["providerTurnId"],"nativeRequestRef":native_ref,
                                "nativeSessionSha256":hashlib.sha256(job["native_session"].encode()).hexdigest()}
        time.sleep(.2)
    raise TimeoutError("native provider did not expose the outstanding qualified tool response")


def await_stopped(database, order, activation):
    until = time.monotonic()+100
    while time.monotonic()<until:
        job = native_order(database,order,activation)
        terminal = {"completed","failed","cancelled","interrupted","rolled_back"}
        if job.get("settled") and job.get("sealed_tree") and job["run_status"] in terminal and job["attempt_status"] in terminal:
            return job
        time.sleep(.15)
    raise TimeoutError("paused work order retained unsettled liability or an unsealed original session")


def verify_native_refusal(response, command, status):
    cause = response.get("cause")
    if response.get("_tag")!="Failure" or not isinstance(cause,list) or len(cause)!=1 or cause[0].get("_tag")!="Fail":
        raise AssertionError("old native tool response lacks its terminal-request error")
    error = cause[0].get("error",{})
    reason = "Runtime request "+command["requestId"]+" is "+status+"."
    if (error.get("_tag")!="OrchestrationV2DispatchCommandError" or error.get("commandId")!=command["commandId"]
            or error.get("commandType")!="runtime-request.respond" or error.get("detail")!=reason):
        raise AssertionError("a different native failure cannot attest to the retired tool request")


def verify_retired_result(proof, signed_effect):
    """Regrade the donor's independent observations against the signed source manifest."""
    pending = signed_effect["lateTool"]
    if proof["pendingBeforePause"]!=pending or pending["nativeSessionSha256"]!=signed_effect["sessionFingerprints"]["nativeWorker"]:
        raise AssertionError("the late response refers to a different issued worker")
    old = proof["terminalResult"]
    request, item = old["request"], old["turnItem"]
    native_ref = pending["nativeRequestRef"]
    if (request["id"]!=pending["requestId"] or request["status"]!="cancelled" or request["kind"]!="user_input"
            or native_ref.get("strength")!="strong" or native_ref.get("driver")!="opencode" or not native_ref.get("nativeId")
            or request["nativeRequestRef"]!=native_ref or item["nativeItemRef"]!=native_ref
            or request["providerTurnId"]!=pending["providerTurnId"] or item["providerTurnId"]!=request["providerTurnId"]
            or item["threadId"]!=pending["thread"] or item["runId"]!=pending["run"] or item["id"]!=pending["turnItemId"]
            or item["requestId"]!=request["id"] or proof["terminalResultAfter"]!=old):
        raise AssertionError("the late answer did not retain the original cancelled stock question")
    physical = signed_effect["physical"]
    receipt = proof["lateTransport"]
    answer = canonical(physical["businessReceipts"][0])
    digest = hashlib.sha256(answer).hexdigest()
    command = proof["submitted"]
    if (physical["uniqueEffects"]!=1 or physical["deliveries"]!=1 or proof["externalAfter"]!=physical
            or receipt["response"]!=physical["businessReceipts"][0] or receipt["businessId"]!=physical["operationId"]
            or receipt["releasedNs"]<=receipt["originalPeerClosedNs"] or receipt["responseSha256"]!=digest
            or command["type"]!="runtime-request.respond" or command["threadId"]!=pending["thread"]
            or command["requestId"]!=request["id"] or command["answers"]!={pending["questionId"]:answer.decode()}
            or proof["answerSha256"]!=digest):
        raise AssertionError("the retired response does not carry the sole original business receipt")
    calls = proof["modelRequestDigestsBefore"]
    if (not calls or calls!=proof["modelRequestDigestsAfter"] or proof["sourceAdmissionsAfter"]!=proof["sourceAdmissions"]
            or hashlib.sha256(canonical(calls)).hexdigest()!=proof["physicalModelRequestHistorySha256"]):
        raise AssertionError("retired response changed the original admissions, wallet or model dispatches")
    verify_native_refusal(proof["nativeRefusal"],command,request["status"])


def submit_to_closed_request(args,origin,bootstrap,state,scope,effect):
    from transfer_surface import admission_snapshot
    pending = effect["lateTool"]
    initial = admission_snapshot(state,scope["branchId"])
    provider_before = list(args.source_provider_digests())
    receipt = args.late_tool_response()
    worker = native_order(state/"t3/userdata/statev2.sqlite",pending["workOrder"],pending["activation"])
    if (not worker.get("native_session") or worker["thread"]!=pending["thread"] or worker["attempt"]!=pending["attempt"]
            or hashlib.sha256(worker["native_session"].encode()).hexdigest()!=pending["nativeSessionSha256"]):
        raise AssertionError("the delayed response is not bound to the original worker's native session")

    def projection(exchange):
        reply = exchange("orchestration.getThreadProjection",{"threadId":pending["thread"]})
        if reply.get("_tag")!="Success":
            raise AssertionError("original native T3 tool projection could not be read")
        result = reply["value"]
        requests = [r for r in result["runtimeRequests"] if r["id"]==pending["requestId"]]
        items = [e for e in result["turnItems"] if e["id"]==pending["turnItemId"] and e["runId"]==pending["run"]]
        if len(requests)!=1 or len(items)!=1 or items[0]["requestId"]!=pending["requestId"]:
            raise AssertionError("old native session no longer resolves its exact original question")
        return {"request":requests[0],"turnItem":items[0]}

    with rendezvous.owner_rpc_channel(args,origin,bootstrap) as exchange:
        old = projection(exchange)
        if old["request"]["status"]!="cancelled":
            raise AssertionError("old native question was not cancelled by the source pause")
        value = canonical(receipt["response"]).decode()
        command = {"type":"runtime-request.respond","commandId":request_id(),"threadId":pending["thread"],
                   "requestId":pending["requestId"],"answers":{pending["questionId"]:value}}
        response = exchange("orchestration.dispatchCommand",command)
        after = projection(exchange)
    observation = {"pendingBeforePause":pending,"terminalResult":old,"terminalResultAfter":after,"lateTransport":receipt,
            "submitted":command,"nativeRefusal":response,"sourceAdmissions":initial,"sourceAdmissionsAfter":admission_snapshot(state,scope["branchId"]),
            "modelRequestDigestsBefore":provider_before,"modelRequestDigestsAfter":list(args.source_provider_digests()),
            "externalAfter":args.external_effect_witness(),"uniqueEffects":1,"physicalEffectCalls":1,"newPhysicalModelCalls":0,
            "physicalModelRequestHistorySha256":hashlib.sha256(canonical(provider_before)).hexdigest(),
            "answerSha256":hashlib.sha256(value.encode()).hexdigest()}
    verify_retired_result(observation,effect)
    return observation
