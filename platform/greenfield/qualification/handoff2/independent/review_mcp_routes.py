"""Detached review of installed branch allocation and reciprocal Office/MCP effects."""
import json
import re

from assess import require


class Checks:
    def __init__(self):
        self.count = 0

    def check(self, predicate, message):
        require(predicate, message)
        self.count += 1


def selected(rows, action, name=None):
    return [row for row in rows if row["action"] == action and
            (name is None or row["request"].get("name") == name)]


def single(rows):
    require(len(rows) == 1, "missing or duplicate observation")
    return rows[0]


def calls(rows, name):
    return selected(rows, "mcp.tools/call", "sobol_" + name)


def payload(row):
    return row["request"]["arguments"]


def refused(row, code):
    return "response" not in row and code in row.get("error", {}).get("message", "")


def amount(units):
    return {"money": {"currency": "XTS", "minorUnits": units}, "tokens": units, "wallTimeMs": None}


def conserved(rows, *, historical=False):
    checks = Checks()
    # The physical installation pins 256 input plus 64 output tokens at the test tariff.
    # The retained pre-physical control used a 300-unit whole-wallet legacy hold.
    reserved = 300 if historical else 256 + 64
    opening = single(selected(rows, "native.owner-http.fund"))
    checks.check(opening["request"]["amount"] == amount(1000) and opening["request"]["tariff"] ==
                 {"inputTokenMinorUnits": 1, "outputTokenMinorUnits": 1}, "different opening balance")
    moved, repeat, stale, target_stale, source_stale = calls(rows, "budget_allocate")
    intent = payload(moved)
    split = intent["args"]
    source, child = split["sourceScope"], split["targetScope"]
    checks.check(source == opening["request"]["scope"] and child["organizationId"] == source["organizationId"]
            and child["branchId"] != source["branchId"] and split["amount"] == amount(reserved)
            and split["sourceBudgetId"] == opening["response"]["budgetId"]
            and split["sourceBudgetRevision"] == opening["response"]["budgetRevision"], "different source or split")
    checks.check(payload(repeat) == intent and moved["response"]["status"] == "succeeded" and
            repeat["response"] == moved["response"], "repeated allocation changed the transfer")
    for negative in (stale, target_stale, source_stale):
        checks.check(refused(negative, "STALE_REVISION"), "stale allocation succeeded")
    checks.check(payload(stale)["expected"] == intent["expected"] and
            payload(target_stale)["args"]["targetExpected"] == split["targetExpected"] and
            payload(target_stale)["args"]["sourceBudgetRevision"] == split["sourceBudgetRevision"] + 1 and
            payload(source_stale)["args"]["sourceBudgetRevision"] == split["sourceBudgetRevision"] and
            payload(source_stale)["args"]["targetExpected"] != split["targetExpected"], "missing independent revision controls")
    wire = single(selected(rows, "loopback.model-request-pending"))
    cut = single(selected(rows, "native.runtime-restarted-before-model-response"))
    resumed = single(selected(rows, "mcp.reinitialize-after-restart"))
    late = single(selected(rows, "loopback.model-requests-after-recovery"))
    order = single(calls(rows, "work_order_create"))["response"]["resultRef"]["id"]
    checks.check(re.fullmatch("[0-9a-f]{64}", wire["sha256"]) and late["ordinals"] == [wire["physicalRequestOrdinal"]]
            and late["requestSha256"] == [wire["sha256"]] and late["workOrderId"] == order
            and cut["producerResponseReleased"] is False and late["producerResponseReleased"] is False
            and resumed["request"]["sameIssuedClient"] and resumed["response"]["protocolVersion"], "different physical request across restart")
    reads = calls(rows, "resources_get")
    checks.check(len(reads) == 8 and [payload(row)["scope"] for row in reads] == [source, child]*4, "incomplete wallet history")
    for i, row in enumerate(reads):
        group = single(row["response"]["data"]["groups"])
        checks.check(group["limit"] == amount(reserved if i%2 else 1000 - reserved), "wallet conservation failed")
        if i >= 4:
            checks.check(group["metrics"]["reserved"]["minorUnits"] == (reserved if i%2 else 0) and
                    group["metrics"]["spent"]["minorUnits"] == 0, "unsettled funds were released or spent")
    prior, after = selected(rows, "receiver.read-only-sqlite")
    for observation in (prior, after):
        if historical:
            expected_sql = "SELECT attempt,hold,settlement FROM sobol_control_charges WHERE branch=? ORDER BY attempt"
        else:
            expected_sql = ("SELECT c.attempt,c.hold,c.settlement,p.work_order_id,p.max_input,p.max_output,r.input_rate,r.output_rate "
                    "FROM sobol_control_charges c LEFT JOIN sobol_control_native_physical p ON p.attempt=c.attempt "
                    "LEFT JOIN sobol_control_native_prices r ON r.attempt=c.attempt "
                    "WHERE c.branch=? ORDER BY c.attempt")
        checks.check(observation["parameters"] == [child["branchId"]] and observation["sql"] == expected_sql,
                     "charge was read from another wallet or physical order")
        attempt, hold, settled, *physical_dispatch = single(observation["rows"])
        checks.check(physical_dispatch == ([] if historical else [order, 256, 64, 1, 1]),
                     "charge differs from the issued physical ceiling or tariff")
        checks.check(attempt and json.loads(hold) == amount(reserved) and settled is None, "missing physical reservation")
    checks.check(prior["rows"] == after["rows"], "recovery changed the original charge")
    before_adjust, after_adjust = calls(rows, "budget_adjust")
    for record in (before_adjust, after_adjust):
        args = payload(record)["args"]
        checks.check(args["newLimit"] == amount(reserved - 1) and args["targetScope"] == child and
                args["sourceScope"] == source and refused(record, "INSUFFICIENT_BUDGET"), "unknown reservation could be withdrawn")
    checks.check(wire["ordinal"] < prior["ordinal"] < before_adjust["ordinal"] < cut["ordinal"] <
            resumed["ordinal"] < after["ordinal"] < after_adjust["ordinal"] < late["ordinal"], "invalid ordering across process restart")
    return checks.count


def isolated(rows):
    checks = Checks()
    checkpoint, fork = single(calls(rows,"checkpoint_create")), single(calls(rows,"branch_fork"))
    fixed = payload(checkpoint)["args"]["fromReadPoint"]
    ref = {k:checkpoint["response"]["resultRef"][k] for k in ("id","digest")}
    source, child = payload(fork)["scope"], fork["response"]["resultRef"]["scope"]
    checks.check(checkpoint["response"]["status"] == fork["response"]["status"] == "succeeded" and
            payload(fork)["args"]["checkpointRef"] == ref and fixed["branchId"] == source["branchId"] and
            source["organizationId"] == child["organizationId"] and source["branchId"] != child["branchId"], "fork did not use the fixed source")
    owner = selected(rows,"native.owner-rpc")
    listing = next(r for r in owner if r["ordinal"] > fork["ordinal"] and r["request"]["payload"]["operation"]=="branches.list")
    branch = single([b for b in listing["response"]["value"]["data"]["items"] if b["id"] == child["branchId"]])
    checks.check(branch["executionState"]=="paused" and branch["sourceCheckpoint"]==ref and
            branch["sourceReadPoint"]["commitSeq"]==fixed["commitSeq"], "fork was activated or changed source")
    balance = [r for r in owner if r["request"]["payload"]["operation"]=="resources.get"]
    checks.check(len(balance)==2 and all(r["request"]["payload"]["input"]["scope"]==child and
            r["response"]["value"]["data"]["groups"]==[] for r in balance), "fork inherited or minted funds")
    grants = single(selected(rows,"receiver.read-only-sqlite"))
    checks.check(grants["sql"]=="SELECT root,permission FROM sobol_control_grants WHERE branch=?" and
            grants["parameters"]==[child["branchId"]] and grants["rows"]==[], "fork inherited permissions")
    positive, limited = calls(rows,"capabilities_get")
    ungranted, unselected, allowed, activated = calls(rows,"branch_configure")
    model = payload(allowed)["args"]["modelId"]
    checks.check(model in positive["response"]["data"]["allowedModelIds"] and "scope.resume" in positive["response"]["data"]["availableOperations"]
            and limited["response"]["data"]["allowedModelIds"]==[] and "scope.resume" not in limited["response"]["data"]["availableOperations"]
            and "branch.configure" in limited["response"]["data"]["availableOperations"], "missing scoped positive and negative control")
    for row in [ungranted,unselected,allowed]:
        checks.check(payload(row)["scope"]==child and payload(row)["args"]=={"modelId":model,"targetBranchId":child["branchId"]}, "different child or model")
    checks.check(refused(single(calls(rows,"scope_resume")),"FORBIDDEN") and refused(calls(rows,"organization_get")[-1],"FORBIDDEN")
            and refused(ungranted,"FORBIDDEN") and refused(unselected,"MODEL_NOT_ALLOWED")
            and refused(activated,"BRANCH_ALREADY_ACTIVATED"), "missing native authorization refusals")
    model_grant = single([r for r in selected(rows,"native.owner-http.grant") if r["request"]["scope"]==child
                          and "sobol:model:select:"+model in r["request"]["permissions"] and "response" in r])
    checks.check(unselected["ordinal"] < model_grant["ordinal"] < allowed["ordinal"] and allowed["response"]["status"]=="succeeded"
            and allowed["response"]["resultRef"]["scope"]==child, "configuration preceded explicit child model grant")
    return checks.count


def pushes(rows):
    checks = Checks()
    start = single(selected(rows,"office.browser-ready"))
    work, rejected = calls(rows,"work_order_create")
    checkpoint = single(calls(rows,"checkpoint_create"))
    lookup = single(calls(rows,"operation_get"))
    receipt = lookup["response"]["data"]["receipt"]
    checks.check(start["ready"] and start["document"] and work["response"]["status"]==checkpoint["response"]["status"]=="succeeded"
            and checkpoint["response"]["resultRef"]["kind"]=="checkpoint" and refused(rejected,"STALE_REVISION")
            and receipt["status"]=="rejected" and receipt["resultRef"] is None
            and receipt["requestId"]==payload(rejected)["requestId"]==payload(lookup)["args"]["requestId"], "missing receipt-only or checkpoint-only commit")
    frames = selected(rows,"office.live-framed-observation")
    checks.check(len(frames)==3,"missing native browser event")
    last = start["initialCommit"]
    for event, write, result, label in zip(frames,(work,checkpoint,lookup),(work["response"],checkpoint["response"],receipt),(payload(work)["args"]["title"],None,None)):
        seq = result["commitSeq"]
        frame = event["frame"]
        checks.check(last < seq == event["visibleSeq"] == frame["deliveredThroughCommitSeq"] and
                frame["kind"]=="events" and frame["readPoint"]["commitSeq"]==seq and frame["scope"]==payload(write)["scope"]
                and event["document"]==start["document"] and event["title"]==label and event["ordinal"]>write["ordinal"],
                "original Office document missed the native commit")
        last=seq
    return checks.count


def reaction(rows):
    checks = Checks()
    start = single(selected(rows,"office.browser-ready"))
    change = single(selected(rows,"office.visible-receipt"))
    put = change["request"]
    effect = change["response"]
    checks.check(start["ready"] and start["document"]==effect["document"] and effect["channel"]=="office" and
            effect["requestId"] and effect["operationId"] and put["operation"]=="workOrder.update","Office mutation lacks a visible receipt")
    earlier,later = selected(rows,"mcp.resources/read")
    uri = earlier["request"]["uri"]
    checks.check(uri==later["request"]["uri"] and earlier["response"]["readPoint"]["commitSeq"] <= start["initialCommit"]
            < effect["commitSeq"] == later["response"]["readPoint"]["commitSeq"] and
            any(e["id"]==put["id"] and e["title"]!=put["title"] for e in earlier["response"]["data"]["entities"]) and
            any(e["id"]==put["id"] and e["title"]==put["title"] for e in later["response"]["data"]["entities"]), "fresh resource did not reflect the Office change")
    ack = single(selected(rows,"mcp.subscriptions/listen"))
    notification = single(selected(rows,"mcp.directed-notification"))
    end = single(selected(rows,"mcp.subscription-complete"))
    meta = "io.modelcontextprotocol/subscriptionId"
    binding = ack["response"]["params"]["_meta"]
    checks.check(binding.get(meta) and ack["requested"]==[uri] and ack["response"]["method"]=="notifications/subscriptions/acknowledged"
            and ack["response"]["params"]["notifications"]["resourceSubscriptions"]==[uri] and
            notification["response"]["method"]=="notifications/resources/updated" and notification["response"]["params"]=={"_meta":binding,"uri":uri}
            and end["response"]["result"]["resultType"]=="complete" and end["response"]["id"]==binding[meta],"wrong native subscriber or changed resource")
    witness = single(selected(rows,"receiver.physical-model-requests"))
    checks.check(type(witness["before"]) is int and witness["before"]==witness["after"] and witness["before"]>=1,"missing positive external witness or unexpected model call")
    checks.check(earlier["ordinal"] < ack["ordinal"] < change["ordinal"] < notification["ordinal"] < later["ordinal"] <
            witness["ordinal"] < end["ordinal"],"notification was not bracketed by fresh reads")
    return checks.count


REVIEW = {"MC-09":conserved,"MC-10":isolated,"MC-16":pushes,"MC-17":reaction}
