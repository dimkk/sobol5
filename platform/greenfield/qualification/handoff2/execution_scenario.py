"""Qualify one authorized native Sobol order against a real stock OpenCode instance."""
import base64
import contextlib
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import time
import urllib.request

from handoff_host import branch_expected, canonical
from native_mcp import NoRedirect
from office_mcp_scenario import administrative_token, change_grant, owner_command, request_id
from rendezvous import owner_rpc, public_rpc


def approve_bounded_command(args, origin, bootstrap, row, command, approved):
    inspected = public_rpc(args, origin, bootstrap, "orchestration.getThreadProjection", {"threadId":row["thread"]})
    pending = {r["id"]:r for r in inspected["runtimeRequests"] if r["status"]=="pending"}
    if not pending:
        return
    if len(pending)!=1 or len(approved):
        raise AssertionError("work order requested an unplanned or repeated native permission")
    rid, request = next(iter(pending.items()))
    items = [x for x in inspected["turnItems"] if x["threadId"]==row["thread"] and x["runId"]==row["run"]]
    event = next((x for x in items if x["type"]=="approval_request" and x["requestId"]==rid), None)
    turn = next((t for t in inspected["providerTurns"] if event and t["id"]==event["providerTurnId"]), None)
    if not event or not turn or turn["runAttemptId"]!=row["attempt"] or request["providerTurnId"]!=turn["id"] or event.get("fullAccessOverride"):
        raise AssertionError("native approval does not identify the exact running producer attempt")
    command_item = next((x for x in items if x["type"]=="command_execution" and x["input"]==command and (
        x.get("parentItemId")==event["id"] or event.get("parentItemId")==x["id"])), None)
    if not command_item and not any(event.get(k)==command for k in ("prompt","reason","title")):
        raise AssertionError("native approval does not identify the exact bounded fixture command")
    public_rpc(args, origin, bootstrap, "orchestration.dispatchCommand", {"type":"runtime-request.respond",
           "commandId":request_id(),"threadId":row["thread"],"requestId":rid,"decision":"accept"})
    approved.append(rid)


def observe_settlement(database, order, activation, until, approval=None):
    query = """
      SELECT j.thread,j.run,j.attempt,j.native_session,j.provider_session,j.model,j.settled,a.generation+1 AS generation,
             c.settlement,r.status AS run_status,t.status AS attempt_status
      FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
      LEFT JOIN sobol_control_charges c ON c.attempt=j.attempt
      LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
      LEFT JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run
      WHERE j.order_id=? AND j.activation=?"""
    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_physical'").fetchone():
            query = query.replace("c.settlement,", """COALESCE(c.settlement, (
              SELECT json_array(SUM(json_extract(w.settlement,'$[0]')),SUM(json_extract(w.settlement,'$[1]')))
              FROM sobol_control_native_physical p JOIN sobol_control_charges w ON w.attempt=p.attempt
              WHERE p.turn_attempt=j.attempt HAVING COUNT(*)>0 AND COUNT(*)=COUNT(w.settlement))) AS settlement,""")
        next_approval_check = 0
        while time.monotonic() < until:
            rows = db.execute(query, (order, activation)).fetchall()
            if len(rows) > 1:
                raise AssertionError("one admitted work order spawned multiple native submissions")
            if rows:
                row = dict(rows[0])
                if (approval and row["run_status"]=="running" and row["attempt"] and time.monotonic() >= next_approval_check):
                    approval(row)
                    next_approval_check = time.monotonic() + 3
                if row["run_status"] in {"cancelled", "failed"} or row["attempt_status"] in {"cancelled", "failed"}:
                    raise AssertionError("the canonical T3 work order failed following admission")
                if row["settled"] and row["settlement"] is not None and row["run_status"] == row["attempt_status"] == "completed":
                    return row
            time.sleep(.2)
    raise TimeoutError("native attempt did not reach matching terminal run, attempt and Sobol budget settlement")


def seed_topology(fixture, scope, mcp, protocol, read):
    nodes = fixture["organization"]["nodes"]
    edges = fixture["organization"]["dependencies"]
    root = read("organization.get", scope)["data"]
    original = root["entities"]
    org = next(e for e in original if e["kind"] == "organization" and e["parentId"] is None)
    ids = {"org": org["id"], "advisor": root["advisorId"]}
    receipts = []
    def mutate(op, arguments):
        receipt = mcp.call(protocol(op), {"scope": scope, "requestId": request_id(), "expected": branch_expected(read, scope), "args": arguments})
        if receipt["status"] != "succeeded":
            raise AssertionError("native topology action did not commit " + op)
        receipts.append(receipt["commitSeq"])
        return receipt["resultRef"]["id"]
    for record in nodes:
        alias = record["alias"]
        if alias in ids:
            continue
        if record["kind"] == "module":
            change = {"action":"create_module","parentId":ids[record["parentAlias"]],"name":alias,"guardianId":ids["advisor"]}
        else:
            definition = {"id":"qualification-" + alias, "digest":"sha256:" + hashlib.sha256(canonical(record)).hexdigest()}
            change = {"action":"create_matryoshka","parentId":ids[record["parentAlias"]],"name":alias,"definitionRef":definition}
        ids[alias] = mutate("structure.change", change)
        if record["role"] == "keeper":
            mutate("structure.change", {"action":"assign_role","entityId":ids[alias],"role":"guardian"})
            mutate("structure.change", {"action":"set_guardian","moduleRootId":ids[record["parentAlias"]],"guardianId":ids[alias]})
        if record["initialState"] == "inactive":
            mutate("structure.change", {"action":"deactivate","entityId":ids[alias],"reason":"Frozen dormant fixture member"})
    for edge in edges:
        mutate("dependency.change", {"action":"add","fromId":ids[edge["from"]],"toId":ids[edge["to"]],
                                    "relation":edge["type"],"sourceBranchId":None})
    fixed = {"mode":"at","branchId":scope["branchId"],"commitSeq":receipts[-1]}
    snapshot = read("organization.get", scope, fixed)["data"]["entities"]
    by_id = {row["id"]:row for row in snapshot}
    if set(by_id) != set(ids.values()) or len(by_id) != len(nodes):
        raise AssertionError("frozen topology lost or duplicated a canonical member")
    for record in nodes:
        member = by_id[ids[record["alias"]]]
        role = {"advisor":"advisor", "keeper":"guardian","executor":"worker","researcher":"worker","reviewer":"worker",None:None}[record["role"]]
        parent = ids.get(record["parentAlias"])
        if (member["parentId"] != parent or member["role"] != role
                or member["kind"] != ("organization" if record["kind"] == "module" else record["kind"])):
            raise AssertionError("immutable native topology differs at " + record["alias"])
    listed = read("dependencies.list", scope, fixed)["data"]["items"]
    expected = {(ids[e["from"]],ids[e["to"]],e["type"]) for e in edges}
    actual = {(e["fromId"],e["toId"],e["relation"]) for e in listed}
    if actual != expected or any(e["external"] for e in listed):
        raise AssertionError("fixed native dependency graph differs from the three seeded edges")
    return ids, {"commitSeq":receipts[-1], "members":len(nodes), "dependencies":len(edges),
                 "nativeMutations":len(receipts), "fixtureDigest":hashlib.sha256(canonical(fixture)).hexdigest()}


def producer_script(plan):
    trace = []
    def reply(request, ordinal):
        functions = {t["function"]["name"]: t["function"] for t in request["tools"]}
        replies = [m for m in request["messages"] if m.get("role") == "tool"]
        if not trace:
            physical_messages = json.dumps(request.get("messages",[]),ensure_ascii=False)
            expected_digest = "sha256:" + hashlib.sha256(canonical({"steps":plan["steps"]})).hexdigest()
            if plan["planRef"]["digest"] not in physical_messages or expected_digest not in physical_messages:
                trace.append({"fault":"issued provider capsule omitted committed plan identity/content"})
                return "Frozen application plan was unavailable."
            selected = next((n for n in ("bash", "shell") if n in functions), None)
            if not selected:
                trace.append({"fault":"bounded shell unavailable","offered":sorted(functions)[:80]})
                return "The fixture compilation tool was unavailable."
            fields = functions[selected]["parameters"]
            arguments = {"command":"mkdir -p results && cp app.mjs results/app.mjs"}
            if "description" in fields.get("properties", {}):
                arguments["description"] = "Freeze the seeded shared tally for independent review"
            if any(k not in arguments for k in fields.get("required", [])):
                trace.append({"fault":"native shell input schema differs","required":fields.get("required")})
                return "The frozen fixture cannot issue this shell schema."
            trace.append({"ordinal":ordinal, "tool":selected,
                          "argumentSha256":hashlib.sha256(canonical(arguments)).hexdigest()})
            return {"name":selected,"arguments":arguments}
        if len(trace) == 1 and replies and "fault" not in trace[0]:
            trace.append({"ordinal":ordinal,"outcomeSha256":hashlib.sha256(canonical(replies[-1])).hexdigest()})
            return "FIXTURE_DEFECT_CANDIDATE"
        trace.append({"fault":"missing or repeated frozen build outcome"})
        return "Stopped at unexpected fixture state."
    return reply,trace


def frozen_seed(args):
    directory = Path(__file__).parent
    good = (directory / "shared-canvas.mjs").read_bytes()
    from tally_grading import GOOD, BAD
    if good.count(GOOD) != 1 or BAD in good:
        raise AssertionError("independent tally source lost its unique controlled increment")
    return {"app.mjs":good.replace(GOOD,BAD),"reviewer-contract.py":(directory / "tally_contract.py").read_bytes()}


def output_artifact(args, database, order, scope, thread, read, expected, *, repair=False):
    from tally_grading import grade
    deadline = time.monotonic() + 30
    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        rows = []
        while not rows and time.monotonic() < deadline:
            rows = connection.execute("""
              SELECT c.artifact_key,c.oid,b.namespace,j.sealed_tree FROM sobol_control_native_results c
              JOIN sobol_control_native_orders j USING(thread) JOIN sobol_control_activations a ON a.id=j.activation
              JOIN sobol_org_branches b ON b.branch=a.branch
              WHERE c.thread=? AND j.order_id=? AND c.path='results/app.mjs'""",(thread,order)).fetchall()
            if not rows:
                time.sleep(.2)
    if len(rows) != 1 or not rows[0][3]:
        raise AssertionError("native terminal turn did not publish its one immutable expected result and workspace")
    key, oid, namespace, tree = rows[0]
    store = database.parents[2] / "artifacts.git"
    blob = subprocess.check_output(["git","--git-dir",store,"cat-file","blob",oid])
    if blob != expected:
        raise AssertionError("published producer artifact differs from the independently frozen defect")
    # Resolve the public entity ID from the source snapshot. Source keys
    # never authorize read access. The public artifact receipt proves scope.
    cut = read("organization.get",scope)
    public_id = "s5." + base64.urlsafe_b64encode(bytes.fromhex(namespace)).rstrip(b"=").decode() + "." + base64.urlsafe_b64encode(str(key).encode()).rstrip(b"=").decode()
    if public_id not in {e["id"] for e in cut["data"]["entities"] if e["kind"]=="artifact"}:
        raise AssertionError("sealed artifact did not appear in the canonical scope")
    ref = {"id":public_id,"digest":"sha256:"+hashlib.sha256(blob).hexdigest()}
    artifact = read("artifact.get",scope,arguments={"artifactRef":ref})["data"]["artifact"]
    if artifact["producerWorkOrderId"] != order or artifact["availability"] != "available":
        raise AssertionError("owner and native public artifact disagree on producer or availability")
    marker = "fixed" if repair else "defective"
    frozen = args.output.with_suffix("."+marker+".tally.mjs")
    with frozen.open("xb") as out:
        out.write(blob)
    location = args.output.with_suffix("."+marker+".grader")
    observed, _ = grade(frozen,Path(__file__).with_name("shared-canvas.mjs"),location,
                        args.kit/"generation/bin/node",args.playwright_root,args.chromium,"raw-source")
    if (observed["decision"],observed["evidence"]["clickTotals"]) != (("accepted",[1,2]) if repair else ("repair",[2,4])):
        raise AssertionError("independent physical grader observed the wrong behavior for the native producer phase")
    return {"ref":ref,"workspaceTree":tree,"artifactOid":oid,"observed":observed}


def exercise(args, origin, bootstrap, session_id, mcp, specs, database, standard, witness, previous_scope):
    fixture = json.loads(Path(__file__).with_name("organization.fixture.v1.json").read_bytes())
    by_op = {op["operation"]: op for op in specs}
    here = lambda op: by_op[op]["mcpName"]
    def read(op, scope, point=None, arguments=None):
        return mcp.call(here(op), {"scope": scope, "args": arguments or {}, "readPoint": point or {"mode": "live"}})
    def owner_op(kind, op, payload):
        return owner_rpc(args, origin, bootstrap, kind, op, payload)
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    owner = administrative_token(origin, bootstrap, http)
    model = {"instanceId": "opencode", "model": witness.selection}
    project = public_rpc(args, origin, bootstrap, "projects.mutate", {"type": "project.update",
            "commandId": request_id(), "projectId": standard["nativeProject"], "defaultModelSelection": model})
    if project["id"] != standard["nativeProject"] or project["defaultModelSelection"] != model:
        raise AssertionError("native project did not retain the selected registered model")
    # Native owner can read its old installation's current policy after grants changed.
    policy = owner_op("Query", "capabilities.get", {"scope": previous_scope, "args": {},
                      "readPoint": {"mode": "live"}})["data"]["policyRevision"]
    definition = {"id": "native-qualification-advisor", "digest": "sha256:" + hashlib.sha256(b"advisor 4387").hexdigest()}
    created = owner_op("Command", "organization.create", {"requestId": request_id(), "expected": {"policyRevision": policy},
                      "args": {"name": fixture["organization"]["name"], "initialState": "paused", "advisorDefinitionRef": definition}})
    scope = created["resultRef"]["scope"]
    model_id = "t3." + hashlib.sha256(canonical(["opencode", witness.selection])).hexdigest()
    owner_cap = owner_op("Query", "capabilities.get", {"scope": scope, "args": {}, "readPoint": {"mode": "live"}})["data"]
    if model_id not in owner_cap["allowedModelIds"]:
        raise AssertionError("installed T3 registry did not expose the selected stock deterministic model")
    allowed = sorted({by_op[k]["neededPermission"] for k in ("resources.get", "branches.list", "organization.get",
            "entity.get", "workOrder.create", "operation.get", "scope.resume", "capabilities.get",
            "structure.change", "dependency.change", "dependencies.list", "artifact.get", "plan.set", "plan.get",
            "workOrder.assign","workOrder.update","acceptance.request","acceptance.record","acceptance.get","scope.pause","checkpoint.create")})
    change_grant(origin, owner, http, session_id, scope, owner_cap["policyRevision"], "control.grant", [*allowed, "sobol:model:select:" + model_id])
    if model_id not in read("capabilities.get", scope)["data"]["allowedModelIds"]:
        raise AssertionError("scoped native MCP did not receive its separately authorized registered selection")
    ids, topology = seed_topology(fixture, scope, mcp, here, read)
    args.verified.append({"phase":"frozen-native-fixture-topology", **topology})
    draft = {"scope": scope, "requestId": request_id(), "expected": branch_expected(read, scope),
             "args": {"title": "Repair the shared tally", "description": witness.prompt + " Every click must add one hit shared by two clients after a Node restart.",
                      "criteria": {"kind": "draft", "draft": {"items": [{"id": "two-clients",
                         "description": "Two independent clients score 1 and 2 and both see 2 after a Node restart.",
                         "verification": {"kind": "test", "instruction": "Click both canvases, restart Node, then verify both totals and distinct stable identities."},
                         "required": True}]}}, "assigneeId": ids["builder"], "parentWorkOrderId": None, "priority": "normal"}}
    work = mcp.call(here("workOrder.create"), draft)
    if work["status"] != "succeeded":
        raise AssertionError("external scoped draft was not committed")
    order = work["resultRef"]["id"]
    steps = [{"id":"appearance","text":"Adjust the tally appearance",
              "verify":"Capture both rendered clients; independent grading checks pointer behavior."}]
    plan_write = mcp.call(here("plan.set"), {"scope":scope,"requestId":request_id(),"expected":branch_expected(read,scope),
                     "args":{"workOrderId":order,"basedOnPlanVersion":None,"steps":steps}})
    plan = read("plan.get",scope,arguments={"workOrderId":order})["data"]
    if plan_write["status"]!="succeeded" or plan["steps"]!=steps or plan["planVersion"]!=1:
        raise AssertionError("native plan marker is not the committed first version")
    files = frozen_seed(args)
    control = {"op":"control.stageInput","requestId":request_id(),"scope":scope,
               "expected":branch_expected(read,scope),"workOrderId":order,"reviewInputPath":"app.mjs",
               "files":[{"path":path,"contentBase64":base64.b64encode(body).decode(),"executable":False}
                        for path,body in files.items()]}
    staged = owner_command(origin,owner,http,control)
    if owner_command(origin,owner,http,control) != staged or {x["path"]:x["digest"] for x in staged["inputs"]} != {
            path:"sha256:" + hashlib.sha256(body).hexdigest() for path,body in files.items()}:
        raise AssertionError("native installation did not seal the exact frozen input idempotently")
    args.verified.append({"phase":"immutable-native-work-input","tree":staged["tree"],
                          "blobDigests":{x["path"]:x["digest"] for x in staged["inputs"]}})
    handler, script = producer_script(plan)
    from physical_request_witness import PhysicalRequestWitness
    wire = PhysicalRequestWitness(database, order, witness, args.verified)
    witness.routes[order] = wire.receive(handler)
    opening = owner_command(origin, owner, http, {"op": "control.fund", "requestId": request_id(), "scope": scope,
             "expected": branch_expected(read, scope), "authorizationRef": {"id": "deterministic-4387", "digest": definition["digest"]},
             "amount": {"money": {"currency": "XTS", "minorUnits": 100000}, "tokens": 100000, "wallTimeMs": None},
             "tariff": {"inputTokenMinorUnits": 1, "outputTokenMinorUnits": 4, "maxWallMs": 10000}})
    before = len(witness.request_digests)
    command = {"scope": scope, "requestId": request_id(), "expected": branch_expected(read, scope),
               "args": {"reason": "Start the explicitly funded deterministic native work order"}}
    ack = mcp.call(here("scope.resume"), command)
    if ack["status"] not in {"accepted", "running", "succeeded"} or not ack["operationId"]:
        raise AssertionError("native owner did not admit the funded work order")
    args.verified.append({"phase": "funded-native-order-submitted", "workOrder": order,
                          "budget": opening["budgetId"], "operation": ack["operationId"]})
    stop = time.monotonic() + 150
    while time.monotonic() < stop:
        receipt = read("operation.get", scope, arguments={"requestId": command["requestId"]})["data"]["receipt"]
        if receipt["status"] == "succeeded":
            break
        if receipt["status"] in {"rejected", "failed", "unknown"}:
            raise AssertionError("Funded native activation entered " + receipt["status"] + ": " + str((receipt["error"] or {}).get("code")))
        time.sleep(.25)
    else:
        raise TimeoutError("native activation receipt never observed the admitted T3 turn")
    if receipt["operationId"] != ack["operationId"] or receipt["phase"] != "running":
        raise AssertionError("activation advanced a different work order or failed to reach dispatch")
    approved = []
    def approval(row):
        if script and not approved:
            approve_bounded_command(args,origin,bootstrap,row,"mkdir -p results && cp app.mjs results/app.mjs",approved)
    settled = observe_settlement(database, order, ack["operationId"], stop, approval)
    wire.verify(fixture)
    if len(script) != 2 or "outcomeSha256" not in script[1]:
        raise AssertionError("physical deterministic build did not observe one tool and its result: " + str(script)[:160])
    if (len(witness.request_digests) != before + 2 or json.loads(settled["settlement"]) != [34, 10]
            or settled["model"] != witness.selection or not all(settled[k] for k in ("thread", "run", "attempt", "native_session", "provider_session"))):
        raise AssertionError("native attempt, registered deterministic provider and measured usage disagree")
    account = read("resources.get", scope)["data"]["total"]
    if (account["tokens"] != 44 or account["spent"] != {"currency": "XTS", "minorUnits": 74}
            or account["reserved"] != {"currency": "XTS", "minorUnits": 0}):
        raise AssertionError("budget did not settle exactly the physical provider usage")
    view = read("entity.get", scope, arguments={"entityId": order})["data"]
    if (view["entity"]["nativeSessionId"] != settled["native_session"]
            or settled["thread"] not in {link["ref"] for link in view["links"] if link["kind"] == "t3_session"}):
        raise AssertionError("Office projects a different native session from T3")
    product = output_artifact(args,database,order,scope,settled["thread"],read,files["app.mjs"])
    args.verified.append({"phase":"real-producer-frozen-rejection","ref":product["ref"],"clicks":[2,4]})
    reviewed = None
    if args.rendezvous:
        from signed_scenario import repair_and_review
        reviewed = repair_and_review(args,origin,bootstrap,database,mcp,here,read,witness,scope,order,ids,files,
                                     staged,settled,product,plan,draft,session_id,[*allowed,"sobol:model:select:"+model_id])
        args.verified.append(reviewed)
    return {"phase": "funded-organizational-native-work-order", "seed": 4387, "signedRepair":reviewed,
            "workOrderId": order, "runtimeId": settled["thread"], "runId": settled["run"],
            "attemptId": settled["attempt"], "nativeSessionId": settled["native_session"],
            "providerSessionId": settled["provider_session"], "modelId": model_id,
            "physicalRequestSha256": witness.request_digests[before:], "inputTokens": 34, "outputTokens": 10,
            "script":script,"frozenProduct":product,"boundedNativeApprovals":approved,
            "settledMoney": account["spent"], "funding": opening["budgetId"], "operator": "independently-granted-external-MCP", "topology":topology}
