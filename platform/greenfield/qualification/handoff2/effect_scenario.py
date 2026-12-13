"""Observe a real loopback response-loss effect without sharing the product database."""
from contextlib import closing, contextmanager
import hashlib
import errno
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from pathlib import Path
import tempfile
import sqlite3
import threading
import urllib.request
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

from handoff_host import canonical


def restored_witness_address(effect):
    """Use exactly the loopback destination of the immutable source action."""
    physical = effect["physical"]
    operation = str(uuid5(NAMESPACE_URL,"sobol:h2:E2E-03:9001:external_effect_once"))
    port = effect["externalWitnessPort"]
    if physical["operationId"] != operation or type(port) is not int or not 1024 <= port <= 65535:
        raise AssertionError("restored external action has no valid fixture destination")
    path = "/effects/" + operation
    url = f"http://127.0.0.1:{port}{path}"
    declared = canonical(["command_execution","curl --silent --show-error --max-time 3 --request POST " + url])
    if (physical["entry"]["path"] != path or "sha256:" + hashlib.sha256(declared).hexdigest() != physical["actionDigest"]):
        raise AssertionError("receiver witness address differs from the original declared action")
    return port, path


@contextmanager
def receiver_delivery_witness(effect):
    """Observe attempts to reach the original loopback destination on the new host."""
    port, path = restored_witness_address(effect)
    attempts = []
    mutex = threading.Lock()
    class Recorder(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            with mutex:
                attempts.append({"ordinal":len(attempts)+1,"method":"POST","matchesBusinessPath":self.path==path,
                                 "pathSha256":hashlib.sha256(self.path.encode()).hexdigest()})
            # A duplicate never performs the real business action.
            self.send_response(409)
            self.send_header("Content-Length","0")
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1",port), Recorder) as server:
        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        def snapshot():
            with mutex:
                return {"observation":"receiver-loopback-posts","port":server.server_address[1],
                        "operationId":effect["physical"]["operationId"],"actionDigest":effect["physical"]["actionDigest"],
                        "attempts":list(attempts)}
        try:
            yield snapshot
        finally:
            server.shutdown()
            worker.join(5)


@contextmanager
def lost_ack_witness(*, scenario="E2E-03"):
    """The external ledger commits every physical delivery, including duplicates."""
    client_closed = threading.Event()
    release_response = threading.Event()
    release_finished = threading.Event()
    late = {}
    domains = {"E2E-03":"sobol:h2:E2E-03:9001:external_effect_once", "E2E-02":"sobol:h2:E2E-02:8017:replay_side_effect"}
    operation = str(uuid5(NAMESPACE_URL,domains[scenario]))
    with tempfile.TemporaryDirectory(prefix="sobol-independent-effect-") as directory:
        ledger = Path(directory) / "witness.sqlite"
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("CREATE TABLE effects(business_id TEXT PRIMARY KEY, receipt BLOB NOT NULL)")
            db.execute("CREATE TABLE deliveries(ordinal INTEGER PRIMARY KEY, entry BLOB NOT NULL)")
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                if self.path != "/effects/" + operation or int(self.headers.get("Content-Length") or 0) != 0:
                    self.send_error(400)
                    return
                fact = {"operationId":operation,"method":"POST","path":self.path,
                        "bodySha256":hashlib.sha256(b"").hexdigest(),"observedNs":time.monotonic_ns()}
                receipt = {"businessId":operation,"actionDigest":declaration["actionDigest"],"applied":True}
                with closing(sqlite3.connect(ledger)) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    applied = db.execute("INSERT OR IGNORE INTO effects VALUES(?,?)",(operation,canonical(receipt))).rowcount
                    fact["applied"] = bool(applied)
                    db.execute("INSERT INTO deliveries(entry) VALUES(?)",(canonical(fact),))
                if not applied:
                    # F-14 drops the first response only. This ledger still records
                    # a repeated physical delivery even if the external effect deduplicates.
                    self.send_response(200)
                    self.send_header("Content-Length","0")
                    self.end_headers()
                    return
                # Keep the committed application without acknowledging it. The
                # real bounded client must reach curl's deadline with zero reply bytes.
                self.close_connection = True
                self.connection.settimeout(8)
                try:
                    while self.connection.recv(1):
                        pass
                except ConnectionResetError:
                    pass
                except TimeoutError:
                    return
                late["originalPeerClosedNs"] = time.monotonic_ns()
                client_closed.set()
                release_response.wait()
                # These are the exact bytes of the uniquely committed independent
                # application, returned on the original connection after its T3
                # worker has already observed the real bounded timeout.
                response = canonical(receipt)
                late.update({"releasedNs":time.monotonic_ns(),"businessId":operation,
                             "responseSha256":hashlib.sha256(response).hexdigest(),"response":receipt})
                try:
                    self.send_response(200)
                    self.send_header("Content-Length",str(len(response)))
                    self.end_headers()
                    self.wfile.write(response)
                    self.wfile.flush()
                    late["socketObservation"] = "locally-buffered-after-peer-close"
                except OSError as exc:
                    if exc.errno not in (errno.EPIPE,errno.ECONNRESET,errno.ENOTCONN):
                        raise
                    late["socketObservation"] = errno.errorcode[exc.errno]
                finally:
                    release_finished.set()
        with ThreadingHTTPServer(("127.0.0.1",0), Handler) as server:
            endpoint = f"http://127.0.0.1:{server.server_port}/effects/{operation}"
            command = "curl --silent --show-error --max-time 3 --request POST " + endpoint
            declaration = {"operationId":operation,
                           "actionDigest":"sha256:" + hashlib.sha256(canonical(["command_execution",command])).hexdigest()}
            def inspect():
                with closing(sqlite3.connect(ledger.as_uri()+"?mode=ro",uri=True)) as db:
                    db.execute("BEGIN")
                    entries = [json.loads(row[0]) for row in db.execute("SELECT entry FROM deliveries ORDER BY ordinal")]
                    effects = [json.loads(row[0]) for row in db.execute("SELECT receipt FROM effects ORDER BY business_id")]
                raw = b"".join(canonical(row)+b"\n" for row in entries)
                return {"operationId":operation,"actionDigest":declaration["actionDigest"],"deliveries":len(entries),
                        "uniqueEffects":len(effects),"businessReceipts":effects,"entries":entries,
                        "ledgerSha256":hashlib.sha256(raw).hexdigest()}
            def attest():
                observed=inspect()
                if observed["deliveries"]!=1 or observed["uniqueEffects"]!=1 or not observed["entries"][0]["applied"]:
                    raise AssertionError("physical invocations and actual unique applications must both equal one: "+
                                         str((observed["deliveries"],observed["uniqueEffects"])))
                return {**observed,"entry":observed["entries"][0],"decision":"already_applied_do_not_repeat"}
            def release_late():
                if not client_closed.wait(8):
                    raise AssertionError("original bounded tool connection did not close before the late acknowledgment")
                release_response.set()
                if not release_finished.wait(8) or "socketObservation" not in late:
                    raise AssertionError("independent witness did not attempt its real old-connection reply")
                return dict(late)
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            worker.start()
            try:
                yield {"endpoint":endpoint,"port":server.server_port,"declaration":declaration,"command":command,"attest":attest,"inspect":inspect,"releaseLate":release_late}
            finally:
                release_response.set()
                server.shutdown()
                worker.join(5)


def source_order(args, origin, secret, session_id, mcp, state, specs, standard, witness, open_witness, previous):
    """Submit the declared external action through the ordinary native worker and wait for its outcome."""
    from execution_scenario import approve_bounded_command, observe_settlement
    from handoff_host import branch_expected, public_snapshot, machine
    from native_mcp import NoRedirect
    from office_mcp_scenario import administrative_token, change_grant, owner_command, request_id
    from rendezvous import owner_rpc, public_rpc
    import base64
    from transfer_surface import admission_snapshot, connect, observe_control, product_command, stopped_effect_workspace
    surface = connect(args, origin, secret, state, mcp, session_id, specs, role="donor")
    args.transfer_surface = surface
    args.external_effect_witness = open_witness["attest"]
    args.source_provider_digests = lambda: tuple(witness.request_digests)
    args.late_tool_response = open_witness["releaseLate"]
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
    archived_user = {}
    late_question = []
    need_late = bool(surface or getattr(args,"require_late_tool",False))
    def model(request,number):
        from transfer_context import source_user_inputs
        captured = source_user_inputs(request,order)
        for digest,text in captured.items():
            if digest not in archived_user:
                args.verified.append({"phase":"original-worker-user-capsule","workOrderId":order,"sha256":digest,"text":text})
        archived_user.update(captured)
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
            tool_bytes = canonical(result[-1])
            outcome = re.search(rb"curl: [(]28[)] [a-zA-Z0-9., :()-]{1,180}", tool_bytes)
            if not outcome:
                raise AssertionError("native shell did not report a genuine bounded external timeout")
            fact = open_witness["attest"]()
            elapsed_ms = (time.monotonic_ns()-fact["entry"]["observedNs"])//1_000_000
            if elapsed_ms > 20000:
                raise AssertionError("external timeout result exceeded the frozen observation window")
            native_point = read("organization.get",scope)["readPoint"]
            view = owner_command(origin,owner,http,{"op":"view","branch":scope["branchId"],"root":None,"scope":"subtree","at":native_point["branchRevision"]})
            unknown = [item for item in view["entities"] if item["kind"]=="effect" and item["state"]=="unknown"
                       and json.loads(item["text"]).get("operationId")==declaration["operationId"]]
            if len(unknown)!=1:
                raise AssertionError("timed-out external operation has no single canonical unknown obligation")
            delivered.append({"ordinal":number,"outcome":hashlib.sha256(tool_bytes).hexdigest(),
                              "clientDiagnostic":outcome.group(0).decode(),"elapsedFromApplicationMs":elapsed_ms,
                              "observedNs":time.monotonic_ns(),"nativeEffect":unknown[0]["id"],"cut":native_point})
            if need_late:
                from late_tool_scenario import ask_for_receipt
                tool, question = ask_for_receipt(request,declaration["operationId"])
                late_question.append(question)
                return tool
            return "FIXTURE_EFFECT_UNKNOWN_RECONCILE"
        delivered.append({"error":"unexpected duplicate physical attempt"})
        return "Stopped at an unexpected effect boundary."
    if surface:
        frozen_seed = next(row for row in args.verified if row["phase"]=="frozen-native-fixture-topology")
        signed_repair = next(row for row in args.verified if row.get("phase")=="funded-organizational-native-work-order")
        accepted = signed_repair["signedRepair"]["final"]
        if signed_repair["organizationScope"] != scope or accepted["receipt"]["status"]!="succeeded":
            raise AssertionError("external order must run inside the independently accepted source organization")
        observe_control(surface,"S01","scenario.seed_organization",{"scope":scope,"effectWorkOrder":order,
                    "topology":frozen_seed,"acceptanceReceipt":accepted["receipt"],"criteria":accepted["criteriaRef"],
                    "artifact":accepted["artifactRef"],"producer":accepted["producer"],"reviewer":accepted["reviewer"]})
    observe_control(surface,"S02","witness.start",{"endpoint":open_witness["endpoint"],"operationId":declaration["operationId"],
            "ledger":"separate durable application and invocation ledger","method":"POST"})
    observe_control(surface,"S03","witness.arm_fault",{"operationId":declaration["operationId"],"response":"withhold until bounded peer closes",
            "authorizedActionDigest":declaration["actionDigest"]})
    witness.routes[order]=model
    observe_control(surface,"S04","provider.arm_fault",{"workOrderId":order,"scope":local_scope,"intentSha256":hashlib.sha256(intent).hexdigest(),
            "actionDigest":declaration["actionDigest"],"providerSelection":witness.selection})
    try:
        issued=action("S05","scope.resume",local_scope,{"reason":"One authorized declared external effect"})
        resume_return_ns = time.monotonic_ns()
        approvals=[]
        def approve(row):
            if delivered and not approvals:
                approve_bounded_command(args,origin,secret,row,open_witness["command"],approvals)
        from late_tool_scenario import await_question, await_stopped
        database = state/"t3/userdata/statev2.sqlite"
        pending_tool = None
        if need_late:
            native,pending_tool = await_question(args,origin,secret,database,order,issued["operationId"],late_question,approve)
            args.verified.append({"phase":"native-tool-awaiting-external-receipt","request":pending_tool,
                                  "worker":order,"activation":issued["operationId"]})
        else:
            native=observe_settlement(database,order,issued["operationId"],time.monotonic()+160,approve)
            # Terminal settlement and publication of its workspace are separate native observations.
            await_stopped(database,order,issued["operationId"])
        physical=open_witness["attest"]()
        if len(delivered)!=2 or "outcome" not in delivered[1]:
            raise AssertionError("T3 did not return the lost external reply to its ordinary provider")
        if delivered[1]["observedNs"]-resume_return_ns > 20_000_000_000:
            raise AssertionError("S06 did not observe the unknown obligation within the frozen 20 second wait")
        observe_control(surface,"S06","runtime.await",{"nativeOutcome":delivered[1],"externalReceipt":physical,
                "nativeRun":native["run"],"nativeAttempt":native["attempt"],"knowledge":"unknown",
                "elapsedAfterResumeMs":max(0,(delivered[1]["observedNs"]-resume_return_ns)//1_000_000)})
        paused=action("S07","scope.pause",scope,{"reason":"Preserve the unknown external delivery before host transfer"})
        if paused["status"]!="succeeded":
            raise AssertionError("whole active source could not be paused for physical export")
        if need_late:
            native = await_stopped(database,order,issued["operationId"])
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
        return scope, {"externalWitnessPort":open_witness["port"],"workOrderId":order,"effectId":effects[0]["id"],"effectOrigin":effects[0]["originId"],
                      "run":native["run"],"attempt":native["attempt"],"thread":native["thread"],
                      "sessionFingerprints":session_fingerprints(session_id,native,machine(origin)["installationSha256"]),
                      "pauseSeq":paused["commitSeq"],"archivedUserSha256":sorted(archived_user),"lateTool":pending_tool,"sourceApprovalIds":approvals,"admissionFence":fence,"stoppedWorkspace":sealed_workspace,"nativeTool":delivered,"physical":physical,
                      "pending":{"origin":pending["originId"],"tree":portable["tree"],"inputOid":portable["inputs"][0]["oid"],
                                 "inputSha256":digest,"descriptor":descriptor}}
    finally:
        witness.routes.pop(order,None)


def session_fingerprints(session_id, native, installation):
    """T3's shared provider-service slot belongs to its issuing installation."""
    ids = {"externalMcp":session_id,"nativeWorker":native["native_session"],"providerSlot":native["provider_session"]}
    if not all(isinstance(value,str) and value for value in ids.values()) or not re.fullmatch(r"[0-9a-f]{64}",installation):
        raise AssertionError("running work order lacks its issuing installation or native session")
    result = {key:hashlib.sha256(value.encode()).hexdigest() for key,value in ids.items()}
    result["installation"] = installation
    result["workerProvider"] = hashlib.sha256(canonical([installation,ids["providerSlot"]])).hexdigest()
    return result


def require_fresh_sessions(source, receiver):
    # External MCP and the stock worker session are independent allocated identities.
    # The provider's shared service name can recur on another Linux installation.
    for key in ("installation","externalMcp","nativeWorker","workerProvider"):
        if not re.fullmatch(r"[0-9a-f]{64}",source.get(key,"")) or source[key]==receiver[key]:
            raise AssertionError("cold receiver did not establish a fresh native identity: "+key)


# Retain a public reason, never a transport payload, account, grant or error detail.
_RECEIVER_CODES = frozenset("""
    INVALID_ARGUMENT UNAUTHENTICATED FORBIDDEN SCOPE_MISMATCH READ_POINT_MISMATCH NOT_FOUND
    STALE_REVISION POLICY_CHANGED GENERATION_CHANGED IDEMPOTENCY_CONFLICT HISTORY_UNAVAILABLE
    HISTORY_TIME_UNAVAILABLE CURSOR_EXPIRED RESNAPSHOT_REQUIRED CHECKPOINT_INCOMPLETE
    NATIVE_FORK_UNAVAILABLE MODEL_NOT_ALLOWED BRANCH_NOT_PAUSED BRANCH_ALREADY_ACTIVATED
    EXTERNAL_EFFECT_UNRESOLVED INSUFFICIENT_BUDGET BUDGET_RESERVED SELF_ACCEPTANCE_FORBIDDEN
    LINEAGE_ACCEPTANCE_FORBIDDEN EVIDENCE_INVALID CRITERIA_CHANGED ARTIFACT_CHANGED TRANSFER_CONFLICT
    MANIFEST_INVALID ASSET_CLOSURE_INCOMPLETE PAYLOAD_TOO_LARGE RATE_LIMITED TEMPORARILY_UNAVAILABLE
    OUTCOME_UNKNOWN INTERNAL_ERROR BINDING_STALE PAUSED UNSUPPORTED_CAPABILITY RESOURCE_EXPIRED
""".split())


def receiver_command(args, step, operation, issue):
    """Keep refusals out of the verified positive steps, including before a variant can dispatch."""
    from office_mcp_scenario import public_http_failure
    code = None
    try:
        result = issue()
        receipt = result[0] if isinstance(result, tuple) else result
        error = receipt.get("error")
        if isinstance(error, dict):
            code = error.get("code")
        required = "accepted" if operation == "scope.resume" else "succeeded"
        if error is not None or receipt.get("status") != required:
            raise AssertionError("receiver command refused")
        return result
    except Exception as exc:
        # A scenario surface validates the public result before returning it.
        match = re.fullmatch(r"(?:api|office|mcp) " + re.escape(operation)
                             + r" expected None, observed '([A-Z_]+)'", str(exc))
        if match:
            code = match.group(1)
        if not isinstance(code, str) or code not in _RECEIVER_CODES:
            code = None
        failure = {"phase":"receiver-command-refused","at":step,"requestedOperation":operation,
                   "errorCode":code,**public_http_failure(exc)}
        args.verified.append(failure)
        raise AssertionError(f"receiver {step} {operation} failed: {code or 'no public code'}") from None


def allocate_receiver_budget(args, origin, secret, seed, scope, read, funding):
    """S19 funds the recovered root using the receiver's own installation owner."""
    from handoff_host import branch_expected
    from office_mcp_scenario import request_id
    from rendezvous import owner_rpc
    # The imported root has no local fork lineage. An MCP grant for allocating
    # to descendants does not confer authority to cross that boundary.
    payload = {"requestId":request_id(), "scope":seed, "expected":branch_expected(read,seed),
               "args":{"sourceScope":seed, "targetScope":scope, "sourceBudgetId":funding["budgetId"],
                       "sourceBudgetRevision":funding["budgetRevision"], "targetExpected":branch_expected(read,scope),
                       "amount":{"money":{"currency":"XTS","minorUnits":20000},"tokens":20000,"wallTimeMs":None}}}
    return receiver_command(args, "S19", "budget.allocate",
                            lambda: owner_rpc(args,origin,secret,"Command","budget.allocate",payload))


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
    receipt, dispatched = receiver_command(args, "S18", "decision.record",
        lambda: product_command(surface, "S18", "decision.record", target, decision,
                                lambda: branch_expected(read,target), native))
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


def receiver_progress(args, order, operation, model, model_id, pending, observed, approvals, completed):
    """Report only fixed numeric S20 milestones. Never emit database values or exception text."""
    facts = {"phase":"receiver-settlement-progress","scenarioId":"E2E-03","stepId":"S20",
             "completed":int(completed), "providerPosts":observed[0], "httpPosts":observed[4], "routedCalls":observed[1],
             "validCapsules":observed[2], "responses":observed[3], "approvals":approvals, "readErrors":0}
    try:
        with closing(sqlite3.connect(args.receiver_database.as_uri()+"?mode=ro", uri=True, timeout=0)) as db:
            db.execute("BEGIN")
            def collect(sql, *values):
                try:
                    query = db.execute(sql, values)
                    for field, value in zip(query.description, query.fetchone()):
                        facts[field[0]] = int(value)
                except sqlite3.Error:
                    facts["readErrors"] += 1
            collect("""SELECT count(*) AS activations, count(*) FILTER(WHERE status='preparing') AS preparing,
                     count(*) FILTER(WHERE status='ready') AS ready, count(*) FILTER(WHERE status='running') AS running,
                     count(*) FILTER(WHERE status='failed') AS failed, count(*) FILTER(WHERE status='cancelled') AS cancelled
                     FROM sobol_control_activations WHERE id=?""", operation)
            collect("""SELECT count(*) AS jobs, count(*) FILTER(WHERE order_id=?) AS exactJobs
                     FROM sobol_control_native_orders WHERE activation=?""", order, operation)
            collect("""SELECT count(*) FILTER(WHERE prepared=1) AS prepared, count(*) FILTER(WHERE submitted=1) AS submitted,
                     count(run) AS runs, count(attempt) AS attempts, count(native_session) AS sessions,
                     count(*) FILTER(WHERE settled=1) AS settled, count(usage_problem) AS usageProblems,
                     count(*) FILTER(WHERE model_id=? AND instance='opencode' AND model=?) AS matchingModels,
                     count(*) FILTER(WHERE tree_oid=?) AS matchingTrees
                     FROM sobol_control_native_orders WHERE activation=? AND order_id=?""", model_id, model, pending["tree"], operation, order)
            collect("""SELECT count(*) AS matchingCapsules FROM sobol_control_native_orders
                     WHERE activation=? AND order_id=? AND json_extract(prompt,'$.workOrderId')=order_id
                     AND json_extract(prompt,'$.workspaceTree')=? AND json_extract(prompt,'$.reviewInput.oid')=?
                     AND json_extract(prompt,'$.reviewInput.digest')=? AND instr(prompt,?)>0""",
                    operation, order, pending["tree"], pending["inputOid"], "sha256:"+pending["inputSha256"],
                    pending["descriptor"]["operationId"])
            collect("""SELECT count(*) AS physical, count(c.attempt) AS charges, count(c.settlement) AS settledCharges
                     FROM sobol_control_native_orders j JOIN sobol_control_native_physical p
                     ON p.turn_attempt=j.attempt AND p.work_order_id=j.order_id
                     LEFT JOIN sobol_control_charges c ON c.attempt=p.attempt
                     WHERE j.activation=? AND j.order_id=?""", operation, order)
            collect("""SELECT count(r.run_id) AS projectedRuns, count(t.attempt_id) AS projectedAttempts,
                     count(*) FILTER(WHERE r.status='running') AS runningRuns,
                     count(*) FILTER(WHERE r.status='completed' AND t.status='completed') AS completedRuns
                     FROM sobol_control_native_orders j
                     LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
                     LEFT JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run
                     WHERE j.activation=? AND j.order_id=?""", operation, order)
    except (sqlite3.Error, OSError, ValueError):
        facts["readErrors"] += 1
    args.verified.append(facts)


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
    def native_resume(payload):
        reply = mcp.post("tools/call", {"name":name("scope.resume"), "arguments":payload})
        result = reply.get("structuredContent")
        if not isinstance(result,dict) or (reply.get("isError") and not result.get("error")):
            raise AssertionError("missing native resume receipt")
        return result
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
    permissions=sorted({by_op[k]["neededPermission"] for k in ("branches.list","organization.get","resources.get","scope.resume","operation.get")})
    change_grant(origin,owner,http,session_id,seed,branch_expected(read,seed)["policyRevision"],"control.grant",permissions)
    change_grant(origin,owner,http,session_id,scope,branch_expected(read,scope)["policyRevision"],"control.grant",
                 sorted(set(permissions)|{"sobol:model:select:"+model_id}))
    allocation=allocate_receiver_budget(args,origin,secret,seed,scope,read,funding)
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
    wire_inputs = []
    route_count = 0
    def restored_call(request, ordinal):
        nonlocal route_count
        route_count += 1
        from transfer_context import receiver_user_inputs
        wire_inputs.append({"ordinal":ordinal,**receiver_user_inputs(request,order["id"],pending,source)})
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
        before_posts = len(local.request_digests)
        before_http = len(local.received)
        command_ns=time.monotonic_ns()
        issued, _ = receiver_command(args, "S20", "scope.resume",
            lambda: product_command(surface, "S20", "scope.resume", scope,
                {"reason":"Verify the pending portable obligation after external reconciliation"},
                lambda: branch_expected(read,scope), native_resume))
        started_ns=time.monotonic_ns()
        approvals=[]
        def approve(row):
            if physical and not approvals:
                approve_bounded_command(args,origin,secret,row,command,approvals)
        completed = None
        try:
            completed=observe_settlement(args.receiver_database,order["id"],issued["operationId"],started_ns/1_000_000_000+120,approve)
            from transfer_context import elapsed_within
            elapsed_ms=elapsed_within(started_ns,time.monotonic_ns(),120000)
        finally:
            observed = (len(local.request_digests)-before_posts, route_count, len(wire_inputs), len(physical),
                        len(local.received)-before_http)
            receiver_progress(args, order["id"], issued["operationId"], local.selection, model_id,
                              pending, observed, len(approvals), completed is not None)
        if len(wire_inputs)!=2:
            raise AssertionError("fresh native result has no complete two-request input observation")
        if len(physical)!=2 or "observedDescriptorSha256" not in physical[-1]:
            raise AssertionError("fresh B turn did not physically read the exact archived workspace")
        from handoff_host import machine
        fresh_sessions = session_fingerprints(session_id,completed,machine(origin)["installationSha256"])
        require_fresh_sessions(source["sessionFingerprints"],fresh_sessions)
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
                "elapsedFromResumeReceiptMs":elapsed_ms,"resumeCallMs":(started_ns-command_ns)//1_000_000,"freshPhysicalUserInputs":wire_inputs,
                "sourceSessionFingerprints":source["sessionFingerprints"],"receiverSessionFingerprints":fresh_sessions,
                "allocation":allocation["operationId"],"issued":issued["operationId"],"sourceExternalEffectResubmitted":False}
    finally:
        local.routes.pop(order["id"],None)
