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
    from handoff_host import branch_expected, public_snapshot
    from native_mcp import NoRedirect
    from office_mcp_scenario import administrative_token, change_grant, owner_command, request_id
    from rendezvous import owner_rpc, public_rpc
    import base64
    from transfer_surface import admission_snapshot, connect, product_command, stopped_effect_workspace
    surface = connect(args, origin, secret, state, mcp, session_id, specs, role="donor")
    args.transfer_surface = surface
    catalog={spec["operation"]:spec for spec in specs}
    def read(op,scope,point=None,arguments=None,page=None):
        query={"scope":scope,"args":arguments or {},"readPoint":point or {"mode":"live"}}
        if page:
            query["page"]=page
        return mcp.call(catalog[op]["mcpName"],query)
    def write(op,scope,arguments):
        return mcp.call(catalog[op]["mcpName"],{"scope":scope,"args":arguments,
            "requestId":request_id(),"expected":branch_expected(read,scope)})
    def action(step, op, scope, arguments):
        receipt, _ = product_command(surface, step, op, scope, arguments, lambda: branch_expected(read,scope),
                                     lambda payload: mcp.call(catalog[op]["mcpName"],payload))
        return receipt
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    owner=administrative_token(origin,secret,http)
    cap=owner_rpc(args,origin,secret,"Query","capabilities.get",{"scope":previous,"args":{},"readPoint":{"mode":"live"}})["data"]
    model={"instanceId":"opencode","model":witness.selection}
    public_rpc(args,origin,secret,"projects.mutate",{"type":"project.update","commandId":request_id(),
                    "projectId":standard["nativeProject"],"defaultModelSelection":model})
    declaration=open_witness["declaration"]
    scope = previous
    rights={catalog[x]["neededPermission"] for x in ("capabilities.get","branches.list","organization.get","operation.get",
            "entity.get","scope.resume","scope.pause","workOrder.create","checkpoint.create","state.export","attention.list")}
    identity="t3."+hashlib.sha256(canonical(["opencode",witness.selection])).hexdigest()
    change_grant(origin,owner,http,session_id,scope,cap["policyRevision"],"control.grant",sorted(rights|{"sobol:model:select:"+identity}))
    order=write("workOrder.create",scope,{"title":"Apply a declared external operation exactly once",
             "description":witness.prompt+" "+open_witness["endpoint"],"priority":"normal","parentWorkOrderId":None,"assigneeId":None,
             "criteria":{"kind":"draft","draft":{"items":[{"id":"once","description":"Observe one external ledger effect.",
                 "verification":{"kind":"test","instruction":"Read the independently persisted ledger before explicit reconciliation."},"required":True}]}}})["resultRef"]["id"]
    local_scope={**scope,"rootId":order,"extent":"self"}
    if write("scope.pause",local_scope,{"reason":"Bind the one declared external action"})["status"]!="succeeded":
        raise AssertionError("selected live task could not be paused before staging")
    intent=canonical({"version":1,**declaration,"method":"POST","target":open_witness["endpoint"],"maxDeliveries":1})
    imported=owner_command(origin,owner,http,{"op":"control.stageInput","scope":scope,"requestId":request_id(),
             "expected":branch_expected(read,scope),"workOrderId":order,"declaredEffects":[declaration],
             "files":[{"path":"effect-intent.json","contentBase64":base64.b64encode(intent).decode(),"executable":False}]})
    if imported["inputs"][0]["digest"]!="sha256:"+hashlib.sha256(intent).hexdigest():
        raise AssertionError("staged external effect differs from the independent witness contract")
    # It shares the original bounded account of the signed source organization.
    # Introducing another funding authorization here would conceal earlier spending.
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
        issued=action("S05","scope.resume",local_scope,{"reason":"One authorized declared external effect"})
        approvals=[]
        def approve(row):
            if delivered and not approvals:
                approve_bounded_command(args,origin,secret,row,open_witness["command"],approvals)
        native=observe_settlement(state/"t3/userdata/statev2.sqlite",order,issued["operationId"],time.monotonic()+160,approve)
        physical=open_witness["attest"]()
        if len(delivered)!=2 or "outcome" not in delivered[1]:
            raise AssertionError("T3 did not return the lost external reply to its ordinary provider")
        paused=action("S07","scope.pause",scope,{"reason":"Preserve the unknown external delivery before host transfer"})
        if paused["status"]!="succeeded":
            raise AssertionError("whole active source could not be paused for physical export")
        fence = admission_snapshot(state,scope["branchId"])
        if fence["runningThreads"] or fence["openReservations"] or not any(a[0]==native["thread"] for a in fence["nativeAttempts"]):
            raise AssertionError("whole source fence did not retain the completed effect and drain its actual holds")
        sealed_workspace = stopped_effect_workspace(state,order,native["thread"])
        # Carry an actual pending obligation with its own portable input. Finished
        # source work and its already-applied external action must remain historical.
        obligation=write("workOrder.create",scope,{"title":"Verify the transferred recovery descriptor",
                 "description":witness.prompt+" Inspect recovery-context.json for "+declaration["operationId"]+
                               ". Report the retained disposition. Do not apply the external operation.",
                 "priority":"normal","parentWorkOrderId":None,"assigneeId":None,
                 "criteria":{"kind":"draft","draft":{"items":[{"id":"recover","description":"Read the exact retained recovery descriptor.",
                     "verification":{"kind":"test","instruction":"Report the descriptor from the restored native workspace."},"required":True}]}}})["resultRef"]["id"]
        descriptor={"schema":"sobol.receiver-obligation.v1","operationId":declaration["operationId"],
                    "actionDigest":declaration["actionDigest"],"requirement":"inspect-reconciled-effect-once",
                    "sourceNonce":str(uuid4())}
        descriptor_bytes=canonical(descriptor)
        portable=owner_command(origin,owner,http,{"op":"control.stageInput","scope":scope,"requestId":request_id(),
                 "expected":branch_expected(read,scope),"workOrderId":obligation,"reviewInputPath":"recovery-context.json",
                 "files":[{"path":"recovery-context.json","contentBase64":base64.b64encode(descriptor_bytes).decode(),"executable":False}]})
        digest=hashlib.sha256(descriptor_bytes).hexdigest()
        if portable["inputs"][0]["digest"]!="sha256:"+digest:
            raise AssertionError("source failed to seal the pending obligation's actual workspace")
        live=read("organization.get",scope)["readPoint"]
        cut={"mode":"at","branchId":scope["branchId"],"commitSeq":live["commitSeq"]}
        entities=public_snapshot(read,scope,cut)
        pending=next(e for e in entities if e["id"]==obligation and e["kind"]=="order")
        effects=[e for e in entities if e["kind"]=="effect" and e["parentId"]==order]
        if len(effects)!=1 or not effects[0]["originId"]:
            raise AssertionError("native projection has no single historical external obligation")
        # The sealed native effect (including the invocation's immutable evidence)
        # remains unresolved when viewed from its exact source generation.
        return scope, {"workOrderId":order,"effectId":effects[0]["id"],"effectOrigin":effects[0]["originId"],
                      "run":native["run"],"attempt":native["attempt"],"thread":native["thread"],
                      "pauseSeq":paused["commitSeq"],"admissionFence":fence,"stoppedWorkspace":sealed_workspace,"nativeTool":delivered,"physical":physical,
                      "pending":{"origin":pending["originId"],"tree":portable["tree"],"inputOid":portable["inputs"][0]["oid"],
                                 "inputSha256":digest,"descriptor":descriptor}}
    finally:
        witness.routes.pop(order,None)


def reconcile_receiver(args,origin,secret,owner,http,target,read,record,restored_entities):
    from office_mcp_scenario import owner_command,request_id
    from rendezvous import await_signal,owner_rpc,signal,status
    from handoff_host import branch_expected
    source=record["externalEffect"]
    fence=status(origin,owner,http,target)
    if fence["phase"]!="restore-awaiting-cutover":
        raise AssertionError("witness entered an executing receiver")
    entity=next(row for row in restored_entities if row["originId"]==source["effectOrigin"])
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
    decision={"decisionRequestId":issue["id"],"decision":"approved","rationale":"Applied once; retain the result and do not repeat.",
              "evidenceRefs":[verified["evidenceRef"]],"deferUntil":None}
    from transfer_surface import product_command, receipt_query
    surface = getattr(args, "transfer_surface", None)
    native = lambda payload: owner_rpc(args,origin,secret,"Command","decision.record",payload)
    receipt, dispatched = product_command(surface, "S18", "decision.record", target, decision,
                                           lambda: branch_expected(read,target), native)
    checked = (receipt_query(surface, {"scope":target, "args":{"requestId":dispatched["requestId"]},
                                      "readPoint":{"mode":"live"}})["data"]["receipt"] if surface else native(dispatched))
    if receipt["status"]!="succeeded" or checked!=receipt:
        raise AssertionError("receiver did not idempotently discharge its independently witnessed obligation")
    left=owner_rpc(args,origin,secret,"Query","attention.list",query)["data"]["items"]
    if any(r["subjectId"]==entity["id"] and r["id"]==issue["id"] for r in left):
        raise AssertionError("acknowledged receiver reconciliation left the original decision open")
    return {"phase":"independent-restored-effect-reconciliation","scenarioId":"E2E-03","stepId":"S18","surface":surface.variant if surface else "api",
            "coverage":"partial","receipt":receipt,"commitSeq":receipt["commitSeq"],"nativeEffect":entity["id"],
            "operationId":physical["operationId"],"evidenceRef":verified["evidenceRef"],"uniqueEffects":1}


def resume_receiver(args,origin,secret,owner,http,mcp,session_id,scope,seed,read,record,specs,restored_entities):
    import contextlib
    import sqlite3
    from execution_scenario import approve_bounded_command, observe_settlement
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
    pending=source["pending"]
    order=next(row for row in restored_entities if row["originId"]==pending["origin"] and row["kind"]=="order")
    if order["id"]==pending["origin"]:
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
    def fresh_wallets():
        result = {}
        for label, area, cap in (("opening",seed,80000),("restored",scope,20000)):
            view = read("resources.get",area)["data"]
            limits = [row["limit"] for row in view["groups"] if row["limit"]]
            if (sum(item["money"]["minorUnits"] for item in limits) != cap or
                    sum(item["tokens"] for item in limits) != cap or any(item["money"]["currency"] != "XTS" for item in limits)):
                raise AssertionError("the funding source and fresh restored allocation do not conserve their total limits")
            result[label] = {"limit":cap,"metrics":view["total"]}
        return result
    opening_balances = fresh_wallets()
    physical=[]
    command="sha256sum recovery-context.json && cat recovery-context.json"
    def restored_call(request, ordinal):
        messages=json.dumps(request["messages"],ensure_ascii=False)
        if source["physical"]["operationId"] not in messages or "FIXTURE_EFFECT_UNKNOWN_RECONCILE" in messages:
            physical.append({"error":"missing obligation or archived response replayed"})
            return "The receiving workspace did not carry its current obligation."
        if not physical:
            offered={item["function"]["name"]:item["function"] for item in request["tools"]}
            name=next((n for n in ("bash","shell") if n in offered),None)
            if not name:
                physical.append({"error":"native portable workspace reader missing"})
                return "No authorized native workspace reader."
            tool_args={"command":command}
            if "description" in offered[name]["parameters"].get("properties",{}):
                tool_args["description"]="Read the immutable recovery descriptor"
            physical.append({"ordinal":ordinal,"tool":name})
            return {"name":name,"arguments":tool_args}
        outcomes=[m for m in request["messages"] if m.get("role")=="tool"]
        result=canonical(outcomes[-1]).decode() if outcomes else ""
        if len(physical)!=1 or pending["inputSha256"] not in result or pending["descriptor"]["sourceNonce"] not in result:
            physical.append({"error":"physical restored workspace does not match the source"})
            return "The inspected recovery descriptor did not match."
        physical.append({"ordinal":ordinal,"observedDescriptorSha256":pending["inputSha256"]})
        return "FIXTURE_RESTORED_FRESH_SESSION"
    local.routes[order["id"]]=restored_call
    try:
        from transfer_surface import product_command
        surface = getattr(args, "transfer_surface", None)
        issued, _ = product_command(surface, "S20", "scope.resume", scope,
                {"reason":"Verify the pending portable obligation after external reconciliation"},
                lambda: branch_expected(read,scope), lambda payload: mcp.call(name("scope.resume"),payload))
        approvals=[]
        def approve(row):
            if physical and not approvals:
                approve_bounded_command(args,origin,secret,row,command,approvals)
        completed=observe_settlement(args.receiver_database,order["id"],issued["operationId"],time.monotonic()+140,approve)
        if len(physical)!=2 or "observedDescriptorSha256" not in physical[-1]:
            raise AssertionError("fresh B turn did not physically read the exact archived workspace")
        if {source["thread"],source["run"],source["attempt"]}&{completed["thread"],completed["run"],completed["attempt"]}:
            raise AssertionError("cold receiver reused source execution identifiers")
        with contextlib.closing(sqlite3.connect(args.receiver_database.as_uri()+"?mode=ro",uri=True)) as db:
            issued_jobs=db.execute("SELECT order_id,prompt FROM sobol_control_native_orders WHERE activation=?",
                                   (issued["operationId"],)).fetchall()
        if len(issued_jobs)!=1 or issued_jobs[0][0]!=order["id"]:
            raise AssertionError("receiver dispatched a historical order during fresh activation")
        prompt=json.loads(issued_jobs[0][1])
        pinned=prompt.get("reviewInput") or {}
        if prompt.get("workspaceTree")!=pending["tree"] or pinned.get("oid")!=pending["inputOid"] or pinned.get("digest")!="sha256:"+pending["inputSha256"]:
            raise AssertionError("T3 receiving context differs from the sealed source obligation")
        closing_balances = fresh_wallets()
        with contextlib.closing(sqlite3.connect(args.receiver_database.as_uri()+"?mode=ro",uri=True)) as db:
            charges = db.execute("""SELECT c.attempt,c.settlement,p.input_rate,p.output_rate FROM sobol_control_charges c
                  JOIN sobol_control_native_prices p ON p.attempt=c.attempt WHERE c.branch=? ORDER BY c.attempt""",
                  (scope["branchId"],)).fetchall()
        spent = tokens = 0
        for _, settlement, input_rate, output_rate in charges:
            used_input,used_output = json.loads(settlement)
            tokens += used_input + used_output
            spent += used_input*input_rate + used_output*output_rate
        metrics = closing_balances["restored"]["metrics"]
        if (not charges or min(tokens,spent)<=0 or max(tokens,spent)>20000 or
                metrics["spent"]!={"currency":"XTS","minorUnits":spent} or metrics["reserved"]!={"currency":"XTS","minorUnits":0}
                or metrics["tokens"]!=tokens or closing_balances["opening"]["metrics"]["spent"]!=opening_balances["opening"]["metrics"]["spent"]):
            raise AssertionError("fresh restored usage, tariff, released reservations and opening balance did not reconcile")
        args.verified.append({"phase":"reconciled-receiver-budget","scenarioId":"E2E-03","stepId":"S20",
                "surface":surface.variant if surface else "mcp","coverage":"operation_and_assertions",
                "receipt":issued,"funding":funding["budgetId"],"allocation":allocation["operationId"],
                "freshBinding":{"run":completed["run"],"attempt":completed["attempt"],"thread":completed["thread"]},
                "opening":opening_balances,"closing":closing_balances,"settledCharges":charges})
        return {"phase":"restored-fresh-native-run","order":order["id"],"run":completed["run"],"attempt":completed["attempt"],
                "thread":completed["thread"],"providerRequestSha256":[local.request_digests[i["ordinal"]-1] for i in physical],
                "workspaceTree":pending["tree"],"readDescriptorSha256":pending["inputSha256"],"physicalRequests":2,
                "allocation":allocation["operationId"],"issued":issued["operationId"],"sourceExternalEffectResubmitted":False}
    finally:
        local.routes.pop(order["id"],None)
