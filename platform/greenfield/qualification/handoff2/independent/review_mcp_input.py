"""Recompute MC-27 from the original installed service journal and the frozen input schemas."""
import argparse
import copy
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

# Initialize the frozen release helper path before loading the shared read predicates.
from review_mcp import HERE, evaluate, read_journal, read_pinned, require

from review_mcp_reads import ORG, TOOL, actions, answered, args, query, refused, same
from review_mcp_routes import Checks


def errors(validator, value):
    """Preserve both the failing union and each alternative's actual path and rule."""
    def walk(error):
        yield (error.json_path, error.validator, json.dumps(error.validator_value, sort_keys=True))
        for child in error.context:
            yield from walk(child)
    return {entry for error in validator.iter_errors(value) for entry in walk(error)}


def verify(rows, qualification):
    checks = Checks()
    catalog = json.loads((qualification / "contracts/mcp-tools.v1.json").read_bytes())["tools"]
    validators = {tool["name"]: Draft202012Validator(tool["inputSchema"], format_checker=FormatChecker()) for tool in catalog}
    checks.check(actions(rows) == [TOOL] * 9, "incomplete installed input-validation journal")
    branches, state, preflight, extra, text, fractional, overflow, mismatch, closing = rows
    scope = args(state, ORG)["scope"]
    live = query(scope)
    for row in (state, preflight, closing):
        checks.check(args(row, ORG) == live and validators[ORG].is_valid(live) and
                     answered(row)["data"]["organizationId"] == scope["organizationId"] and
                     answered(row)["readPoint"]["branchId"] == scope["branchId"],
                     "missing original authorized positive control")
    checks.check(same(answered(state), answered(preflight)) and same(answered(state), answered(closing)),
                 "successful native read changed across the rejected requests")
    checks.check(args(branches, "sobol_branches_list") == live and
                 answered(branches)["readPoint"]["branchId"] == scope["branchId"], "invalid revision preflight")
    branch = [item for item in answered(branches)["data"]["items"] if item["id"] == scope["branchId"]]
    checks.check(len(branch) == 1, "ambiguous branch revision")
    expected = {"branchRevision": answered(state)["readPoint"]["branchRevision"],
                "policyRevision": branch[0]["policyRevision"], "activationGeneration": branch[0]["activationGeneration"]}

    bad = args(extra, ORG)
    checks.check(set(bad) - set(live) == {"extra"} and {k: bad[k] for k in live} == live and
                 errors(validators[ORG], bad) == {("$", "additionalProperties", "false")} and
                 refused(extra, "INVALID_ARGUMENT", -32602), "extra property did not cause closed-schema rejection")

    command = args(text, "sobol_work_order_create")
    work_validator = validators["sobol_work_order_create"]
    reasons = errors(work_validator, command)
    checks.check(command["scope"] == scope and command["expected"] == expected and
                 len(command["args"]["description"]) == 4097 and reasons == {("$.args.description", "maxLength", "4096")} and
                 refused(text, "INVALID_ARGUMENT", -32602), "long text was not refused at its declared boundary")

    budget_validator = validators["sobol_budget_allocate"]
    commands = []
    for row, rule, constraint in ((fractional, "type", '"integer"'), (overflow, "maximum", "9007199254740991")):
        budget = args(row, "sobol_budget_allocate")
        commands.append(budget)
        issues = errors(budget_validator, budget)
        path = "$.args.amount.money.minorUnits"
        money = budget["args"]["amount"]["money"]
        corrected = copy.deepcopy(budget)
        corrected["args"]["amount"]["money"]["minorUnits"] = 1
        checks.check(budget["scope"] == budget["args"]["sourceScope"] == scope and budget["expected"] == expected and
                     budget["args"]["targetExpected"] == expected and budget["args"]["targetScope"]["branchId"] != scope["branchId"] and
                     (path, rule, constraint) in issues and budget_validator.is_valid(corrected) and
                     refused(row, "INVALID_ARGUMENT", -32602), "numeric refusal had a different cause or authority scope")
        if rule == "type":
            checks.check(type(money["minorUnits"]) is float and money["minorUnits"] == 0.5, "fractional money case absent")
        else:
            checks.check(type(money["minorUnits"]) is int and money["minorUnits"] == 2**53, "unsafe integer case absent")
    first, second = copy.deepcopy(commands)
    checks.check(first.pop("requestId") != second.pop("requestId"), "different amount shared a request identity")
    del first["args"]["amount"]["money"]["minorUnits"], second["args"]["amount"]["money"]["minorUnits"]
    checks.check(same(first, second), "numeric tests differed in other arguments")
    historical = args(mismatch, ORG)
    point = historical["readPoint"]
    checks.check(historical == query(scope, point) and validators[ORG].is_valid(historical) and
                 point["mode"] == "at" and point["branchId"] == first["args"]["targetScope"]["branchId"] and
                 type(point["commitSeq"]) is int and 0 < point["commitSeq"] <= answered(state)["readPoint"]["commitSeq"] and
                 refused(mismatch, "READ_POINT_MISMATCH", -32602), "wrong-cut control did not reach domain validation")
    return checks.count


def controls(directory, index_digest):
    # This route performs offline substitutions on copied observations only.
    index = json.loads(read_pinned(directory / "index.json", index_digest))
    case = "MC-27"
    entry = index["cases"][case]
    if entry["status"] != "PASS":
        require(entry["status"] in {"NOT_RUN", "PARTIAL", "FAIL"}, "unexpected installed verdict")
        print(case, entry["status"], "no complete positive observation to mutate")
        return
    _, rows = read_journal(case, entry, directory)
    count = evaluate(case, rows, HERE.parent)
    controls = [
        ((3,"error","message"), "MCP -32602: READ_POINT_MISMATCH"),
        ((4,"error","type"), "OtherFailure"),
        ((5,"request","arguments","args","amount","money","minorUnits"), 1),
        ((6,"request","arguments","args","amount","money","minorUnits"), 2),
        ((7,"error","message"), "MCP -32602: INVALID_ARGUMENT"),
        ((7,"request","arguments","readPoint","branchId"), args(rows[1], ORG)["scope"]["branchId"]),
        ((8,"response","readPoint","branchRevision"), -1),
    ]
    for path, replacement in controls:
        changed = copy.deepcopy(rows)
        target = changed
        for key in path[:-1]:
            target = target[key]
        require(target[path[-1]] != replacement, "unchanged control")
        target[path[-1]] = replacement
        try:
            evaluate(case, changed, HERE.parent)
        except ValueError:
            continue
        raise AssertionError(f"reviewer accepted a changed observation at {path!r}")
    print(case, count, "assertions,", len(controls), "changed copies refused")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("index_sha256")
    options = parser.parse_args()
    controls(options.directory, options.index_sha256)
