"""Observe a real loopback response-loss effect without sharing the product database."""
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import urllib.request
import time
from uuid import uuid4

from handoff_host import canonical


@contextmanager
def lost_ack_witness():
    """The external ledger commits every physical delivery, including duplicates."""
    gate = threading.Lock()
    operation = str(uuid4())
    with tempfile.TemporaryDirectory(prefix="sobol-independent-effect-") as directory:
        ledger = Path(directory) / "deliveries.jsonl"
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                if self.path != "/effects/" + operation or int(self.headers.get("Content-Length") or 0) != 0:
                    self.send_error(400)
                    return
                fact = {"operationId":operation,"method":"POST","path":self.path,
                        "bodySha256":hashlib.sha256(b"").hexdigest(),"observedNs":time.monotonic_ns()}
                with gate:
                    with ledger.open("ab") as stream:
                        stream.write(canonical(fact) + b"\n")
                        stream.flush()
                        os.fsync(stream.fileno())
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
        with ThreadingHTTPServer(("127.0.0.1",0), Handler) as server:
            endpoint = f"http://127.0.0.1:{server.server_port}/effects/{operation}"
            command = "curl --silent --show-error --max-time 3 --request POST " + endpoint
            declaration = {"operationId":operation,
                           "actionDigest":"sha256:" + hashlib.sha256(canonical(["command_execution",command])).hexdigest()}
            def attest():
                with gate:
                    raw = ledger.read_bytes() if ledger.exists() else b""
                entries = [json.loads(row) for row in raw.splitlines()]
                if len(entries)!=1 or entries[0]["operationId"]!=operation:
                    raise AssertionError("independent external ledger did not record exactly one physical application")
                return {"operationId":operation,"actionDigest":declaration["actionDigest"],"deliveries":len(entries),
                        "ledgerSha256":hashlib.sha256(raw).hexdigest(),"entry":entries[0],
                        "decision":"already_applied_do_not_repeat"}
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                yield {"endpoint":endpoint,"declaration":declaration,"command":command,"attest":attest}
            finally:
                server.shutdown()
                worker.join(5)


def source_order(args, origin, secret, session_id, mcp, state, specs, standard, witness, open_witness, previous):
    """Submit the declared external action through the ordinary native worker and wait for its outcome."""
    from execution_scenario import approve_bounded_command, observe_settlement
    from handoff_host import branch_expected
    from native_mcp import NoRedirect
    from office_mcp_scenario import administrative_token, change_grant, owner_command, request_id
    from rendezvous import owner_rpc, public_rpc
    import base64
    catalog={spec["operation"]:spec for spec in specs}
    def read(op,scope,point=None,arguments=None):
        return mcp.call(catalog[op]["mcpName"],{"scope":scope,"args":arguments or {},"readPoint":point or {"mode":"live"}})
    def write(op,scope,arguments):
        return mcp.call(catalog[op]["mcpName"],{"scope":scope,"args":arguments,
            "requestId":request_id(),"expected":branch_expected(read,scope)})
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    owner=administrative_token(origin,secret,http)
    cap=owner_rpc(args,origin,secret,"Query","capabilities.get",{"scope":previous,"args":{},"readPoint":{"mode":"live"}})["data"]
    model={"instanceId":"opencode","model":witness.selection}
    public_rpc(args,origin,secret,"projects.mutate",{"type":"project.update","commandId":request_id(),
                    "projectId":standard["nativeProject"],"defaultModelSelection":model})
    declaration=open_witness["declaration"]
    org=owner_rpc(args,origin,secret,"Command","organization.create",{"requestId":request_id(),"expected":{"policyRevision":cap["policyRevision"]},
           "args":{"name":"Recovered external effect 9001","initialState":"paused","advisorDefinitionRef":{"id":"advisor-9001",
           "digest":"sha256:"+hashlib.sha256(b"qualified advisor 9001").hexdigest()}}})
    scope=org["resultRef"]["scope"]
    rights={catalog[x]["neededPermission"] for x in ("capabilities.get","branches.list","organization.get","operation.get",
            "entity.get","scope.resume","scope.pause","workOrder.create","checkpoint.create","state.export","attention.list")}
    identity="t3."+hashlib.sha256(canonical(["opencode",witness.selection])).hexdigest()
    change_grant(origin,owner,http,session_id,scope,cap["policyRevision"],"control.grant",sorted(rights|{"sobol:model:select:"+identity}))
    order=write("workOrder.create",scope,{"title":"Apply a declared external operation exactly once",
             "description":witness.prompt+" "+open_witness["endpoint"],"priority":"normal","parentWorkOrderId":None,"assigneeId":None,
             "criteria":{"kind":"draft","draft":{"items":[{"id":"once","description":"Observe one external ledger effect.",
                 "verification":{"kind":"test","instruction":"Read the independently persisted ledger before explicit reconciliation."},"required":True}]}}})["resultRef"]["id"]
    intent=canonical({"version":1,**declaration,"method":"POST","target":open_witness["endpoint"],"maxDeliveries":1})
    imported=owner_command(origin,owner,http,{"op":"control.stageInput","scope":scope,"requestId":request_id(),
             "expected":branch_expected(read,scope),"workOrderId":order,"declaredEffects":[declaration],
             "files":[{"path":"effect-intent.json","contentBase64":base64.b64encode(intent).decode(),"executable":False}]})
    if imported["inputs"][0]["digest"]!="sha256:"+hashlib.sha256(intent).hexdigest():
        raise AssertionError("staged external effect differs from the independent witness contract")
    owner_command(origin,owner,http,{"op":"control.fund","scope":scope,"requestId":request_id(),"expected":branch_expected(read,scope),
                  "authorizationRef":{"id":"external-effect-9001","digest":"sha256:"+hashlib.sha256(intent).hexdigest()},
                  "amount":{"money":{"currency":"XTS","minorUnits":100000},"tokens":100000,"wallTimeMs":None},
                  "tariff":{"inputTokenMinorUnits":1,"outputTokenMinorUnits":4}})
    delivered=[]
    def model(request,number):
        if not delivered:
            tools={entry["function"]["name"]:entry["function"] for entry in request["tools"]}
            tool=next((n for n in ("bash","shell") if n in tools),None)
            if not tool:
                delivered.append({"error":"native shell not advertised"})
                return "The declared native tool was unavailable."
            arguments={"command":open_witness["command"]}
            if "description" in tools[tool]["parameters"].get("properties",{}):
                arguments["description"]="Perform the single declared external fixture delivery"
            delivered.append({"tool":tool,"ordinal":number})
            return {"name":tool,"arguments":arguments}
        result=[m for m in request["messages"] if m.get("role")=="tool"]
        if len(delivered)==1 and result and "error" not in delivered[0]:
            delivered.append({"ordinal":number,"outcome":hashlib.sha256(canonical(result[-1])).hexdigest()})
            return "FIXTURE_EFFECT_UNKNOWN_RECONCILE"
        delivered.append({"error":"unexpected duplicate physical attempt"})
        return "Stopped at an unexpected effect boundary."
    witness.routes[order]=model
    try:
        issued=write("scope.resume",scope,{"reason":"One authorized declared external effect"})
        approvals=[]
        def approve(row):
            if delivered and not approvals:
                approve_bounded_command(args,origin,secret,row,open_witness["command"],approvals)
        native=observe_settlement(state/"t3/userdata/statev2.sqlite",order,issued["operationId"],time.monotonic()+160,approve)
        physical=open_witness["attest"]()
        if len(delivered)!=2 or "outcome" not in delivered[1]:
            raise AssertionError("T3 did not return the lost external reply to its ordinary provider")
        paused=write("scope.pause",scope,{"reason":"Preserve the unknown external delivery before host transfer"})
        if paused["status"]!="succeeded":
            raise AssertionError("whole active source could not be paused for physical export")
        point=read("organization.get",scope)
        effects=[e for e in point["data"]["entities"] if e["kind"]=="effect"]
        if len(effects)!=1 or not effects[0]["originId"]:
            raise AssertionError("native projection has no single historical external obligation")
        # The sealed native effect (including the invocation's immutable evidence)
        # remains unresolved when viewed from its exact source generation.
        return scope, {"workOrderId":order,"effectId":effects[0]["id"],"effectOrigin":effects[0]["originId"],
                      "run":native["run"],"attempt":native["attempt"],"thread":native["thread"],
                      "pauseSeq":paused["commitSeq"],"nativeTool":delivered,"physical":physical}
    finally:
        witness.routes.pop(order,None)


def reconcile_receiver(args,origin,secret,owner,http,target,read,record):
    from office_mcp_scenario import owner_command,request_id
    from rendezvous import await_signal,owner_rpc,signal,status
    from handoff_host import branch_expected
    source=record["externalEffect"]
    fence=status(origin,owner,http,target)
    if fence["phase"]!="restore-awaiting-cutover":
        raise AssertionError("witness entered an executing receiver")
    entity=next(row for row in read("organization.get",target)["data"]["entities"] if row["originId"]==source["effectOrigin"])
    query={"scope":target,"readPoint":{"mode":"live"},"args":{"kinds":["decision_request"],"minimumSeverity":"critical"}}
    issue=next(row for row in owner_rpc(args,origin,secret,"Query","attention.list",query)["data"]["items"]
               if row["subjectId"]==entity["id"])
    ref=next(r for r in issue["evidenceRefs"] if r["id"]==entity["id"])
    physical=source["physical"]
    body={"schemaVersion":"sobol.external-effect.receipt.v1","receiverAuthority":fence["authority"],
          "manifestDigest":"sha256:"+record["bundleSha256"],"effectOrigin":source["effectOrigin"],"effectDigest":ref["digest"],
          "operationId":physical["operationId"],"actionDigest":physical["actionDigest"],"outcome":"applied",
          "physicalCalls":1,"uniqueEffects":1,"ledgerDigest":"sha256:"+physical["ledgerSha256"]}
    signal(args.rendezvous,"evidence-request.json",body)
    observation=await_signal(args.rendezvous,"effect-attestation.json")
    if observation["body"]!=body:
        raise AssertionError("external witness signed a different native effect binding")
    stage={"op":"control.effectEvidence","scope":target,"expected":branch_expected(read,target),"observation":observation}
    verified=owner_command(origin,owner,http,stage)
    if verified["decisionRequestId"]!=issue["id"] or verified["effectOrigin"]!=source["effectOrigin"]:
        raise AssertionError("receiving owner admitted evidence for another obligation")
    decision={"scope":target,"requestId":request_id(),"expected":branch_expected(read,target),
              "args":{"decisionRequestId":issue["id"],"decision":"approved","rationale":"Applied once; retain the result and do not repeat.",
                      "evidenceRefs":[verified["evidenceRef"]],"deferUntil":None}}
    receipt=owner_rpc(args,origin,secret,"Command","decision.record",decision)
    if receipt["status"]!="succeeded" or owner_rpc(args,origin,secret,"Command","decision.record",decision)!=receipt:
        raise AssertionError("receiver did not idempotently discharge its independently witnessed obligation")
    left=owner_rpc(args,origin,secret,"Query","attention.list",query)["data"]["items"]
    if any(r["subjectId"]==entity["id"] and r["id"]==issue["id"] for r in left):
        raise AssertionError("acknowledged receiver reconciliation left the original decision open")
    return {"phase":"independent-restored-effect-reconciliation","commitSeq":receipt["commitSeq"],"nativeEffect":entity["id"],
            "operationId":physical["operationId"],"evidenceRef":verified["evidenceRef"],"uniqueEffects":1}


def resume_receiver(args,origin,secret,owner,http,mcp,session_id,scope,seed,read,record,specs,restored_entities):
    import urllib.request
    from execution_scenario import observe_settlement
    from handoff_host import branch_expected
    from office_mcp_scenario import owner_command,change_grant,request_id
    from rendezvous import public_rpc
    by_op={row["operation"]:row for row in specs}
    def name(op):
        return by_op[op]["mcpName"]
    def call(op,scope,arguments):
        return mcp.call(name(op),{"requestId":request_id(),"scope":scope,"expected":branch_expected(read,scope),"args":arguments})
    local=args.physical_witness
    model={"instanceId":"opencode","model":local.selection}
    public_rpc(args,origin,secret,"projects.mutate",{"type":"project.update","commandId":request_id(),
               "projectId":args.fresh_project,"defaultModelSelection":model})
    model_id="t3."+hashlib.sha256(canonical(["opencode",local.selection])).hexdigest()
    source=record["externalEffect"]
    order=next(row for row in restored_entities if row["originId"]==source["workOrderId"] and row["kind"]=="order")
    if order["id"]==source["workOrderId"]:
        raise AssertionError("recovered native order reused the donor's authority-bearing identifier")
    chart=branch_expected(read,seed)
    funding=owner_command(origin,owner,http,{"op":"control.fund","requestId":request_id(),"scope":seed,"expected":chart,
                      "authorizationRef":{"id":"new-host-9001","digest":"sha256:"+hashlib.sha256(b"fresh receiver funding 9001").hexdigest()},
                      "amount":{"money":{"currency":"XTS","minorUnits":100000},"tokens":100000,"wallTimeMs":None},
                      "tariff":{"inputTokenMinorUnits":1,"outputTokenMinorUnits":4}})
    permissions=sorted({by_op[k]["neededPermission"] for k in ("branches.list","organization.get","resources.get","scope.resume","budget.allocate","operation.get")})
    change_grant(origin,owner,http,session_id,seed,branch_expected(read,seed)["policyRevision"],"control.grant",permissions)
    change_grant(origin,owner,http,session_id,scope,branch_expected(read,scope)["policyRevision"],"control.grant",
                 sorted(set(permissions)|{"sobol:model:select:"+model_id}))
    allocation=call("budget.allocate",seed,{"sourceScope":seed,"targetScope":scope,"sourceBudgetId":funding["budgetId"],
              "sourceBudgetRevision":funding["budgetRevision"],"targetExpected":branch_expected(read,scope),
              "amount":{"money":{"currency":"XTS","minorUnits":20000},"tokens":20000,"wallTimeMs":None}})
    if allocation["status"]!="succeeded":
        raise AssertionError("restored installation did not receive its own budget")
    physical=[]
    def restored_call(request, ordinal):
        messages=json.dumps(request["messages"],ensure_ascii=False)
        if source["physical"]["operationId"] not in messages or "FIXTURE_EFFECT_UNKNOWN_RECONCILE" in messages:
            physical.append({"context":"missing portable input or replayed archived response"})
        else:
            physical.append({"context":"retained-work-order-input","ordinal":ordinal})
        return "FIXTURE_RESTORED_FRESH_SESSION"
    local.routes[order["id"]]=restored_call
    try:
        issued=call("scope.resume",scope,{"reason":"Start the freshly funded restored work; the external effect was already applied"})
        completed=observe_settlement(args.receiver_database,order["id"],issued["operationId"],time.monotonic()+140)
        if len(physical)!=1 or physical[0]["context"]!="retained-work-order-input":
            raise AssertionError("receiving provider lost its scoped portable input or replayed the archived external action")
        if {source["thread"],source["run"],source["attempt"]}&{completed["thread"],completed["run"],completed["attempt"]}:
            raise AssertionError("cold receiver reused source execution identifiers")
        return {"phase":"restored-fresh-native-run","order":order["id"],"run":completed["run"],"attempt":completed["attempt"],
                "thread":completed["thread"],"providerRequestSha256":local.request_digests[physical[0]["ordinal"]-1],
                "allocation":allocation["operationId"],"issued":issued["operationId"],"sourceExternalEffectResubmitted":False}
    finally:
        local.routes.pop(order["id"],None)
