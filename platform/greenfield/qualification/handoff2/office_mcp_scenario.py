"""Independent two-client checks on an installed organization writer."""
import contextlib
import hashlib
import json
from pathlib import Path
import select
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4
from weakref import WeakValueDictionary

from native_mcp import Mcp, NoRedirect, ProtocolFailure


def request_id():
    return str(uuid4())


def send(browser, message):
    browser.stdin.write(json.dumps(message) + "\n")
    browser.stdin.flush()


def receive(browser):
    if not select.select([browser.stdout], [], [], 120)[0]:
        raise TimeoutError("Installed Office did not complete the browser step")
    line = browser.stdout.readline()
    if not line:
        raise RuntimeError(f"Installed Office browser exited early ({browser.poll()})")
    message = json.loads(line)
    if "fault" in message:
        raise AssertionError(f"Installed Office phase {message['fault']} failed ({message['errorType']})")
    return message


@contextlib.contextmanager
def owner_browser(args, origin, credential, *, bootstrap_only=False, restored=None, rpc_only=False, decision=None, historical=None):
    node = args.kit.resolve() / "generation/bin/node"
    script = Path(__file__).with_name("installed_office.mjs")
    child = subprocess.Popen([node, script, args.playwright_root, args.chromium,
                              args.output.with_suffix(".png")],
                             text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             start_new_session=True)
    try:
        send(child, {"origin": origin, "bootstrap": credential, "bootstrapOnly": bootstrap_only, "restored": restored, "rpcOnly": rpc_only, "visualDecision":decision,"historicalReplay":historical})
        yield child
    finally:
        import runtime_health
        if child.poll() is None:
            runtime_health.stop(child)
        child.stdin.close()
        child.stdout.close()


def assert_denied(mcp, name, arguments, expected):
    try:
        mcp.call(name, arguments)
    except ProtocolFailure as exc:
        if expected not in str(exc):
            raise AssertionError(f"{name} failed for the wrong reason, expected {expected}") from exc
    else:
        raise AssertionError(f"{name} succeeded when {expected} was required")


class OwnerBearer:
    def __init__(self, origin):
        self.origin = origin
        self.value = None


# A bootstrap exchange rotates the installation's previous administrative bearer.
# Nested verifier roles with the same bootstrap must observe its current value.
_owner_bearers = WeakValueDictionary()
_owner_exchange = threading.Lock()


def administrative_token(origin, bootstrap, http):
    identity = (origin, hashlib.sha256(bootstrap.encode()).digest())
    form = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token_type": "urn:t3:params:oauth:token-type:environment-bootstrap",
                "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
                "subject_token": bootstrap}).encode()
    with _owner_exchange:
        with http.open(urllib.request.Request(origin + "/oauth/token", data=form), timeout=20) as reply:
            token = json.load(reply)["access_token"]
        owner = _owner_bearers.get(identity)
        if owner is None:
            owner = OwnerBearer(origin)
            _owner_bearers[identity] = owner
        owner.value = token
        return owner


# Failure receipts contain only names from the public protocol, never arbitrary request values.
_PUBLIC_OPERATIONS = frozenset("""
    capabilities.get organization.get entity.get workOrders.list plan.get dependencies.list
    resources.get attention.list events.read checkpoints.list branches.list compare
    acceptance.get artifact.get operation.get workOrder.create workOrder.update workOrder.assign
    workOrder.delegate plan.set structure.change dependency.change scope.pause scope.resume
    checkpoint.create branch.fork branch.configure budget.allocate budget.adjust state.export
    state.restore result.transfer acceptance.request acceptance.record decision.record
    organization.create control.grant control.revoke control.fund control.stageInput
    control.importAssets control.effectEvidence control.delegationProfile control.approveBootstrap control.approveEffectDecision control.revokeEffectDecision
    cutover.status cutover.target cutover.activate cutover.retire delegation.fund delegation.inspect
    review.submit review.reattest
""".split())


def public_http_failure(exc):
    if not isinstance(exc, urllib.error.HTTPError):
        return {}
    fields = {"httpStatus": exc.code}
    operation = getattr(exc, "sobol_operation", None)
    if isinstance(operation, str) and operation in _PUBLIC_OPERATIONS:
        fields["operation"] = operation
    return fields


def owner_command(origin, owner, http, command):
    if owner.origin != origin:
        raise ValueError("owner token belongs to a different installation")
    with _owner_exchange:
        req = urllib.request.Request(origin + "/api/sobol/v1/organization", data=json.dumps(command).encode(),
              headers={"Authorization": "Bearer " + owner.value, "Content-Type": "application/json"})
        try:
            with http.open(req, timeout=30) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as exc:
            exc.sobol_operation = command.get("op")
            raise


def change_grant(origin, owner, http, session_id, scope, expected, op, permissions):
    command = {"op": op, "requestId": request_id(), "scope": scope,
               "expected": {"policyRevision": expected}, "target": {"sessionId": session_id},
               "permissions": permissions}
    result = owner_command(origin, owner, http, command)
    if result["requestId"] != command["requestId"] or result["policyRevision"] <= expected:
        raise AssertionError("native grant failed to advance the current policy")
    return result


def qualify_fork(args, origin, mcp, owner, http, session_id, scope, work, draft, specs, read):
    by_op = {row["operation"]: row for row in specs}
    name = lambda op: by_op[op]["mcpName"]
    source = read("organization.get", scope)
    branch = next(b for b in read("branches.list", scope)["data"]["items"] if b["id"] == scope["branchId"])
    expected = {"branchRevision": source["readPoint"]["branchRevision"],
                "activationGeneration": branch["activationGeneration"], "policyRevision": branch["policyRevision"]}
    subtree = {**scope, "rootId": draft["resultRef"]["id"]}
    at = {"mode": "at", "branchId": scope["branchId"], "commitSeq": draft["commitSeq"]}
    historical = read("organization.get", subtree, at)["data"]["entities"]
    assert len(historical) >= 2, "subtree requires an order and its criteria"
    checkpoint = mcp.call(name("checkpoint.create"), {"scope": subtree, "expected": expected,
              "requestId": request_id(), "args": {"fromReadPoint": at, "continuation": "portable",
              "closureRequired": True, "label": "Historical subtree 8017"}})
    ref = checkpoint["resultRef"]
    assert ref["kind"] == "checkpoint" and ref["digest"].startswith("sha256:")
    fork = {"scope": subtree, "expected": {**expected, "branchRevision": checkpoint["branchRevision"]},
            "requestId": request_id(), "args": {"checkpointRef": {"id": ref["id"], "digest": ref["digest"]},
            "name": "Historical experiment 8017", "initialState": "paused", "continuation": "portable"}}
    observer = Mcp(origin, mcp.token)
    observer.initialize()
    def committed():
        until = time.monotonic() + 15
        while True:
            try:
                snap = observer.call(name("operation.get"), {"scope": subtree, "readPoint": {"mode": "live"},
                                     "args": {"requestId": fork["requestId"]}})
                return snap["data"]["receipt"]
            except ProtocolFailure as exc:
                if "NOT_FOUND" not in str(exc) or time.monotonic() >= until:
                    raise
                time.sleep(0.1)
    found = mcp.lose_reply_after(name("branch.fork"), fork, committed)
    confirmed = mcp.call(name("branch.fork"), fork)
    assert found == confirmed and confirmed["status"] == "succeeded"
    child = confirmed["resultRef"]["scope"]
    assert child["organizationId"] == scope["organizationId"] and child["branchId"] != scope["branchId"]
    assert read("organization.get", scope)["data"] == source["data"], "fork modified the source organization"
    assert_denied(mcp, name("organization.get"), {"scope": child, "readPoint": {"mode": "live"}, "args": {}}, "FORBIDDEN")
    child_rights = sorted({by_op[k]["neededPermission"] for k in
                             ("organization.get", "branches.list", "compare", "workOrder.create", "resources.get", "budget.allocate")})
    change_grant(origin, owner, http, session_id, child, expected["policyRevision"], "control.grant", child_rights)
    offspring = read("organization.get", child)
    child_entities = offspring["data"]["entities"]
    old = {e["originId"]: e for e in historical}
    new = {e["originId"]: e for e in child_entities}
    assert None not in old and len(old) == len(historical) and len(new) == len(child_entities)
    assert set(old) == set(new), "fork changed semantic origins"
    mapped = {old[o]["id"]: new[o]["id"] for o in old}
    assert set(mapped).isdisjoint(mapped.values()), "fork reused source entity IDs"
    for origin_id, original in old.items():
        child_parent = new[origin_id]["parentId"]
        if original["parentId"] in mapped:
            assert child_parent == mapped[original["parentId"]], "internal parent points into the prior branch"
        assert new[origin_id]["executionState"] == "paused"
    branches = read("branches.list", scope, arguments={"parentBranchId": scope["branchId"]})["data"]["items"]
    assert [b["id"] for b in branches if b["sourceCheckpoint"]["digest"] == ref["digest"]] == [child["branchId"]]
    child_branch = next(b for b in branches if b["id"] == child["branchId"])
    assert child_branch["sourceReadPoint"]["commitSeq"] == at["commitSeq"]
    child_work = {**work, "requestId": request_id(), "scope": child,
                  "args": {**work["args"], "title": "Only in experiment 8017", "parentWorkOrderId": mapped[subtree["rootId"]]},
                  "expected": {"policyRevision": child_branch["policyRevision"],
                               "activationGeneration": child_branch["activationGeneration"],
                               "branchRevision": offspring["readPoint"]["branchRevision"]}}
    child_receipt = mcp.call(name("workOrder.create"), child_work)
    assert child_receipt["status"] == "succeeded"
    current = read("organization.get", scope)
    assert current["data"] == source["data"], "isolated child work changed the source projection"
    left = {"mode": "at", "branchId": scope["branchId"], "commitSeq": current["readPoint"]["commitSeq"]}
    right = {"mode": "at", "branchId": child["branchId"], "commitSeq": child_receipt["commitSeq"]}
    compared = read("compare", subtree, left, {"left": {"scope": subtree, "readPoint": left},
                    "right": {"scope": child, "readPoint": right}, "dimensions": ["structure", "state"]})
    changes = compared["data"]
    assert changes["commonAncestorReadPoint"]["commitSeq"] == at["commitSeq"]
    assert any(x["rightId"] == child_receipt["resultRef"]["id"] for x in changes["items"]), "comparison omitted new work"
    args.verified.append({"phase": "fixed-subtree-fork", "checkpointDigest": ref["digest"],
                          "sourceCut": at["commitSeq"], "child": child["branchId"], "entities": len(mapped)})
    from handoff_host import branch_expected
    child_target = {**child, "rootId": mapped[subtree["rootId"]]}
    assert not read("resources.get", child_target)["data"]["groups"], "fork inherited source funding"
    ceiling = {"money": {"currency": "XTS", "minorUnits": 100000}, "tokens": 100000, "wallTimeMs": None}
    opening = {"op": "control.fund", "requestId": request_id(), "scope": subtree,
               "expected": branch_expected(read, subtree), "amount": ceiling,
               "authorizationRef": {"id": "qualification-8017",
                                    "digest": "sha256:" + hashlib.sha256(b"fixture funding 8017").hexdigest()},
               "tariff": {"inputTokenMinorUnits": 1, "outputTokenMinorUnits": 4}}
    funded = owner_command(origin, owner, http, opening)
    assert owner_command(origin, owner, http, opening) == funded, "opening retry minted a second test envelope"
    split = {"scope": subtree, "requestId": request_id(), "expected": branch_expected(read, subtree),
             "args": {"sourceScope": subtree, "sourceBudgetId": funded["budgetId"],
                      "sourceBudgetRevision": funded["budgetRevision"], "targetScope": child_target,
                      "targetExpected": branch_expected(read, child_target),
                      "amount": {"money": {"currency": "XTS", "minorUnits": 20000},
                                 "tokens": 20000, "wallTimeMs": None}}}
    allocation = mcp.call(name("budget.allocate"), split)
    assert allocation["status"] == "succeeded" and mcp.call(name("budget.allocate"), split) == allocation
    donor_limits = read("resources.get", subtree)["data"]["groups"]
    child_limits = read("resources.get", child_target)["data"]["groups"]
    assert len(donor_limits) == len(child_limits) == 1
    for row, expected_units in [(donor_limits[0], 80000), (child_limits[0], 20000)]:
        assert row["limit"]["money"] == {"minorUnits": expected_units, "currency": "XTS"}
        assert row["limit"]["tokens"] == expected_units
    return {"allocationCommitSeq": allocation["commitSeq"], "limitsXTS": [80000, 20000],
            "phase": "installed-subtree-fork-and-compare", "checkpoint": ref["digest"],
            "sourceCut": at["commitSeq"], "sourceBranch": scope["branchId"], "childBranch": child["branchId"],
            "childOrder": child_receipt["resultRef"]["id"], "sourceProjectionUnchanged": True,
            "remappedEntities": len(mapped), "lostReplyRecovered": True, "freshGrantRequired": True}


def qualify(args, origin, bootstrap, session_id, mcp, catalog, specs, crash_and_restart, state):
    required = {row["mcpName"] for row in specs}
    if len(specs) != 36 or len(required) != 36 or sum(row["kind"] == "query" for row in specs) != 15:
        raise ValueError("unrecognized frozen Handoff 2 operations")
    if not required <= catalog.keys():
        raise AssertionError("installed catalog incomplete: " + ", ".join(sorted(required - catalog.keys())))
    by_op = {row["operation"]: row for row in specs}

    def name(op):
        return by_op[op]["mcpName"]

    def read(op, scope, point=None, arguments=None):
        result = mcp.call(name(op), {"scope": scope, "readPoint": point or {"mode": "live"},
                                     "args": arguments or {}})
        if result.get("error") or "data" not in result:
            raise AssertionError(f"{op} returned no snapshot")
        return result

    started = time.monotonic_ns()
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with owner_browser(args, origin, bootstrap) as browser:
        initial = receive(browser)
        scope, created = initial["scope"], initial["created"]
        live = {"scope": scope, "args": {}, "readPoint": {"mode": "live"}}
        assert_denied(mcp, name("organization.get"), live, "FORBIDDEN")
        ops = ("organization.get", "workOrders.list", "branches.list", "workOrder.create",
               "operation.get", "events.read", "checkpoint.create", "branch.fork", "compare", "state.export", "resources.get", "budget.allocate", "scope.resume")
        permissions = sorted({by_op[op]["neededPermission"] for op in ops})
        owner = administrative_token(origin, bootstrap, http)
        grant = change_grant(origin, owner, http, session_id, scope, 1, "control.grant", permissions)
        branch = next(b for b in read("branches.list", scope)["data"]["items"] if b["id"] == scope["branchId"])
        snapshot = read("organization.get", scope)
        args.verified.append({"phase": "native-owner-and-external-grant", "createdCommitSeq": created["commitSeq"],
                              "grantSeq": grant["commitSeq"], "oldAccessDenied": True})
        assert branch["executionState"] == "paused" and branch["policyRevision"] == grant["policyRevision"]
        assert snapshot["readPoint"]["commitSeq"] >= grant["commitSeq"]
        pre = {"policyRevision": branch["policyRevision"], "activationGeneration": branch["activationGeneration"],
               "branchRevision": snapshot["readPoint"]["branchRevision"]}
        title = "Retain report 4387"
        work = {"scope": scope, "requestId": request_id(), "expected": pre,
                "args": {"title": title, "description": "Verify the immutable document digest.",
                         "criteria": {"kind": "draft", "draft": {"items": [
                             {"id": "hash", "description": "Verify document SHA-256",
                              "verification": {"kind": "test", "instruction": "Recompute SHA-256 from frozen bytes."}, "required": True}]}},
                         "assigneeId": None, "parentWorkOrderId": None, "priority": "normal"}}
        sending = time.monotonic_ns()
        draft = mcp.call(name("workOrder.create"), work)
        acknowledged = time.monotonic_ns()
        assert draft["status"] == "succeeded" and draft["requestId"] == work["requestId"]
        assert draft == mcp.call(name("workOrder.create"), work), "lost-reply replay produced new work"
        order = draft["resultRef"]["id"]
        assert order == read("workOrders.list", scope)["data"]["items"][0]["id"]
        assert read("operation.get", scope, arguments={"requestId": work["requestId"]})["data"]["receipt"] == draft
        stale = {**work, "requestId": request_id()}
        assert_denied(mcp, name("workOrder.create"), stale, "STALE_REVISION")
        assert [item["id"] for item in read("workOrders.list", scope)["data"]["items"]] == [order]
        cut = {"mode": "at", "branchId": scope["branchId"], "commitSeq": created["commitSeq"]}
        assert all(e["id"] != order for e in read("organization.get", scope, cut)["data"]["entities"])
        send(browser, {"orderTitle": title, "orderId": order, "writeSeq": draft["commitSeq"],
                       "startedNs": str(sending), "acknowledgedNs": str(acknowledged)})
        observed = receive(browser)
        if browser.wait(timeout=30):
            raise RuntimeError("Installed Chromium did not close normally")
        args.verified.append({"phase": "installed-office-fanout", **observed["fanout"]})
        if not observed["fanout"]["observedWithinBudgets"]:
            raise AssertionError("independent Office clients exceeded observed local commit, reconnect or response-size budget")
        paused = observed["paused"]
        latest = read("branches.list", scope)
        assert latest["readPoint"]["commitSeq"] >= paused["commitSeq"]
        assert next(b for b in latest["data"]["items"] if b["id"] == scope["branchId"])["executionState"] == "paused"
        args.verified.append({"phase": "two-client-live-control-and-history", "workId": order,
                              "draftCommitSeq": draft["commitSeq"], "fixed": created["commitSeq"],
                              "pauseCommitSeq": paused["commitSeq"], "errorOnStaleCas": "STALE_REVISION"})

        # Kill the writer only after its receipt became observable in the other transport.
        # A new MCP connection authenticates using the original scoped native session.
        crash_and_restart()
        mcp = Mcp(origin, mcp.token)
        mcp.initialize()
        retained = read("operation.get", scope, arguments={"requestId": work["requestId"]})
        assert retained["data"]["receipt"] == draft, "post-crash native receipt changed"
        assert mcp.call(name("workOrder.create"), work) == draft, "retry after crash duplicated the order"
        assert [it["id"] for it in read("workOrders.list", scope)["data"]["items"]] == [order]
        assert all(it["id"] != order for it in read("organization.get", scope, cut)["data"]["entities"])
        args.verified.append({"phase": "same-install-sigkill-and-durable-retry", "signal": "SIGKILL",
                              "retainedReceipt": draft["intentDigest"], "orderCount": 1})

        # Exchange a fresh owner bearer after the physical restart. Native authentication
        # can rotate the desktop session while the separately issued MCP grant survives.
        owner = administrative_token(origin, bootstrap, http)
        fork = qualify_fork(args, origin, mcp, owner, http, session_id, scope, work, draft, specs, read)
        args.verified.append(fork)
        latest = read("branches.list", scope)
        final_policy = next(b for b in latest["data"]["items"] if b["id"] == scope["branchId"])["policyRevision"]
        revoke = change_grant(origin, owner, http, session_id, scope, final_policy, "control.revoke", permissions)
        assert_denied(mcp, name("organization.get"), {"scope": scope, "args": {}, "readPoint": cut}, "FORBIDDEN")
        if args.transport_out:
            change_grant(origin, owner, http, session_id, scope, revoke["policyRevision"], "control.grant", permissions)
    return {"scope": "installed-office-mcp-draft-and-history", "testedScope": scope, "elapsedNs": time.monotonic_ns() - started,
            "catalog": sorted(required), "created": created, "grantCommitSeq": grant["commitSeq"],
            "work": {k: draft[k] for k in ("requestId", "operationId", "intentDigest", "commitSeq", "branchRevision")},
            "historicalCut": observed["fixedCut"], "sigkillReceiptRecovered": True, "fork": fork, "paused": paused, "revokedAt": revoke["commitSeq"],
            "forcedWebGlLossReachedTable": initial["forcedWebGlLossReachedTable"],
            "installedOfficeFanout": observed["fanout"], "hostExport": None}
