"""Real native producer, independently keyed receiver grade and an owner-selected transfer."""

import hashlib
import time

from execution_scenario import approve_bounded_command, observe_settlement, output_artifact, producer_script
from handoff_host import canonical, public_snapshot
from office_mcp_scenario import owner_browser, receive
from scenario_surface import physical_office
from signed_scenario import review_frozen_result


def fixed_projection(read, scope, point=None, *, include_graph=False):
    """Retain the complete public projection and its canonical digest at one immutable cut."""
    if point is None:
        resolved = read("organization.get", scope)["readPoint"]
        point = {"mode": "at", "branchId": scope["branchId"], "commitSeq": resolved["commitSeq"]}
    if point["branchId"] != scope["branchId"] or point["mode"] != "at":
        raise AssertionError("projection requires a fixed cut of the selected branch")
    def page_read(op, region, at, page):
        value = read(op, region, at, {"includeInactive": True} if include_graph else {}, page)
        if value["readPoint"]["branchId"] != at["branchId"]:
            raise AssertionError("organization page escaped the selected branch")
        return value
    entities = public_snapshot(page_read, scope, point)
    result = {"scope": scope, "readPoint": point, "entities": entities,
              "entitySha256": hashlib.sha256(canonical(entities)).hexdigest()}
    if include_graph:
        links = []
        seen = set()
        cursor = None
        while True:
            page = {"limit": 32, **({"cursor": cursor} if cursor is not None else {})}
            value = read("dependencies.list", scope, point, {}, page)
            resolved = value["readPoint"]
            if resolved["branchId"] != point["branchId"] or resolved["commitSeq"] != point["commitSeq"]:
                raise AssertionError("dependency page escaped the selected branch or cut")
            links.extend(value["data"]["items"])
            if not value["page"]["hasMore"]:
                break
            cursor = value["page"]["nextCursor"]
            if not cursor or cursor in seen:
                raise AssertionError("fixed dependency pagination did not advance")
            seen.add(cursor)
        if len({r["id"] for r in links}) != len(links):
            raise AssertionError("fixed dependency projection repeated an edge")
        result.update(dependencies=links, dependencySha256=hashlib.sha256(canonical(links)).hexdigest())
    return result


def build_result(args, origin, secret, database, witness, scope, order, plan, activate, read, expected, slot, wire):
    handler, calls = producer_script(plan)
    approved = []
    if order in witness.routes:
        raise ValueError("branch producer already has an active response schedule")
    witness.routes[order] = wire.receive(handler)
    try:
        operation = activate()
        def approve(row):
            if calls and not approved:
                approve_bounded_command(args, origin, secret, row, "mkdir -p results && cp app.mjs results/app.mjs", approved)
        settled = observe_settlement(database, order, operation["operationId"], time.monotonic()+120, approve)
    finally:
        witness.routes.pop(order, None)
    if len(calls) != 2 or "outcomeSha256" not in calls[-1]:
        raise AssertionError("branch build did not finish one physical native tool call")
    artifact = output_artifact(args, database, order, scope, settled["thread"], read, expected,
                               repair=True, marker="branch-" + slot)
    return settled, artifact


def grade_result(args, origin, secret, owner, http, database, witness, scope, order, reviewer, slot,
                 input_bytes, criteria, stage, plan, settled, artifact, read, write):
    def run_reviewer(subject):
        local = {**scope, "rootId": subject, "extent": "self"}
        write("scope.pause", local, {"reason": "Bind the named independent reviewer to its own native session"})
        activation = write("scope.resume", local, {"reason": "Check the frozen branch build with the existing allowance"})
        return observe_settlement(database, subject, activation["operationId"], time.monotonic()+120, require_seal=True)
    return review_frozen_result(args, origin, secret, owner, http, database, witness, scope, order, slot, reviewer,
        input_bytes, criteria, stage, settled, artifact, plan, "accepted", read, write, run_reviewer,
        expected_instance={"a":witness.instance_id, "b":witness.alternate_instance_id}[slot], fence_order_only=True)


def compare_and_transfer(args, origin, secret, actor, mcp, tools, main, child, left, right, read, write, confirm_advisor_read):
    if (left["verifierSha256"] == right["verifierSha256"] or
        left["reviewer"]["nativeSessionId"] == right["reviewer"]["nativeSessionId"] or
        left["producer"]["nativeSessionId"] == right["producer"]["nativeSessionId"]):
        raise AssertionError("the experiment reused a verifier, reviewer or producer between branches")
    def fixed(scope, result):
        return {"mode": "at", "branchId": scope["branchId"], "commitSeq": result["receipt"]["commitSeq"]}
    left_point, right_point = fixed(main, left), fixed(child, right)
    compare_args = {"left": {"scope": main, "readPoint": left_point}, "right": {"scope": child, "readPoint": right_point},
                    "dimensions": ["structure", "results", "cost", "performance"]}
    page_cursor = {"limit":50, "cursor":None}
    query = {"scope": main, "readPoint": left_point, "args": compare_args, "page":page_cursor}
    external = mcp.call(tools["compare"]["mcpName"], query)["data"]
    rendered, physical = physical_office(args, origin, secret, "E2E-02", "S19", "compare", "Query", query)
    comparison = read("compare", main, left_point, compare_args, page_cursor)["data"]
    if (comparison != external
            or comparison != rendered["data"] or rendered["page"]["nextCursor"] is not None
            or not physical.get("visibleQueryResult")):
        raise AssertionError("the owner, independent MCP observer and native Office disagree at the two accepted cuts")
    if (comparison["leftReadPoint"]["commitSeq"] != left_point["commitSeq"] or
        comparison["rightReadPoint"]["commitSeq"] != right_point["commitSeq"] or not comparison["commonAncestorReadPoint"]):
        raise AssertionError("comparison did not bind the accepted cuts to their common ancestor")
    def origins(scope, point):
        rows = public_snapshot(read, scope, point)
        by_origin = {row["originId"]:row["id"] for row in rows}
        if None in by_origin or len(by_origin) != len(rows):
            raise AssertionError("independent fixed projection has ambiguous semantic origins")
        return by_origin
    left_origins = origins(main, left_point)
    right_origins = origins(child, right_point)
    actual = {row["originId"]:(row["leftId"],row["rightId"]) for row in comparison["items"]}
    expected = {key:(left_origins.get(key),right_origins.get(key)) for key in left_origins.keys() | right_origins.keys()}
    if len(actual) != len(comparison["items"]) or actual != expected:
        raise AssertionError("comparison failed to match the two independent historical projections by origin")
    for side in ("left", "right"):
        total = comparison[side + "Metrics"]["spent"]
        delta = comparison[side + "IncrementalMetrics"]["spent"]
        shared = comparison["commonAncestorMetrics"]["spent"]
        if not all(n and n["currency"] == "XTS" for n in (total, delta, shared)):
            raise AssertionError("comparison could not measure split branch costs in the supplied currency")
        if total["minorUnits"] != shared["minorUnits"] + delta["minorUnits"]:
            raise AssertionError("branch total differs from common ancestry plus its incremental cost")
    # This is an independent observation only. It must never count as the
    # advisor's command or authorize a transfer when the actor cannot read.
    args.verified.append({"phase":"fixed-owner-projections-agree","items":len(actual),
                          "digest":hashlib.sha256(canonical(comparison)).hexdigest()})
    confirm_advisor_read()
    if actor.call("compare", query).get("data") != comparison:
        raise AssertionError("the funded advisor failed to reproduce the independent fixed-cut comparison")
    args.verified.append({"phase":"advisor-and-owner-compare-two-fixed-cuts","scenarioId":"E2E-02","stepId":"S19",
                          "surface":"mcp_native","coverage":"operation_and_assertions","left":left_point,"right":right_point,
                          "comparisonSha256":hashlib.sha256(canonical(comparison)).hexdigest(),"physical":physical,
                          "comparedOrigins":len(expected),
                          "nativeObservation":actor.calls[-1]})
    selection = {"sourceScope": child, "targetScope": main, "workOrderId": right["producer"]["workOrderId"],
                 "artifactRef": right["artifactRef"], "acceptanceRef": {k:right["receipt"]["resultRef"][k] for k in ("id","digest")},
                 "reviewerIdentityRef": right["reviewed"]["reviewerIdentityRef"]}
    with owner_browser(args, origin, secret, decision=selection) as page:
        visual = receive(page)["visual"]
        if page.wait(timeout=30) or not visual["shots"]:
            raise AssertionError("installed Office did not render the selected branch acceptance and provenance")
    before = fixed_projection(read, child)
    target_before = fixed_projection(read, main)
    receipt = write("result.transfer", main, {"source": {"scope": child, "readPoint": right_point},
        "artifactRef": selection["artifactRef"], "acceptanceRef": selection["acceptanceRef"],
        "criteriaRef": right["criteriaRef"], "targetParentId": None})
    moved = {k: receipt["resultRef"][k] for k in ("id","digest")}
    imported = read("artifact.get", main, arguments={"artifactRef": moved})["data"]["artifact"]
    after = fixed_projection(read, child)
    target_after = fixed_projection(read, main)
    if (moved["digest"] != right["artifactRef"]["digest"] or imported["producerWorkOrderId"] != selection["workOrderId"]
            or imported["acceptanceIds"] or after["entities"] != before["entities"]):
        raise AssertionError("transfer rewrote source history, content or producer provenance")
    if {e["id"]:e for e in target_after["entities"] if e["id"] != moved["id"]} != {e["id"]:e for e in target_before["entities"]}:
        raise AssertionError("import changed objects outside the selected target artifact")
    return {"left":left, "right":right, "comparison":comparison, "comparisonSha256":hashlib.sha256(canonical(comparison)).hexdigest(),
            "transferProjections": {"sourceBefore":before, "sourceAfter":after, "targetBefore":target_before, "targetAfter":target_after},
            "ownerTransfer":receipt, "transferredArtifact":imported, "ownerView":visual}
