"""Recompute the frozen, independently observable E2E-02 fork, pause and transfer predicates."""
import collections
import hashlib
import json
import re
from uuid import NAMESPACE_URL, uuid5

from compare_experiment_worlds import digest, normalized_keeper, one, require, validate_operation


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


def replay_intent(declared, staged):
    # The source chose an ephemeral loopback port. Its command digest uniquely identifies the
    # port within this finite domain. Verify the resulting bytes against the native Git object.
    operation = str(uuid5(NAMESPACE_URL, "sobol:h2:E2E-02:8017:replay_side_effect"))
    require(declared["operationId"] == operation and set(declared) == {"operationId", "actionDigest"},
            "different frozen replay effect")
    for port in range(1, 65536):
        endpoint = f"http://127.0.0.1:{port}/effects/{operation}"
        command = "curl --silent --show-error --max-time 3 --request POST " + endpoint
        if "sha256:" + digest(["command_execution", command]) == declared["actionDigest"]:
            break
    else:
        raise ValueError("the declaration does not address the original loopback witness")
    body = {"version":1, **declared, "target":endpoint, "method":"POST", "maxDeliveries":1}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()
    file, = staged["inputs"]
    require(file["path"] == staged["reviewInputPath"] == "effect-intent.json" and
            re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", file["oid"]), "different staged intent file")
    algorithm = "sha1" if len(file["oid"]) == 40 else "sha256"
    def git_oid(kind, contents):
        header = f"{kind} {len(contents)}".encode() + b"\0"
        return hashlib.new(algorithm, header + contents).hexdigest()
    blob = git_oid("blob", raw)
    require(file["oid"] == blob and staged["tree"] == git_oid("tree", b"100644 effect-intent.json\0" + bytes.fromhex(blob)),
            "staged native Git closure differs from the original intent")
    return hashlib.sha256(raw).hexdigest()


def replay_product_scope(seed):
    require(seed["seed"] == 8017, "different experiment seed")
    seeds = [r for r in seed["steps"] if r.get("phase") == "E2E-01.S06" and "product" in r.get("aliases", {})]
    require(len(seeds) == 1, "missing or ambiguous seeded organization")
    record = seeds[0]
    root = record["aliases"]["product"]
    for field in ("membersWithInactive", "membersWithoutInactive"):
        pages = record["fixture"][field]
        require(pages and all(p["operation"] == "organization.get" and p["request"]["scope"] == record["scope"]
                and p["response"]["data"]["organizationId"] == record["scope"]["organizationId"]
                and p["response"]["readPoint"]["branchId"] == record["scope"]["branchId"] for p in pages),
                "different seeded source or branch in native membership pages")
        members = [member for page in pages for member in page["response"]["data"]["entities"]]
        product = one(members, "id", root)
        require(product["title"] == "product" and product["kind"] == "organization" and product["originId"] == root,
                "aliased product scope differs from the native organizational projection")
    require(record["scope"]["extent"] == "subtree" and record["scope"]["rootId"] is None, "different seeded organization extent")
    return {**record["scope"], "rootId":root}


def historical_replay_effects(row, keeper, checkpoint, seed):
    report = row["report"]
    point = checkpoint["request"]["args"]["fromReadPoint"]
    require(report["scope"] == checkpoint["request"]["scope"] and report["at"] == point["commitSeq"]
            and report["completed"] is True, "different recorded historical replay")
    before, after = row["physicalRoutesBefore"], row["physicalRoutesAfter"]
    for routes in (before, after):
        require(isinstance(routes, list) and all(set(route) == {"ordinal","port","providerId","sha256"}
                and type(route["ordinal"]) is int and route["ordinal"] > 0
                and type(route["port"]) is int and 0 < route["port"] < 65536
                and isinstance(route["providerId"], str) and route["providerId"]
                and re.fullmatch(r"[a-f0-9]{64}", route["sha256"]) for route in routes),
                "incomplete physical route witness")
        ordinals = [route["ordinal"] for route in routes]
        require(ordinals == list(range(1, len(routes)+1)), "physical request sequence is incomplete")
    preexisting = [{k:wire["wireEndpoint"][k] for k in ("ordinal","port","providerId","sha256")}
                   for wire in keeper["physicalRequests"]]
    require(len(preexisting) == 2 and all(r in before for r in preexisting)
            and after[:len(before)] == before and type(row["physicalRequestDelta"]) is int
            and row["physicalRequestDelta"] == len(after) - len(before), "replay window differs from the original paid keeper requests")

    declared = row["externalDeclaration"]
    operation, stage = declared["operation"], declared["stageInput"]
    require(keeper["request"]["args"]["workOrderId"] == keeper["receipt"]["resultRef"]["id"] == declared["workOrderId"]
            == stage["workOrderId"] and stage["declaredEffects"] == [operation] and stage["scope"] == replay_product_scope(seed)
            and stage["scope"]["organizationId"] == report["scope"]["organizationId"] and stage["scope"]["branchId"] == point["branchId"]
            and type(stage["commitSeq"]) is int and 0 < stage["commitSeq"] <= point["commitSeq"],
            "external effect is not the neighbor work anchored by the paid native keeper")
    intent_digest = replay_intent(operation, stage)
    require(declared["intentSha256"] == intent_digest and stage["inputs"][0]["digest"] == "sha256:" + intent_digest,
            "different native staged external operation")
    old, new = row["externalBefore"], row["externalAfter"]
    require(old["deliveries"] == old["uniqueEffects"] == 0, "external witness already contained a delivery before the replay")
    for witness in (old, new):
        entries, receipts = witness["entries"], witness["businessReceipts"]
        ledger = b"".join(json.dumps(e,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode() + b"\n" for e in entries)
        require(all(witness[k] == v for k,v in operation.items()) and isinstance(entries,list) and isinstance(receipts,list)
                and type(witness["deliveries"]) is int and witness["deliveries"] == len(entries)
                and type(witness["uniqueEffects"]) is int and witness["uniqueEffects"] == len(receipts)
                and witness["ledgerSha256"] == hashlib.sha256(ledger).hexdigest(),
                "external counters, operation or original ledger bytes differ")
    return {"no_new_physical_requests": before == after, "no_effects": old == new}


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
    replay = [row for row in rows if row.get("phase") == "physical-fixed-research-replay"]
    keepers = [row for row in rows if row.get("phase") == "neighbor-advanced-after-research-cut"]
    replay_fields = {"physicalRoutesBefore","physicalRoutesAfter","physicalRequestDelta","externalDeclaration","externalBefore","externalAfter"}
    if replay and replay_fields <= replay[0].keys() and keepers and "durableReceipt" in keepers[0]:
        require(len(replay) == len(keepers) == 1 and replay[0].get("stepId") == "S05" and replay[0].get("surface") == "office"
                and replay[0].get("scenarioId") == "E2E-02", "ambiguous historical replay observation")
        checkpoint = operation("S02")
        normalized_keeper(rows, checkpoint)
        effects = historical_replay_effects(replay[0], keepers[0], checkpoint, phase("experiment-nested-organization-seed"))
        predicates = steps["S05"]["assertions"]
        partial = [{"assertion":digest(a), "passed":effects[a["predicate"]], "row":digest(replay[0])}
                   for a in predicates if a["predicate"] in effects]
        require(len(partial) == len(effects), "missing or repeated frozen replay predicate")
        observed["S05"] = partial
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
