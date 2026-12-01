"""Recompute the frozen, independently observable E2E-02 fork, pause and transfer predicates."""
import collections
import hashlib
import json

from compare_experiment_worlds import digest, one, require, validate_operation


def keyed(rows, field):
    result = {r[field]:r for r in rows}
    require(len(rows) == len(result) and all(isinstance(k, str) and k for k in result), "duplicate or missing public identity")
    return result


def projection(view, scope, graph=False):
    point = view["readPoint"]
    require(view["scope"] == scope and point["branchId"] == scope["branchId"] and point["mode"] == "at"
            and type(point["commitSeq"]) is int and point["commitSeq"] > 0
            and view["entitySha256"] == digest(view["entities"]), "fixed entity projection differs")
    if graph:
        require(view["dependencySha256"] == digest(view["dependencies"]), "fixed dependency projection differs")
        keyed(view["dependencies"], "id")
    return keyed(view["entities"], "id")


def fork_checks(row, checkpoint, stable):
    child = row["receipt"]["resultRef"]["scope"]
    source = checkpoint["request"]["scope"]
    p = row["projections"]
    original = projection(p["checkpoint"], source, True)
    before = projection(p["sourceBefore"], source, True)
    after = projection(p["sourceAfter"], source, True)
    inherited = projection(p["child"], child, True)
    require(source["branchId"] != child["branchId"] and source["organizationId"] == child["organizationId"]
            and p["checkpoint"]["readPoint"] == checkpoint["request"]["args"]["fromReadPoint"]
            and row["receipt"] == stable["queried"] == stable["retried"]
            and stable["request"]["args"]["checkpointRef"]["digest"] == checkpoint["response"]["resultRef"]["digest"],
            "fork is not rooted in the original stable request or fixed checkpoint")
    by_origin = keyed(inherited.values(), "originId")
    original_origins = keyed(original.values(), "originId")
    require(original and original_origins.keys() == by_origin.keys(), "child provenance set differs")
    remap = {r["id"]:by_origin[k]["id"] for k,r in original_origins.items()}
    mapping = {(r["originId"], r["sourceId"], r["childId"]) for r in row["originRemap"]}
    require(len(mapping) == len(row["originRemap"]) == len(original) and
            mapping == {(r["originId"], k, remap[k]) for k,r in original.items()}, "reported origin/id map differs")
    def edge(e, source_side):
        start, end = e["fromId"], e["toId"]
        require(start in (original if source_side else inherited) and
                (e["external"] or end in (original if source_side else inherited)), "dangling internal fork link")
        return (remap[start] if source_side else start, remap[end] if source_side and not e["external"] else end,
                e["relation"], e["external"], e.get("sourceBranchId"), e["state"])
    edges = collections.Counter(edge(e, True) for e in p["checkpoint"]["dependencies"])
    child_edges = collections.Counter(edge(e, False) for e in p["child"]["dependencies"])
    has_internal = any(not e["external"] and e["relation"] == "depends_on" for e in p["checkpoint"]["dependencies"])
    parents = [(remap[r["parentId"]], inherited[remap[k]]["parentId"]) for k,r in original.items() if r["parentId"] in remap]
    counts = row["authorityCounts"]
    require(counts.keys() == {"grants","activeWorkers","fundingAuthorizations","modelCharges"}
            and all(type(n) is int and n >= 0 for n in counts.values()), "invalid native authority census")
    return [before == after and keyed(p["sourceBefore"]["dependencies"],"id") == keyed(p["sourceAfter"]["dependencies"],"id"),
            not (original.keys() & inherited.keys()) and bool(parents) and all(a == b for a,b in parents)
            and has_internal and edges == child_edges,
            all(n == 0 for n in counts.values()) and row["inheritedFundingGroups"] == 0 and row["sourceObserverDenied"] is True]


def rendered(value):
    if isinstance(value, list):
        return [rendered(v) for v in value] if value else "Нет записей"
    if isinstance(value, dict):
        return {k:rendered(v) for k,v in value.items()}
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def pause_checks(row, op):
    pause = op["response"]
    require(row["pauseReceipt"] == pause, "admission observation belongs to another pause")
    reads = row["pauseReads"]
    point = {"branchId":op["request"]["scope"]["branchId"], "commitSeq":pause["commitSeq"], "mode":"at"}
    request = reads["request"]
    require(request == {"scope":op["request"]["scope"], "readPoint":point, "args":{}, "page":{"limit":50,"cursor":None}}, "wrong paused branch or cut")
    physical = reads["physical"]
    exchange = physical["wireExchange"]
    sent, received = exchange["request"], exchange["response"]
    require(sent["tag"] == "sobol.officeQuery" and sent["operation"] == "branches.list" and sent["input"] == request
            and received["requestId"] == sent["id"] and received["exitTag"] == "Success"
            and physical["visibleQueryResult"] is True and physical["visibleResultSha256"] ==
            hashlib.sha256(physical["visibleProjectionJson"].encode()).hexdigest(), "physical pause exchange or visible bytes differ")
    native = reads["mcpExchange"]
    require(native["method"] == "tools/call" and native["name"] == "sobol_branches_list"
            and native["protocol"] in ("2025-06-18","2025-11-25","2026-07-28")
            and type(native["requestId"]) is int and native["requestId"] > 0 and type(native["responseId"]) is int
            and native["responseId"] == native["requestId"] and native["argumentsSha256"] == digest(request)
            and native["structuredResultSha256"] == digest(reads["mcp"])
            and all(physical[k] is False for k in ("staged","confirmed","visibleReceipt")),
            "external MCP or physical query provenance differs")
    states = []
    for side in ("office","mcp"):
        value = reads[side]
        require(all(value["readPoint"][k] == v for k,v in point.items() if k != "mode"), "pause view escaped its fixed read point")
        page = value["page"]
        require(page["returned"] == len(value["data"]["items"]) and page["hasMore"] is False
                and page["nextCursor"] is None, "paused branch observation has an incomplete page")
        branch = one(value["data"]["items"], "id", point["branchId"])
        require(branch["organizationId"] == request["scope"]["organizationId"], "pause view relates to another organization")
        states.append((branch["activationGeneration"],branch["executionState"]))
    require(row["before"].keys() == {"admittedWorkers","physicalAttempts"} and row["before"]["admittedWorkers"]
            and len(row["before"]["physicalAttempts"]) == 1 and row["physicalBefore"], "missing in-flight native or physical admission")
    return [row["before"] == row["after"] and row["physicalBefore"] == row["physicalAfter"],
            states[0] == states[1] and states[0][1] == "paused" and json.loads(physical["visibleProjectionJson"]) == rendered(reads["office"]["data"])]


def transfer_checks(accepted, op, awards):
    req, receipt = op["request"], op["response"]
    source, target = req["args"]["source"], req["scope"]
    require(accepted["ownerTransfer"] == receipt and all(accepted[k] == awards[k] for k in ("left","right"))
            and source["scope"]["organizationId"] == target["organizationId"] and source["scope"]["branchId"] != target["branchId"],
            "different transfer, installation or pair of independent branch decisions")
    right = awards["right"]
    accepted_ref = {k:right["receipt"]["resultRef"][k] for k in ("id","digest")}
    p = accepted["transferProjections"]
    before, after = [projection(p["source" + when], source["scope"]) for when in ("Before","After")]
    target_before, target_after = [projection(p["target" + when], target) for when in ("Before","After")]
    moved = receipt["resultRef"]
    imported = accepted["transferredArtifact"]
    require(p["targetBefore"]["readPoint"]["commitSeq"] < receipt["commitSeq"] <= p["targetAfter"]["readPoint"]["commitSeq"]
            and p["sourceBefore"]["readPoint"]["commitSeq"] <= p["sourceAfter"]["readPoint"]["commitSeq"],
            "transfer projections do not bracket the accepted target publication")
    return [req["args"]["artifactRef"] == right["artifactRef"] and req["args"]["acceptanceRef"] == accepted_ref
            and req["args"]["criteriaRef"] == right["criteriaRef"] and source["readPoint"]["commitSeq"] == right["receipt"]["commitSeq"]
            and moved["digest"] == imported["digest"] == right["artifactRef"]["digest"]
            and imported["producerWorkOrderId"] == right["producer"]["workOrderId"] and not imported["acceptanceIds"],
            before == after and moved["id"] not in target_before and moved["id"] in target_after
            and {k:v for k,v in target_after.items() if k != moved["id"]} == target_before]


def evaluate(rows, world, steps):
    observed = {}
    def phase(name):
        return one(rows, "phase", name)
    def operation(step):
        row = one([r for r in rows if r.get("phase") == "frozen-owner-surface"], "stepId", step)
        validate_operation(row, world, steps[step])
        return row
    tests = [("S08","advisor-fork-identity-and-authority","projections",lambda row:fork_checks(row,operation("S02"),phase("advisor-recovers-committed-fork"))),
             ("S15","no-new-branch-admission-through-late-reply","pauseReads",lambda row:pause_checks(row,operation("S15"))),
             ("S20","independent-accepted-branch-results","transferProjections",lambda row:transfer_checks(row,operation("S20"),phase("both-independent-branch-decisions")))]
    for step, name, key, check in tests:
        candidates = [r for r in rows if r.get("phase") == name]
        if not candidates or key not in candidates[0]:
            continue
        require(len(candidates) == 1, "ambiguous predicate observation")
        results = check(candidates[0])
        require(len(results) == len(steps[step]["assertions"]), "frozen assertions changed")
        observed[step] = [{"assertion":digest(a), "passed":v, "row":digest(candidates[0])}
                          for a,v in zip(steps[step]["assertions"],results,strict=True)]
    return observed
