"""Real native producer, independently keyed receiver grade and an owner-selected transfer."""

import hashlib
import time

from execution_scenario import approve_bounded_command, observe_settlement, output_artifact, producer_script
from handoff_host import canonical, public_snapshot
from office_mcp_scenario import owner_browser, receive
from scenario_surface import physical_office
from signed_scenario import review_frozen_result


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
        return observe_settlement(database, subject, activation["operationId"], time.monotonic()+120)
    return review_frozen_result(args, origin, secret, owner, http, database, witness, scope, order, slot, reviewer,
        input_bytes, criteria, stage, settled, artifact, plan, "accepted", read, write, run_reviewer)


def compare_and_transfer(args, origin, secret, actor, mcp, tools, main, child, left, right, read, write):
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
    comparison = actor.call("compare", query)["data"]
    external = mcp.call(tools["compare"]["mcpName"], query)["data"]
    rendered, physical = physical_office(args, origin, secret, "E2E-02", "S19", "compare", "Query", query)
    if (comparison != external or comparison != read("compare", main, left_point, compare_args, page_cursor)["data"]
            or comparison != rendered["data"] or rendered["page"]["nextCursor"] is not None
            or not physical.get("visibleQueryResult")):
        raise AssertionError("the advisor, independent MCP observer and native Office disagree at the two accepted cuts")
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
    before = read("organization.get", child)["data"]["entities"]
    target_before = read("organization.get", main)["data"]["entities"]
    receipt = write("result.transfer", main, {"source": {"scope": child, "readPoint": right_point},
        "artifactRef": selection["artifactRef"], "acceptanceRef": selection["acceptanceRef"],
        "criteriaRef": right["criteriaRef"], "targetParentId": None})
    moved = {k: receipt["resultRef"][k] for k in ("id","digest")}
    imported = read("artifact.get", main, arguments={"artifactRef": moved})["data"]["artifact"]
    if (moved["digest"] != right["artifactRef"]["digest"] or imported["producerWorkOrderId"] != selection["workOrderId"]
            or imported["acceptanceIds"] or read("organization.get", child)["data"]["entities"] != before):
        raise AssertionError("transfer rewrote source history, content or producer provenance")
    after = read("organization.get", main)["data"]["entities"]
    if {e["id"]:e for e in after if e["id"] != moved["id"]} != {e["id"]:e for e in target_before}:
        raise AssertionError("import changed objects outside the selected target artifact")
    return {"left":left, "right":right, "comparison":comparison, "comparisonSha256":hashlib.sha256(canonical(comparison)).hexdigest(),
            "ownerTransfer":receipt, "transferredArtifact":imported, "ownerView":visual}
