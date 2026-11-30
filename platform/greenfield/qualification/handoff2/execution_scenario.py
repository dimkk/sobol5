"""Qualify one authorized native Sobol order against a real stock OpenCode instance."""
import contextlib
import hashlib
import json
import sqlite3
import time
import urllib.request

from handoff_host import branch_expected, canonical
from native_mcp import NoRedirect
from office_mcp_scenario import administrative_token, change_grant, owner_command, request_id
from rendezvous import owner_rpc, public_rpc


def observe_settlement(database, order, activation, until):
    query = """
      SELECT j.thread,j.run,j.attempt,j.native_session,j.provider_session,j.model,j.settled,
             c.settlement,r.status AS run_status,t.status AS attempt_status
      FROM sobol_control_native_orders j
      LEFT JOIN sobol_control_charges c ON c.attempt=j.attempt
      LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
      LEFT JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run
      WHERE j.order_id=? AND j.activation=?"""
    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        while time.monotonic() < until:
            rows = db.execute(query, (order, activation)).fetchall()
            if len(rows) > 1:
                raise AssertionError("one admitted work order spawned multiple native submissions")
            if rows:
                row = dict(rows[0])
                if row["run_status"] in {"cancelled", "failed"} or row["attempt_status"] in {"cancelled", "failed"}:
                    raise AssertionError("the canonical T3 work order failed following admission")
                if row["settled"] and row["settlement"] is not None and row["run_status"] == row["attempt_status"] == "completed":
                    return row
            time.sleep(.2)
    raise TimeoutError("native attempt did not reach matching terminal run, attempt and Sobol budget settlement")


def exercise(args, origin, bootstrap, session_id, mcp, specs, database, standard, witness, previous_scope):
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
                      "args": {"name": "Funded native worker 4387", "initialState": "paused", "advisorDefinitionRef": definition}})
    scope = created["resultRef"]["scope"]
    model_id = "t3." + hashlib.sha256(canonical(["opencode", witness.selection])).hexdigest()
    owner_cap = owner_op("Query", "capabilities.get", {"scope": scope, "args": {}, "readPoint": {"mode": "live"}})["data"]
    if model_id not in owner_cap["allowedModelIds"]:
        raise AssertionError("installed T3 registry did not expose the selected stock deterministic model")
    allowed = sorted({by_op[k]["neededPermission"] for k in ("resources.get", "branches.list", "organization.get",
            "entity.get", "workOrder.create", "operation.get", "scope.resume", "capabilities.get")})
    change_grant(origin, owner, http, session_id, scope, owner_cap["policyRevision"], "control.grant", [*allowed, "sobol:model:select:" + model_id])
    if model_id not in read("capabilities.get", scope)["data"]["allowedModelIds"]:
        raise AssertionError("scoped native MCP did not receive its separately authorized registered selection")
    draft = {"scope": scope, "requestId": request_id(), "expected": branch_expected(read, scope),
             "args": {"title": "Physically witness authorized model invocation", "description": witness.prompt,
                      "criteria": {"kind": "draft", "draft": {"items": [{"id": "native-trace",
                         "description": "Retain the thread, run, attempt and accurate settlement.",
                         "verification": {"kind": "test", "instruction": "Cross-check native receipts and real HTTP request."},
                         "required": True}]}}, "assigneeId": None, "parentWorkOrderId": None, "priority": "normal"}}
    work = mcp.call(here("workOrder.create"), draft)
    if work["status"] != "succeeded":
        raise AssertionError("external scoped draft was not committed")
    order = work["resultRef"]["id"]
    opening = owner_command(origin, owner, http, {"op": "control.fund", "requestId": request_id(), "scope": scope,
             "expected": branch_expected(read, scope), "authorizationRef": {"id": "deterministic-4387", "digest": definition["digest"]},
             "amount": {"money": {"currency": "XTS", "minorUnits": 100000}, "tokens": 100000, "wallTimeMs": None},
             "tariff": {"inputTokenMinorUnits": 1, "outputTokenMinorUnits": 4}})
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
    settled = observe_settlement(database, order, ack["operationId"], stop)
    if (len(witness.request_digests) != before + 1 or json.loads(settled["settlement"]) != [17, 5]
            or settled["model"] != witness.selection or not all(settled[k] for k in ("thread", "run", "attempt", "native_session", "provider_session"))):
        raise AssertionError("native attempt, registered deterministic provider and measured usage disagree")
    account = read("resources.get", scope)["data"]["total"]
    if (account["tokens"] != 22 or account["spent"] != {"currency": "XTS", "minorUnits": 37}
            or account["reserved"] != {"currency": "XTS", "minorUnits": 0}):
        raise AssertionError("budget did not settle exactly the physical provider usage")
    view = read("entity.get", scope, arguments={"entityId": order})["data"]
    if (view["entity"]["nativeSessionId"] != settled["native_session"]
            or settled["thread"] not in {link["ref"] for link in view["links"] if link["kind"] == "t3_session"}):
        raise AssertionError("Office projects a different native session from T3")
    return {"phase": "funded-organizational-native-work-order", "seed": 4387,
            "workOrderId": order, "runtimeId": settled["thread"], "runId": settled["run"],
            "attemptId": settled["attempt"], "nativeSessionId": settled["native_session"],
            "providerSessionId": settled["provider_session"], "modelId": model_id,
            "physicalRequestSha256": witness.request_digests[-1], "inputTokens": 17, "outputTokens": 5,
            "settledMoney": account["spent"], "funding": opening["budgetId"], "operator": "independently-granted-external-MCP"}
