"""Native MCP branch isolation, model authorization and conserved funding on an installed receiver."""
import hashlib
import json
import threading
from urllib.error import HTTPError
from uuid import uuid4

from native_mcp import Mcp
from mcp_receiver_evidence import canonical, captured, db_rows, denied, native_call, require, snapshot
from office_mcp_scenario import change_grant, owner_command


def refresh_witness_model(record, owner_rpc, owner, source, selection):
    instance = "opencode"
    model = "t3." + hashlib.sha256(canonical([instance, selection])).hexdigest()
    request = {"tag": "server.refreshProviders", "payload": {"instanceId": instance, "refreshModels": True}}

    def refresh():
        reply = owner_rpc(request)
        require(reply["_tag"] == "Success", "stock provider refresh failed")
        providers = [p for p in reply["value"]["providers"] if p["instanceId"] == instance]
        matches = sum(m["slug"] == selection for p in providers for m in p["models"])
        return {"instances": len(providers), "matchingModels": matches, "expectedModelId": model}

    observed = captured(record, "native.owner-refresh-provider", request, refresh)
    require(observed["instances"] == observed["matchingModels"] == 1,
            "stock provider refresh did not return the exact witness selection")
    capabilities = owner(record, "capabilities.get", snapshot(source))["data"]
    require(model in capabilities["allowedModelIds"],
            "installation owner cannot select the refreshed witness model")
    return model


def grant_failure_code(exc):
    # The org HTTP route returns a fixed error identifier. Its body can also be HTML or arbitrary text.
    known = {"MODEL_NOT_ALLOWED", "POLICY_CHANGED", "INVALID_ARGUMENT", "IDEMPOTENCY_CONFLICT",
             "BINDING_STALE", "UNAUTHENTICATED", "FORBIDDEN", "NOT_FOUND", "organization_command_rejected",
             "owner_authorization_required"}
    try:
        body = exc.read(1025)
        value = json.loads(body) if len(body) <= 1024 else None
    except (OSError, ValueError):
        return "unrecognized"
    code = value.get("error") if isinstance(value, dict) else None
    return code if isinstance(code, str) and code in known else "unrecognized"


def qualify(evidence, owner, client, session_id, origin, token, source, book, db, witness, restart,
            fixtures, standard_turn, *, owner_rpc):
    def name(op):
        return book[op]["mcpName"]

    def call(record, op, payload):
        return native_call(record, client, name(op), payload)

    def chart(record, target):
        head = owner(record, "organization.get", snapshot(target))["readPoint"]
        branch = next(r for r in owner(record, "branches.list", snapshot(target))["data"]["items"] if r["id"] == target["branchId"])
        return {"branchRevision": head["branchRevision"], "policyRevision": branch["policyRevision"],
                "activationGeneration": branch["activationGeneration"]}

    def command(record, target, args):
        return {"scope": target, "args": args, "requestId": str(uuid4()), "expected": chart(record, target)}

    def grant(record, target, ops, extra=()):
        perms = sorted(set(extra) | {book[op]["neededPermission"] for op in ops})
        policy = chart(record, target)["policyRevision"]
        def send():
            try:
                return change_grant(origin, token, client.http, session_id, target, policy, "control.grant", perms)
            except HTTPError as exc:
                with exc:
                    code = grant_failure_code(exc)
                record("native.owner-http.grant-rejected", httpStatus=exc.code, code=code)
                raise AssertionError(f"control.grant returned HTTP {exc.code} ({code})") from exc

        return captured(record, "native.owner-http.grant", {"scope": target, "permissions": perms}, send)

    def amount(units):
        return {"money": {"currency": "XTS", "minorUnits": units}, "tokens": units, "wallTimeMs": None}

    child = None
    with evidence.attempt("MC-10") as record:
        model = refresh_witness_model(record, owner_rpc, owner, source, witness.selection)
        grant(record, source, ["organization.get", "branches.list", "checkpoint.create", "branch.fork", "branch.configure",
                              "scope.resume", "resources.get", "budget.allocate"], ["sobol:model:select:" + model])
        available = call(record, "capabilities.get", snapshot(source))["data"]
        require(model in available["allowedModelIds"] and "scope.resume" in available["availableOperations"],
                "source did not have positive control and model rights")
        source_cut = call(record, "organization.get", snapshot(source))["readPoint"]
        at = {"mode": "at", "branchId": source["branchId"], "commitSeq": source_cut["commitSeq"]}
        cp = call(record, "checkpoint.create", command(record, source, {
            "fromReadPoint": at, "continuation": "portable", "closureRequired": True, "label": "Receiver fixed branch"}))
        require(cp["status"] == "succeeded" and cp["resultRef"]["kind"] == "checkpoint", "native checkpoint did not commit")
        ref = {k: cp["resultRef"][k] for k in ("id", "digest")}
        fork = call(record, "branch.fork", command(record, source, {
            "checkpointRef": ref, "name": "Independent receiver branch", "continuation": "portable", "initialState": "paused"}))
        require(fork["status"] == "succeeded", "fixed source fork did not commit")
        child = fork["resultRef"]["scope"]
        require(child["organizationId"] == source["organizationId"] and child["branchId"] != source["branchId"],
                "fork did not get a separate native branch")
        branch = next(r for r in owner(record, "branches.list", snapshot(child))["data"]["items"] if r["id"] == child["branchId"])
        require(branch["executionState"] == "paused" and branch["sourceCheckpoint"] == ref and
                branch["sourceReadPoint"]["commitSeq"] == at["commitSeq"], "fork does not retain its paused fixed source")
        require(owner(record, "resources.get", snapshot(child))["data"]["groups"] == [], "fork inherited spendable resources")
        require(not db_rows(record, db, "SELECT root,permission FROM sobol_control_grants WHERE branch=?", (child["branchId"],)),
                "fresh fork inherited an authority row")
        denied(record, client, name("organization.get"), snapshot(child), "FORBIDDEN")
        denied(record, client, name("scope.resume"), command(record, child, {"reason": "Check source-only control"}), "FORBIDDEN")
        config = {"targetBranchId": child["branchId"], "modelId": model}
        denied(record, client, name("branch.configure"), command(record, child, config), "FORBIDDEN")
        grant(record, child, ["capabilities.get", "branch.configure"])
        limited = call(record, "capabilities.get", snapshot(child))["data"]
        require(limited["allowedModelIds"] == [] and "branch.configure" in limited["availableOperations"] and
                "scope.resume" not in limited["availableOperations"], "child configuration grant inherited model or activation")
        denied(record, client, name("branch.configure"), command(record, child, config), "MODEL_NOT_ALLOWED")
        grant(record, child, ["branch.configure"], ["sobol:model:select:" + model])
        configured = call(record, "branch.configure", command(record, child, config))
        require(configured["status"] == "succeeded" and configured["resultRef"]["scope"] == child, "explicit child model grant did not work")
        rejected = command(record, source, {"targetBranchId": source["branchId"], "modelId": model})
        denied(record, client, name("branch.configure"), rejected, "BRANCH_ALREADY_ACTIVATED")
        require(owner(record, "resources.get", snapshot(child))["data"]["groups"] == [], "configuration minted funds")

    if child is None:
        return
    with evidence.attempt("MC-09") as record:
        grant(record, source, ["budget.adjust"])
        grant(record, child, ["resources.get", "budget.allocate", "budget.adjust", "scope.resume", "workOrder.create"])
        provider, slug = witness.selection.split("/", 1)
        limits = witness.config["providers"][provider]["models"][slug]["limit"]
        max_input, max_output = limits["input"], limits["output"]
        require(type(max_input) is int and max_input > 0 and type(max_output) is int and max_output > 0,
                "the registered model has no bounded physical dispatch ceiling")
        # This one-to-one tariff prices each reserved token at one XTS minor unit.
        child_units = max_input + max_output
        require(child_units < 1000, "the opening wallet cannot fund both sides of the transfer")
        opening = {"op": "control.fund", "requestId": str(uuid4()), "scope": source, "expected": chart(record, source),
                   "authorizationRef": {"id": "independent-mcp-" + str(uuid4()), "digest": "sha256:" + hashlib.sha256(b"MC-09").hexdigest()},
                   "amount": amount(1000), "tariff": {"inputTokenMinorUnits": 1, "outputTokenMinorUnits": 1}}
        fund = captured(record, "native.owner-http.fund", opening, lambda: owner_command(origin, token, client.http, opening))
        split = {"sourceScope": source, "targetScope": child, "sourceBudgetId": fund["budgetId"],
                 "sourceBudgetRevision": fund["budgetRevision"], "targetExpected": chart(record, child), "amount": amount(child_units)}
        first = command(record, source, split)
        moved = call(record, "budget.allocate", first)
        require(moved["status"] == "succeeded" and call(record, "budget.allocate", first) == moved,
                "allocation retry changed the committed transfer")
        denied(record, client, name("budget.allocate"), {**first, "requestId": str(uuid4())}, "STALE_REVISION")

        def balances():
            groups = [call(record, "resources.get", snapshot(s))["data"]["groups"] for s in (source, child)]
            require(all(len(x) == 1 for x in groups), "allocation created duplicate accounts")
            require([g[0]["limit"] for g in groups] == [amount(1000 - child_units), amount(child_units)], "source/target funds were not conserved")
            return [g[0] for g in groups]

        balances()
        target_stale = command(record, source, {**split, "sourceBudgetRevision": fund["budgetRevision"] + 1})
        denied(record, client, name("budget.allocate"), target_stale, "STALE_REVISION")
        funds_stale = command(record, source, {**split, "targetExpected": chart(record, child)})
        denied(record, client, name("budget.allocate"), funds_stale, "STALE_REVISION")
        balances()
        control = captured(record, "native.t3-registered-project-control", {"model": witness.selection}, standard_turn)
        require(control.get("nativeProject") and control.get("physicalRequests") == 1,
                "the installed workspace did not register its native project with a real ordinary turn")
        draft = command(record, child, {
            **fixtures["workOrder.create"]["args"], "title": "Observe reserved funds",
            "description": witness.prompt, "assigneeId": None, "parentWorkOrderId": None})
        created = call(record, "workOrder.create", draft)
        require(created["status"] == "succeeded", "real reservation lacks an admitted work order")
        order = created["resultRef"]["id"]
        arrived, release = threading.Event(), threading.Event()
        observed = []

        def hold(_request, ordinal):
            observed.append(ordinal)
            arrived.set()
            if not release.wait(90):
                raise TimeoutError("receiver did not close the outstanding local model exchange")
            return witness.response

        def assert_held():
            groups = balances()
            require(groups[0]["metrics"]["reserved"]["minorUnits"] == 0 and
                    groups[1]["metrics"]["reserved"]["minorUnits"] == child_units and
                    groups[1]["metrics"]["spent"]["minorUnits"] == 0,
                    "physical reservation was not held on its own account")
            charges = db_rows(record, db,
                    "SELECT c.attempt,c.hold,c.settlement,p.work_order_id,p.max_input,p.max_output,r.input_rate,r.output_rate "
                    "FROM sobol_control_charges c LEFT JOIN sobol_control_native_physical p ON p.attempt=c.attempt "
                    "LEFT JOIN sobol_control_native_prices r ON r.attempt=c.attempt "
                    "WHERE c.branch=? ORDER BY c.attempt",
                    (child["branchId"],))
            require(len(charges) == 1 and charges[0][2] is None
                    and tuple(charges[0][3:]) == (order, max_input, max_output, 1, 1)
                    and json.loads(charges[0][1]) == amount(child_units),
                    "expected exactly one unsettled, fully reserved native charge")
            adjust = command(record, source, {
                "sourceScope": source, "sourceBudgetId": fund["budgetId"], "sourceBudgetRevision": fund["budgetRevision"] + 1,
                "targetScope": child, "targetBudgetId": moved["resultRef"]["id"], "targetBudgetRevision": 2,
                "targetExpected": chart(record, child), "newLimit": amount(child_units - 1)})
            denied(record, client, name("budget.adjust"), adjust, "INSUFFICIENT_BUDGET")
            return charges

        witness.routes[order] = hold
        try:
            activated = call(record, "scope.resume", command(record, child, {
                "reason": "Measure a funded loopback model request while its response remains outstanding"}))
            require(activated["status"] in ("accepted", "running", "succeeded"),
                    "the funded child activation was rejected before physical dispatch")
            if not arrived.wait(60):
                db_rows(record, db,
                        "SELECT a.status,j.prepared,j.submitted,j.attempt IS NOT NULL,j.native_session IS NOT NULL,"
                        "(SELECT COUNT(*) FROM sobol_control_native_physical p WHERE p.work_order_id=j.order_id) "
                        "FROM sobol_control_activations a LEFT JOIN sobol_control_native_orders j "
                        "ON j.activation=a.id AND j.order_id=? WHERE a.id=?", (order, activated["operationId"]))
                raise AssertionError("funded child did not physically contact the loopback witness")
            require(len(observed) == 1, "unexpected model requests before the process cut")
            record("loopback.model-request-pending", physicalRequestOrdinal=observed[0], sha256=witness.request_digests[observed[0]-1])
            held = assert_held()
            restart()
            record("native.runtime-restarted-before-model-response", producerResponseReleased=release.is_set())
            client = Mcp(origin, client.token)
            captured(record, "mcp.reinitialize-after-restart", {"sameIssuedClient": True}, client.initialize)
            recovered = assert_held()
            record("loopback.model-requests-after-recovery", workOrderId=order, ordinals=list(observed),
                   requestSha256=[witness.request_digests[n - 1] for n in observed], producerResponseReleased=release.is_set())
            require(recovered == held and len(observed) == 1 and not release.is_set(),
                    "process recovery released or duplicated an unknown physical obligation")
        finally:
            release.set()
            witness.routes.pop(order, None)
