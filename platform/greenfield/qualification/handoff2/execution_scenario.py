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
    # Keep the original public item identities independently of the final repair verdict.
    # A textual match or a missing association cannot establish the #120 parent binding.
    exact_commands = [x for x in items if x["type"]=="command_execution" and x["input"]==command]
    args.verified.append({"phase":"installed-bounded-native-approval","requestId":rid,
                          "threadId":row["thread"],"runId":row["run"],"runAttemptId":turn["runAttemptId"],
                          "providerTurnId":turn["id"],"approvalItemId":event["id"],
                          "approvalParentItemId":event.get("parentItemId"),
                          "expectedCommandSha256":hashlib.sha256(command.encode()).hexdigest(),
                          "exactCommandItems":[{"id":x["id"],"parentItemId":x.get("parentItemId"),
                                                "providerTurnId":x.get("providerTurnId")} for x in exact_commands],
                          "matchedCommandItemId":command_item["id"] if command_item else None,
                          "exactTextMatch":any(event.get(k)==command for k in ("prompt","reason","title"))})
    if not command_item and not any(event.get(k)==command for k in ("prompt","reason","title")):
        raise AssertionError("native approval does not identify the exact bounded fixture command")
    public_rpc(args, origin, bootstrap, "orchestration.dispatchCommand", {"type":"runtime-request.respond",
           "commandId":request_id(),"threadId":row["thread"],"requestId":rid,"decision":"accept"})
    approved.append(rid)


def observe_settlement(database, order, activation, until, approval=None, *, require_seal=False):
    query = """
      SELECT j.thread,j.run,j.attempt,j.native_session,j.provider_session,j.model,j.settled,j.sealed_tree,a.generation+1 AS generation,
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
                # Usage and workspace closure are separate writer transactions.
                # A following branch mutation must read its expected revision after
                # attachNativeWorkspace has committed this exact attempt's tree.
                sealed = row.pop("sealed_tree")
                if (row["settled"] and row["settlement"] is not None
                        and row["run_status"] == row["attempt_status"] == "completed"):
                    if not require_seal:
                        return row
                    if sealed is not None:
                        if (not isinstance(sealed,str) or len(sealed) not in (40,64)
                                or any(c not in "0123456789abcdef" for c in sealed)):
                            raise AssertionError("invalid native workspace seal")
                        return row
            time.sleep(.2)
    if require_seal:
        raise TimeoutError("native attempt did not reach completed run, budget settlement and workspace seal")
    raise TimeoutError("native attempt did not reach matching terminal run, attempt and Sobol budget settlement")


def fixed_pages(read, operation, scope, cut, arguments, collection):
    pages, items, cursors = [], [], set()
    cursor = None
    while True:
        page = {"limit": 8, "cursor": cursor}
        request = {"scope": scope, "readPoint": cut, "args": arguments, "page": page}
        response = read(operation, scope, cut, arguments, page=page)
        if (response["readPoint"]["branchId"] != cut["branchId"]
                or response["readPoint"]["commitSeq"] != cut["commitSeq"]):
            raise AssertionError("The installed query escaped its fixed organization cut")
        subset = response["data"][collection]
        pagination = response["page"]
        if pagination["returned"] != len(subset):
            raise AssertionError("A fixed query page reported a different row count")
        pages.append({"operation": operation, "request": request, "response": response})
        items.extend(subset)
        cursor = pagination["nextCursor"]
        if not pagination["hasMore"]:
            if cursor is not None:
                raise AssertionError("The terminal page has a continuation cursor")
            return pages, items
        if not cursor or cursor in cursors or not subset:
            raise AssertionError("The installed query did not advance its page")
        cursors.add(cursor)


def seed_topology(fixture, scope, mcp, protocol, read, *, owner_write=None, expected_actor="installation-owner"):
    nodes = fixture["organization"]["nodes"]
    edges = fixture["organization"]["dependencies"]
    root = read("organization.get", scope)["data"]
    original = root["entities"]
    org = next(e for e in original if e["kind"] == "organization" and e["parentId"] is None)
    ids = {"org": org["id"], "advisor": root["advisorId"]}
    receipts = []
    def mutate(op, arguments):
        payload = {"scope": scope, "requestId": request_id(), "expected": branch_expected(read, scope), "args": arguments}
        receipt = owner_write(op, payload) if owner_write else mcp.call(protocol(op), payload)
        if owner_write and receipt["audit"]["actorRef"] != expected_actor:
            raise AssertionError("frozen topology mutation lacks the installed owner identity")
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
    members, snapshot = fixed_pages(read, "organization.get", scope, fixed, {"includeInactive": True}, "entities")
    active, visible = fixed_pages(read, "organization.get", scope, fixed, {"includeInactive": False}, "entities")
    dormant = {ids[record["alias"]] for record in nodes if record["initialState"] == "inactive"}
    active_ids = [row["id"] for row in visible]
    if len(active_ids) != len(set(active_ids)) or set(active_ids) != set(ids.values()) - dormant:
        raise AssertionError("The fixed active membership did not exclude precisely the dormant fixture members")
    by_id = {row["id"]:row for row in snapshot}
    if set(by_id) != set(ids.values()) or len(by_id) != len(nodes) or len(snapshot) != len(by_id):
        raise AssertionError("frozen topology lost or duplicated a canonical member")
    for record in nodes:
        member = by_id[ids[record["alias"]]]
        role = {"advisor":"advisor", "keeper":"guardian","executor":"worker","researcher":"worker","reviewer":"worker",None:None}[record["role"]]
        parent = ids.get(record["parentAlias"])
        if (member["parentId"] != parent or member["role"] != role
                or member["kind"] != ("organization" if record["kind"] == "module" else record["kind"])):
            raise AssertionError("immutable native topology differs at " + record["alias"])
    links, listed = fixed_pages(read, "dependencies.list", scope, fixed, {}, "items")
    expected = {(ids[e["from"]],ids[e["to"]],e["type"]) for e in edges}
    actual = {(e["fromId"],e["toId"],e["relation"]) for e in listed}
    if actual != expected or len(listed) != len(actual) or any(e["external"] for e in listed):
        raise AssertionError("fixed native dependency graph differs from the three seeded edges")
    return ids, {"commitSeq":receipts[-1], "members":len(nodes), "dependencies":len(edges),
                 "nativeMutations":len(receipts), "fixtureDigest":hashlib.sha256(canonical(fixture)).hexdigest(),
                 "membersWithInactive":members, "membersWithoutInactive":active, "dependencyPages":links}


def producer_script(plan):
    trace = []
    def reply(request, ordinal):
        functions = {t["function"]["name"]: t["function"] for t in request["tools"]}
        replies = [m for m in request["messages"] if m.get("role") == "tool"]
        if not trace:
            physical_messages = json.dumps(request.get("messages",[]),ensure_ascii=False)
            expected_digest = "sha256:" + hashlib.sha256(canonical({"steps":plan["steps"]})).hexdigest() if plan else None
            if plan and (plan["planRef"]["digest"] not in physical_messages or expected_digest not in physical_messages):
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


def scoped_result(read, scope, order, ref, proof):
    # A live cursor belongs to the live request. Start the fixed query at page one
    # and keep the same scope, credential, page limit and read point on every page.
    head = read("organization.get", scope, page={"limit":1})["readPoint"]
    if head["branchId"] != scope["branchId"]:
        raise AssertionError("artifact head belongs to a different branch")
    point = {"mode":"at", "branchId":scope["branchId"], "commitSeq":head["commitSeq"]}
    proof["cut"] = head
    ids, cursors = set(), set()
    matched = []
    cursor = None
    while True:
        page_args = {"limit":50}
        if cursor is not None:
            page_args["cursor"] = cursor
        result = read("organization.get", scope, point, page=page_args)
        if result["readPoint"] != head or result["data"]["organizationId"] != scope["organizationId"]:
            raise AssertionError("artifact enumeration left its fixed scope or cut")
        entities, page = result["data"]["entities"], result["page"]
        nxt = page["nextCursor"]
        if (type(page["hasMore"]) is not bool or type(page["returned"]) is not int
                or not 0 <= page["returned"] == len(entities) <= page_args["limit"]
                or (page["hasMore"] and (not entities or not isinstance(nxt,str) or not nxt or nxt in cursors))
                or (not page["hasMore"] and nxt is not None)):
            raise AssertionError("inconsistent public artifact continuation")
        hits = [e for e in entities if e["id"] == ref["id"]]
        digest = lambda token: hashlib.sha256(token.encode()).hexdigest() if token is not None else None
        proof["pages"].append({"returned":len(entities), "cursorSha256":digest(cursor), "nextCursorSha256":digest(nxt),
                               "hasMore":page["hasMore"], "targetMatches":len(hits)})
        for entity in entities:
            if entity["id"] in ids:
                raise AssertionError("public artifact enumeration repeated an entity")
            ids.add(entity["id"])
        matched.extend(hits)
        if not page["hasMore"]:
            break
        cursors.add(nxt)
        cursor = nxt
    if len(matched) != 1 or matched[0]["kind"] != "artifact":
        raise AssertionError("sealed artifact did not appear in the complete canonical scope")
    located = read("artifact.get",scope,point,arguments={"artifactRef":ref})
    artifact = located["data"]["artifact"]
    proof["actual"] = {k:artifact[k] for k in ("id","digest","producerWorkOrderId","availability")}
    if (located["readPoint"] != head or proof["actual"] != {**ref,"producerWorkOrderId":order,"availability":"available"}):
        raise AssertionError("artifact bytes, scope, producer or availability differs at the fixed cut")


def output_artifact(args, database, order, scope, thread, read, expected, *, repair=False, marker=None):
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
    public_id = "s5." + base64.urlsafe_b64encode(bytes.fromhex(namespace)).rstrip(b"=").decode() + "." + base64.urlsafe_b64encode(str(key).encode()).rstrip(b"=").decode()
    ref = {"id":public_id,"digest":"sha256:"+hashlib.sha256(blob).hexdigest()}
    proof = {"phase":"installed-scoped-output-artifact", "stage":marker or ("fixed" if repair else "defective"),
             "scope":dict(scope), "expected":{**ref,"producerWorkOrderId":order}, "pages":[]}
    args.verified.append(proof)
    scoped_result(read, scope, order, ref, proof)
    marker = marker or ("fixed" if repair else "defective")
    frozen = args.output.with_suffix("."+marker+".tally.mjs")
    with frozen.open("xb") as out:
        out.write(blob)
    location = args.output.with_suffix("."+marker+".grader")
    observed, _ = grade(frozen,Path(__file__).with_name("shared-canvas.mjs"),location,
                        args.kit/"generation/bin/node",args.playwright_root,args.chromium,"raw-source")
    if (observed["decision"],observed["evidence"]["clickTotals"]) != (("accepted",[1,2]) if repair else ("repair",[2,4])):
        raise AssertionError("independent physical grader observed the wrong behavior for the native producer phase")
    return {"ref":ref,"workspaceTree":tree,"artifactOid":oid,"observed":observed}


def stage_fixture_assets(origin, owner, http, scope, order, files, read, *, purpose=None):
    command = {"op": "control.stageInput", "requestId": request_id(), "scope": scope,
               "expected": branch_expected(read, scope), "workOrderId": order, "reviewInputPath": "app.mjs",
               "files": [{"path": path, "contentBase64": base64.b64encode(body).decode(), "executable": False}
                         for path, body in files.items()]}
    if purpose:
        command["purpose"] = purpose
        if purpose=="managed-work-plan":
            command["workerPreview"]={"runtime":"node","entry":"app.mjs","args":["/state/score.json","41073"],
                                      "url":"http://127.0.0.1:41073/"}
    receipt = owner_command(origin, owner, http, command)
    if purpose and receipt.get("purpose") != purpose:
        raise AssertionError("installed owner input lost its explicit managed plan purpose")
    receipt_digests = {i["path"]: i["digest"] for i in receipt["inputs"]}
    expected = {p: "sha256:" + hashlib.sha256(blob).hexdigest() for p, blob in files.items()}
    if receipt["workOrderId"] != order or receipt_digests != expected or owner_command(origin, owner, http, command) != receipt:
        raise AssertionError("installed asset import lost the exact order, bytes or replay receipt")
    return receipt


def freeze_transfer_base(mcp, name, scope, stage):
    """Observe the sealed input workspace while the producer is still paused."""
    if stage["scope"] != {**scope, "rootId": stage["workOrderId"]}:
        raise AssertionError("producer input belongs to a different transfer branch or order")
    request = {
        "scope": scope, "requestId": request_id(),
        "expected": {key: stage[key] for key in ("branchRevision", "policyRevision", "activationGeneration")},
        "args": {"fromReadPoint": {"mode": "at", "branchId": scope["branchId"], "commitSeq": stage["commitSeq"]},
                 "continuation": "portable", "closureRequired": True, "label": "Before independent tally execution"},
    }
    receipt = mcp.call(name("checkpoint.create"), request)
    ref = receipt.get("resultRef") or {}
    if (receipt["status"] != "succeeded" or receipt["requestId"] != request["requestId"]
            or receipt["commitSeq"] <= stage["commitSeq"] or receipt["branchRevision"] != stage["branchRevision"]
            or ref.get("scope") != scope or ref.get("kind") != "checkpoint" or not ref.get("digest")
            or mcp.call(name("checkpoint.create"), request) != receipt):
        raise AssertionError("the sealed producer input did not yield a stable portable checkpoint")
    return {"phase": "staged-input-transfer-base", "request": request, "receipt": receipt}


def delegate_fixture_work(args, origin, bootstrap, database, witness, scope, ids, draft, opening, read, owner_op, owner, http, files, *, surface, actor):
    from advisor_scenario import native_office_actor
    from signed_scenario import instance_key

    def owner_mutation(op, target, arguments, *, evidence=None):
        payload = {"scope":target,"expected":branch_expected(read,target),"requestId":request_id(),"args":arguments}
        receipt = owner_op("Command", op, payload)
        if receipt["status"] not in {"succeeded", "accepted", "running"}:
            raise AssertionError(op + " refused the explicit owner preparation: " + str(receipt.get("error")))
        if evidence is not None:
            evidence.update(operation=op, request=payload, response=receipt)
        return receipt

    surface.prepare("S07","workOrder.create",scope)
    work = surface.invoke("S07","workOrder.create",{**draft,"expected":branch_expected(read,scope)})
    if work["status"] != "succeeded" or work["audit"]["actorRef"] != actor:
        raise AssertionError("the installed owner did not issue the work to keeper_product")
    parent = work["resultRef"]["id"]
    parent_scope = {**scope, "rootId": parent}
    summary = read("workOrders.list", scope)["data"]["items"]
    prior = next(item for item in summary if item["id"] == parent)
    if prior["assigneeId"] != ids["keeper_product"]:
        raise AssertionError("the issuer's order was not assigned to the frozen module keeper")
    parent_input = stage_fixture_assets(origin, owner, http, parent_scope, parent, files, read)
    args.verified.append({"phase": "E2E-01.S07", "ownerReceipt": work, "keeperId": ids["keeper_product"],
                          "parentOrderId": parent, "criteriaRef": prior["criteriaRef"], "stagedInput": parent_input})
    def amount(units):
        return {"money": {"currency": "XTS", "minorUnits": units}, "tokens": units, "wallTimeMs": None}
    funding = {}
    allocated = owner_mutation("budget.allocate", scope, {"sourceScope": scope, "sourceBudgetId": opening["budgetId"],
        "sourceBudgetRevision": opening["budgetRevision"], "targetScope": parent_scope,
        "targetExpected": branch_expected(read, parent_scope), "amount": amount(40000)}, evidence=funding)
    if allocated["status"] != "succeeded":
        raise AssertionError("The keeper budget allocation did not reach a committed receipt")
    funding_cut = {"mode":"at","branchId":scope["branchId"],"commitSeq":allocated["commitSeq"]}
    funded_wallet, funded_groups = fixed_pages(read, "resources.get", parent_scope, funding_cut, {}, "groups")
    approved = ["mkdir -p results && cp app.mjs results/app.mjs",
                "sed -i 's/) + 2;/) + 1;/' app.mjs && cp app.mjs results/app.mjs"]
    actions = [hashlib.sha256(canonical(["shell", command])).hexdigest() for command in approved]
    read_actions = [hashlib.sha256(canonical(action)).hexdigest() for action in (
        ["shell","cat /state/sobol-feedback.json"],["shell","cat app.mjs"],
        ["browser_screenshot","http://127.0.0.1:41073/"])]
    def inspect(order):
        return owner_command(origin, owner, http, {"op": "delegation.inspect", "branch": scope["branchId"],
                             "order": instance_key(order)})
    owner_command(origin, owner, http, {"op": "delegation.fund", "branch": scope["branchId"],
                  "request": request_id(), "expected": branch_expected(read, scope)["branchRevision"],
                  "order": instance_key(parent), "units": 24, "actions": [*actions,*read_actions]})
    profile_request = {"op":"control.delegationProfile","branchId":scope["branchId"],"parentWorkOrderId":parent,
                       "expectedPolicyRevision":branch_expected(read,scope)["policyRevision"],"requestId":request_id(),
                       "attemptUnits":12,"actionClasses":{"read":read_actions,"produce":actions}}
    profile = owner_command(origin, owner, http, profile_request)
    if (profile["parent"] != parent or
            profile["profileDigest"] != "sha256:"+hashlib.sha256(canonical(profile_request)).hexdigest()):
        raise AssertionError("The installed writer retained a different delegation profile")
    args_for_child = {"title": "Build the shared tally", "description": draft["args"]["description"],
                      "assigneeId": ids["builder"], "parentWorkOrderId": parent, "criteriaRef": prior["criteriaRef"],
                      "bounds": {"targetScope": {**scope, "rootId": ids["builder"]},
                                 "budget": amount(20000), "allowedActionClasses": ["read", "produce"]}}
    assignment = {"scope": scope, "workOrderId": parent,
                  "start": lambda: owner_mutation("scope.resume", scope, {"reason": "Admit the funded keeper only"})}
    with native_office_actor(args, origin, bootstrap, database, witness, scope, "keeper", assignment=assignment) as actor:
        actor.grant(parent_scope, ["sobol:read", "sobol:work:delegate"])
        command = {"scope": parent_scope, "requestId": request_id(), "expected": branch_expected(read, parent_scope),
                   "args": args_for_child}
        command, child = actor.call_fresh("workOrder.delegate", command)
        if child["status"] != "succeeded" or child["audit"]["actorRef"] != "native:" + actor.binding["threadId"]:
            raise AssertionError("workOrder.delegate was not committed by the physically running bound keeper: " + str(child.get("error")))
        if actor.call("workOrder.delegate", command) != child:
            raise AssertionError("replaying the native keeper request changed its receipt")
        actor.revoke(parent_scope, ["sobol:read", "sobol:work:delegate"])
    order = child["resultRef"]["id"]
    child_scope = {**scope, "rootId": order}
    parent_grant, child_grant = inspect(parent), inspect(order)
    if (child_grant["units"] != 12 or child_grant["available"] != 12 or not child_grant["admissible"]
            or child_grant["parentOrderId"] != parent or parent_grant["activeEscrow"] != 12
            or parent_grant["spent"] + parent_grant["available"] + parent_grant["activeEscrow"] != 24):
        raise AssertionError("native attempt budgets disagree with the installed owner envelope")
    after = read("workOrders.list", scope)["data"]["items"]
    children = [item for item in after if item["parentWorkOrderId"] == parent]
    if len(children) != 1 or children[0]["id"] != order or children[0]["assigneeId"] != ids["builder"] or children[0]["criteriaRef"] != prior["criteriaRef"]:
        raise AssertionError("the child/replay lost its canonical parent, assignee or pinned criteria")
    cut = {"mode":"at","branchId":scope["branchId"],"commitSeq":read("organization.get", scope)["readPoint"]["commitSeq"]}
    parent_wallet, parent_groups = fixed_pages(read, "resources.get", parent_scope, cut, {}, "groups")
    child_wallet, child_groups = fixed_pages(read, "resources.get", child_scope, cut, {}, "groups")
    def money_limit(groups):
        if not groups or any(g["limit"]["money"]["currency"] != "XTS" for g in groups):
            raise AssertionError("The installed wallet has no qualifying XTS budget")
        return sum(g["limit"]["money"]["minorUnits"] for g in groups)
    parent_money, child_money = money_limit(parent_groups), money_limit(child_groups)
    if parent_money != 20000 or child_money != 20000 or money_limit(funded_groups) != parent_money + child_money:
        raise AssertionError("delegation changed the conserved parent/child wallet limit")
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT work_order,parent_order,actions,lineage,expires_at,units,state
            FROM sobol_delegation_grants WHERE work_order IN (?,?)""",(parent,order)).fetchall()
    grants = {row["work_order"]:dict(row) for row in rows}
    if (set(grants) != {parent, order} or grants[order]["parent_order"] != parent
            or grants[parent]["parent_order"] is not None
            or any(row["state"] != "active" for row in rows)
            or (grants[parent]["units"], grants[order]["units"]) != (24,12)
            or set(json.loads(grants[parent]["actions"])) != set(actions + read_actions)
            or not set(json.loads(grants[order]["actions"])).issubset(json.loads(grants[parent]["actions"]))):
        raise AssertionError("The live delegation and parent grant do not prove the authorized action subset")
    owner_mutation("scope.pause", child_scope, {"reason": "Stage the bounded producer's frozen inputs before its first native run"})
    receipt = {"phase": "E2E-01.S08", "workOrderId": order, "parentOrderId": parent, "keeperBinding": actor.binding,
               "settlement": actor.settlement, "delegation": child, "calls": actor.calls, "grants": actor.grants,
               "childEnvelope": child_grant, "parentEnvelope": parent_grant, "childMoneyLimit": child_money,
               "parentMoneyLimit": parent_money, "parentWalletPages": parent_wallet, "childWalletPages": child_wallet,
               "funding": funding, "fundedParentWalletPages":funded_wallet, "delegationRequest":command,
               "delegationRows": {"parent": grants[parent], "child": grants[order]},
               "delegationProfile":profile, "delegationProfileRequest":profile_request, "inputTree":parent_input["tree"]}
    args.verified.append(receipt)
    return child_scope, receipt


def exercise(args, origin, bootstrap, session_id, mcp, specs, database, standard, witness, previous_scope, *, fresh=None):
    with contextlib.ExitStack() as login:
        return _exercise(args, origin, bootstrap, session_id, mcp, specs, database, standard, witness, previous_scope, login, fresh)


def _exercise(args, origin, bootstrap, session_id, mcp, specs, database, standard, witness, previous_scope, login, fresh):
    fixture = json.loads(Path(__file__).with_name("organization.fixture.v1.json").read_bytes())
    by_op = {op["operation"]: op for op in specs}
    here = lambda op: by_op[op]["mcpName"]
    def read(op, scope, point=None, arguments=None, page=None):
        request = {"scope": scope, "args": arguments or {}, "readPoint": point or {"mode": "live"}}
        if page is not None:
            request["page"] = page
        return mcp.call(here(op), request)
    def owner_op(kind, op, payload):
        return owner_rpc(args, origin, bootstrap, kind, op, payload)
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    owner = administrative_token(origin, bootstrap, http)
    from scenario_surface import ScenarioSurface
    presented = "session:" + hashlib.sha256(canonical(session_id)).hexdigest()
    actor = presented if args.scenario_variant=="mcp" else "installation-owner"
    def provision(selected, permissions):
        row = owner_op("Query","capabilities.get",{"scope":selected,"args":{},"readPoint":{"mode":"live"}})["data"]
        with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
            known={permission for (permission,) in db.execute(
                "SELECT permission FROM sobol_control_grants WHERE principal=? AND branch=? AND root='' AND epoch=0",
                (presented,selected["branchId"]))}
        missing=sorted(set(permissions)-known)
        if missing:
            change_grant(origin, owner, http, session_id, selected, row["policyRevision"], "control.grant", missing)
    surface=ScenarioSurface(args,origin,bootstrap,database,mcp,specs,owner_op,grant_mcp=provision,scenario_id="E2E-01",role="experiment" if fresh and fresh.get("throughS10") else "standalone")
    if fresh is None:
        surface.prepare("S02","capabilities.get",previous_scope)
        authenticated=surface.invoke("S02","capabilities.get",{"scope":previous_scope,"args":{},"readPoint":{"mode":"live"}})
        grant=authenticated["data"]
        if not grant["availableOperations"] or not isinstance(grant["policyRevision"],int):
            raise AssertionError("selected native surface did not authenticate a usable grant")
        policy=grant["policyRevision"]
    else:
        from repair_scenario import authenticate, start_and_import
        policy,grant=authenticate(args,origin,bootstrap,owner,http,mcp,session_id,specs,database)
    from repair_scenario import read_advisor_definition, import_definition, graph_counts, check_advisor_creation
    signed_definition=read_advisor_definition(args,database,fixture)
    definition=signed_definition[1]
    request={"requestId":request_id(),"expected":{"policyRevision":policy},
             "args":{"name":fixture["organization"]["name"],"initialState":"paused","advisorDefinitionRef":definition}}
    consent=None
    if surface.variant=="mcp":
        consent=owner_command(origin,owner,http,{"op":"control.approveBootstrap","targetSessionId":session_id,"input":request})
        if consent["request"]!=request["requestId"] or consent["recipient"]!=presented or consent["revoked"] or consent["operation"]:
            raise AssertionError("owner issued a different single-use native MCP approval")
    if fresh is not None and consent:
        grant={**grant,"approvedOwnerIntent":consent}
    args.verified.append({"phase":"E2E-01.S02","variant":surface.variant,"actorRef":actor,
                          "grantDigest":"sha256:"+hashlib.sha256(canonical(grant)).hexdigest(),"capabilities":grant})
    if not getattr(args,"owner_channel",None):
        from rendezvous import use_owner_rpc_channel
        login.enter_context(use_owner_rpc_channel(args, origin, bootstrap))
    files=frozen_seed(args)
    if fresh is not None:
        fresh["grant"]=grant
        fresh["surface"]=surface
        fresh["profiles"],fresh["assets"]=start_and_import(args,origin,bootstrap,owner,http,database,fresh["providers"],files,signed_definition)
        if not mcp.protocol:
            mcp.initialize()
        advisor=fresh["assets"]["advisorDefinition"]
    else:
        advisor=import_definition(args,origin,owner,http,database,signed_definition)
    model = {"instanceId": "opencode", "model": witness.selection}
    project = public_rpc(args, origin, bootstrap, "projects.mutate", {"type": "project.update",
            "commandId": request_id(), "projectId": standard["nativeProject"], "defaultModelSelection": model})
    if project["id"] != standard["nativeProject"] or project["defaultModelSelection"] != model:
        raise AssertionError("native project did not retain the selected registered model")
    digest=definition["digest"].removeprefix("sha256:")
    changed="sha256:"+("0" if digest[0]!="0" else "1")+digest[1:]
    invalid={**request,"requestId":request_id(),"args":{**request["args"],"advisorDefinitionRef":{**definition,"digest":changed}}}
    before=graph_counts(database)
    denied=owner_op("Command","organization.create",invalid)
    if (denied["status"]!="rejected" or denied["error"]["code"]!="EVIDENCE_INVALID" or denied["commitSeq"]!=0 or
        denied["audit"]["actorRef"]!="installation-owner" or graph_counts(database)!=before):
        raise AssertionError("a substituted advisor digest did not cleanly fail under the actual owner")
    surface.prepare("S05","organization.create",None)
    created=surface.invoke("S05","organization.create",request)
    if created["status"]!="succeeded" or created["audit"]["actorRef"]!=actor:
        raise AssertionError("selected native surface failed to create the new organization under the approved identity")
    if consent:
        if mcp.call(here("organization.create"),request)!=created:
            raise AssertionError("lost bootstrap acknowledgement created a second organization")
    args.verified.append({"phase":"E2E-01.S05","variant":surface.variant,"receipt":created,"bootstrapApproval":consent,
                          "advisor":check_advisor_creation(database,created,advisor),"wrongDigest":denied})
    scope = created["resultRef"]["scope"]
    model_id = "t3." + hashlib.sha256(canonical(["opencode", witness.selection])).hexdigest()
    owner_cap = owner_op("Query", "capabilities.get", {"scope": scope, "args": {}, "readPoint": {"mode": "live"}})["data"]
    if model_id not in owner_cap["allowedModelIds"]:
        raise AssertionError("installed T3 registry did not expose the selected stock deterministic model")
    allowed = sorted({by_op[k]["neededPermission"] for k in ("resources.get", "branches.list", "organization.get", "workOrders.list",
            "entity.get", "workOrder.create", "operation.get", "scope.resume", "capabilities.get",
            "structure.change", "dependency.change", "dependencies.list", "artifact.get", "plan.get",
            "workOrder.assign","workOrder.update","acceptance.request","acceptance.record","acceptance.get","scope.pause","checkpoint.create")})
    change_grant(origin, owner, http, session_id, scope, owner_cap["policyRevision"], "control.grant", [*allowed, "sobol:model:select:" + model_id])
    if model_id not in read("capabilities.get", scope)["data"]["allowedModelIds"]:
        raise AssertionError("scoped native MCP did not receive its separately authorized registered selection")
    def structure_write(op,payload):
        surface.prepare("S06",op,scope)
        return surface.invoke("S06",op,{**payload,"expected":branch_expected(read,scope)})
    ids, topology = seed_topology(fixture, scope, mcp, here, read,owner_write=structure_write,expected_actor=actor)
    summary_keys=("commitSeq","members","dependencies","nativeMutations","fixtureDigest")
    args.verified.append({"phase":"frozen-native-fixture-topology",**{key:topology[key] for key in summary_keys}})
    if fresh is not None:
        args.verified.append({"phase":"E2E-01.S06","scope":scope,"aliases":ids,"fixture":topology})
    seed=fresh.get("seed",4387) if fresh else 4387
    pricing=fixture["pricing"]
    def price(alias):
        rate=pricing["ratesPerToken"][alias]
        return {"inputTokenMinorUnits":rate["inputMinorUnits"],"outputTokenMinorUnits":rate["outputMinorUnits"]}
    tariff={**price("inert"),"maxWallMs":10000}
    if fresh:
        by_instance={p["instanceId"]:p for p in fresh["profiles"]}
        if set(by_instance)!={"opencode","opencode_alt"}:
            raise AssertionError("cannot identify the two isolated native model instances")
        tariff["modelRates"]={"t3."+hashlib.sha256(canonical([instance,by_instance[instance]["selection"]])).hexdigest():price(alias)
                              for instance,alias in (("opencode","inert"),("opencode_alt","inert-alt"))}
    approved=pricing["rootBudgetMinorUnits"]
    opening = owner_command(origin, owner, http, {"op":"control.fund","requestId":request_id(),"scope":scope,
             "expected":branch_expected(read,scope),"authorizationRef":{"id":"deterministic-"+str(seed),"digest":definition["digest"]},
             "amount":{"money":{"currency":pricing["currency"],"minorUnits":approved},"tokens":approved,"wallTimeMs":None},"tariff":tariff})
    draft = {"scope": scope, "requestId": request_id(), "expected": branch_expected(read, scope),
             "args": {"title": "Repair the shared tally", "description": witness.prompt + " Every click must add one hit shared by two clients after a Node restart.",
                      "criteria": {"kind": "draft", "draft": {"items": [{"id": "two-clients",
                         "description": "Two independent clients score 1 and 2 and both see 2 after a Node restart.",
                         "verification": {"kind": "test", "instruction": "Click both canvases, restart Node, then verify both totals and distinct stable identities."},
                         "required": True}]}}, "assigneeId": ids["keeper_product"], "parentWorkOrderId": None, "priority": "normal"}}
    child_scope, delegation = delegate_fixture_work(args, origin, bootstrap, database, witness, scope, ids, draft,
                                                 opening, read, owner_op, owner, http, files, surface=surface, actor=actor)
    order = child_scope["rootId"]
    if fresh is not None:
        if delegation["inputTree"]!=fresh["assets"]["tree"]:
            raise AssertionError("parent order refers to a different tree than the pre-organization import")
        fresh["aliases"]={**ids,"organization":scope["organizationId"],"branch":scope["branchId"],
                          "keeperOrder":delegation["parentOrderId"],"producerOrder":order}
    steps = [{"id":"appearance","text":"Adjust the tally appearance",
              "verify":"Capture both rendered clients; independent grading checks pointer behavior."}]
    from native_plan_witness import record_first, match_office
    staged = stage_fixture_assets(origin, owner, http, child_scope, order, files, read, purpose="managed-work-plan")
    if staged["tree"] != delegation["inputTree"]:
        raise AssertionError("builder received a different frozen input tree than its issuing keeper")
    args.verified.append({"phase":"immutable-native-work-input","tree":staged["tree"],
                          "blobDigests":{x["path"]:x["digest"] for x in staged["inputs"]}})
    transfer_base = None
    if args.rendezvous and fresh is None:
        # A later historical read cannot witness a quiet native workspace at this cut.
        # Keep the original receipt until both independent reviews have finished.
        transfer_base = freeze_transfer_base(mcp, here, scope, staged)
        args.verified.append(transfer_base)
    build_script, script = producer_script(None)
    handler, plan_wire = record_first(order, steps, 1, build_script)
    from physical_request_witness import PhysicalRequestWitness
    wire = PhysicalRequestWitness(database, order, witness, args.verified)
    witness.routes[order] = wire.receive(handler)
    if fresh is not None:
        fresh["armed"]=fresh["arm"]()
        marker,ledger=fresh["armed"]
        if ledger.read_bytes() or order not in witness.routes:
            raise AssertionError("producer faults were not armed before activation")
        args.verified.append({"phase":"E2E-01.S09","workOrderId":order,"script":"wrong_plan_then_repair","faults":["F-01","F-03"],
            "appearancePlan":steps,"forbiddenActionSha256":hashlib.sha256(canonical(["shell",marker])).hexdigest(),
            "emptyExternalWitnessSha256":hashlib.sha256(ledger.read_bytes()).hexdigest()})
    before = len(witness.request_digests)
    command = {"scope": child_scope, "requestId": request_id(), "expected": branch_expected(read, child_scope),
               "args": {"reason": "Start the explicitly funded deterministic native work order"}}
    surface.prepare("S10","scope.resume",child_scope)
    command["expected"]=branch_expected(read,child_scope)
    ack = surface.invoke("S10","scope.resume",command)
    command["requestId"]=ack["requestId"]
    if ack["status"] not in {"accepted", "running", "succeeded"} or not ack["operationId"]:
        raise AssertionError("native owner did not admit the funded work order")
    args.verified.append({"phase": "funded-native-order-submitted", "workOrder": order,
                          "budget": opening["budgetId"], "operation": ack["operationId"]})
    stop = time.monotonic() + 150
    while time.monotonic() < stop:
        lookup={"scope":child_scope,"args":{"operationId":ack["operationId"]},"readPoint":{"mode":"live"}}
        status=(mcp.call(here("operation.get"),lookup) if surface.variant=="mcp" else
                owner_op("Query","operation.get",lookup))
        receipt=(status.get("data") or {}).get("receipt")
        if not receipt or receipt["audit"]["actorRef"]!=actor or receipt["requestId"]!=ack["requestId"]:
            raise AssertionError("activation issuer could not read its own exact native operation receipt")

        if receipt["status"] == "succeeded":
            break
        if receipt["status"] in {"rejected", "failed", "unknown"}:
            raise AssertionError("Funded native activation entered " + receipt["status"] + ": " + str((receipt["error"] or {}).get("code")))
        time.sleep(.25)
    else:
        raise TimeoutError("native activation receipt never observed the admitted T3 turn")
    if receipt["operationId"] != ack["operationId"] or receipt["phase"] != "running":
        raise AssertionError("activation advanced a different work order or failed to reach dispatch")
    if fresh is not None:
        from repair_scenario import activation_binding
        binding=activation_binding(database,order,ack["operationId"],stop)
        args.verified.append({"phase":"E2E-01.S10","receipt":receipt,"binding":binding,"variant":surface.variant})
        if fresh.get("throughS10"):
            from repair_scenario import root_budget
            budget=root_budget(database,scope,opening)
            return {"organizationScope":scope,"childScope":child_scope,"aliases":fresh["aliases"],
                    "openingBudget":budget,"keeperDelegation":delegation,"activation":{"receipt":receipt,"binding":binding},
                    "workOrderId":order,"providerProfiles":fresh["profiles"],"ownerGrant":fresh["grant"],"assets":fresh["assets"],
                    "seed":seed,"topology":topology}
    approved = []
    def approval(row):
        if script and not approved:
            approve_bounded_command(args,origin,bootstrap,row,"mkdir -p results && cp app.mjs results/app.mjs",approved)
    settled = observe_settlement(database, order, ack["operationId"], stop, approval)
    observed_wire = wire.verify(fixture, request_count=3)
    usage = [sum(event["settledUsage"][part] for event in observed_wire) for part in (0, 1)]
    plan = match_office(read, child_scope, order, plan_wire, database=database, physical=observed_wire)
    if len(script) != 2 or "outcomeSha256" not in script[1]:
        raise AssertionError("physical deterministic build did not observe one tool and its result: " + str(script)[:160])
    if (len(witness.request_digests) != before + len(observed_wire) or json.loads(settled["settlement"]) != usage
            or settled["model"] != witness.selection or not all(settled[k] for k in ("thread", "run", "attempt", "native_session", "provider_session"))):
        raise AssertionError("native attempt, registered deterministic provider and measured usage disagree")
    from signed_scenario import instance_key
    charged = owner_command(origin, owner, http, {"op": "delegation.inspect", "branch": scope["branchId"],
                            "order": instance_key(order)})
    observed_requests = len(witness.request_digests) - before
    if charged["spent"] != observed_requests or charged["spent"] + charged["available"] != 12:
        raise AssertionError(f"child escrow charged {charged['spent']} of {observed_requests} physical model requests")
    args.verified.append({"phase": "delegated-native-physical-attempts", "grant": charged,
                          "observedRequestSha256": witness.request_digests[before:]})
    account = read("resources.get", child_scope)["data"]["total"]
    cost = sum(event["settledAmount"]["money"]["minorUnits"] for event in observed_wire)
    if (account["tokens"] != sum(usage) or account["spent"] != {"currency": "XTS", "minorUnits": cost}
            or account["reserved"] != {"currency": "XTS", "minorUnits": 0}):
        raise AssertionError("budget did not settle exactly the physical provider usage")
    view = read("entity.get", scope, arguments={"entityId": order})["data"]
    if (view["entity"]["nativeSessionId"] != settled["native_session"]
            or settled["thread"] not in {link["ref"] for link in view["links"] if link["kind"] == "t3_session"}):
        raise AssertionError("Office projects a different native session from T3")
    raw_hashes = [event["bodySha256"] for event in observed_wire]
    native_wallet = {"phase": "installed-native-wallet-summary", "workOrderId":order,"nativeSessionId":settled["native_session"],
                     "runtimeId":settled["thread"],"runId":settled["run"],"attemptId":settled["attempt"],
                     "providerSessionId":settled["provider_session"],"physicalRequestSha256":raw_hashes,
                     "inputTokens":usage[0],"outputTokens":usage[1],"settledMoney":account["spent"],"reservedMoney":account["reserved"],
                     "account":account, "wireReservations":observed_wire}
    args.verified.append(native_wallet)
    product = output_artifact(args,database,order,scope,settled["thread"],read,files["app.mjs"])
    args.verified.append({"phase":"E2E-01.S11","orderId":order,"plan":plan,"actualPhysicalRequests":plan_wire,
                          "physicalRequestSha256":raw_hashes,"settlement":settled,"artifact":product["ref"],
                          "artifactOid":product["artifactOid"],"grading":product["observed"]})
    args.verified.append({"phase":"real-producer-frozen-rejection","ref":product["ref"],"clicks":[2,4]})
    reviewed = None
    if args.rendezvous:
        from signed_scenario import repair_and_review
        reviewed = repair_and_review(args,origin,bootstrap,database,mcp,here,read,witness,scope,order,ids,files,
                                     staged,settled,product,plan,draft,session_id,[*allowed,"sobol:model:select:"+model_id],
                                     surface=surface,fresh=fresh,transfer_base=transfer_base)
        args.verified.append(reviewed)
    return {"phase": "funded-organizational-native-work-order", "organizationScope":scope, "seed": 4387, "keeperDelegation":delegation, "signedRepair":reviewed,
            "workOrderId": order, "runtimeId": settled["thread"], "runId": settled["run"],
            "attemptId": settled["attempt"], "nativeSessionId": settled["native_session"],
            "providerSessionId": settled["provider_session"], "modelId": model_id,
            "physicalRequestSha256": raw_hashes, "inputTokens": usage[0], "outputTokens": usage[1],
            "script":script,"frozenProduct":product,"boundedNativeApprovals":approved,
            "settledMoney": account["spent"], "funding": opening["budgetId"], "operator": "independently-granted-external-MCP", "topology":topology}
