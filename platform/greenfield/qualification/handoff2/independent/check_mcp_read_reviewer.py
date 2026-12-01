#!/usr/bin/env python3
"""Replay genuine installed journals unsigned, then require rejection of changed copies."""
import argparse
import copy
import json
from pathlib import Path

from review_mcp import GROUPS, evaluate, inspect_case, read_journal, read_pinned, require

HERE = Path(__file__).resolve().parents[1]
# Preserve the expected error as unrelated text so substring matching cannot pass this control.
WRONG_CODE = "sobol_organization_get rejected a valid qualification call: " + repr([
    {"type": "text", "text": json.dumps({"schemaVersion": "sobol.office-mcp.v1",
     "error": {"code": "OTHER", "detail": "HISTORY_TIME_UNAVAILABLE / CURSOR_EXPIRED"}})}
])
CHANGES = {
    "MC-12": (
        ((0, "response", "physicalRequests"), 0),
        ((-1, "physicalModelRequests"), 2),
        ((-1, "physicalRequestDigests"), []),
        ((-1, "tables", "sobol_org_events", "rowDigests", 0), "0" * 64),
        ((-1, "tables", "sobol_tool_reservations", "rows"), -1),
        ((-1, "tables", "orchestration_v2_effect_outbox", "rows"), -1),
        ((5, "request", "arguments", "readPoint", "mode"), "live"),
        ((4, "response", "data"), {}),
        ((-2, "response", "data"), {}),
    ),
    "MC-13": (
        ((2, "request", "entity", "parent"), None),
        ((2, "response", "at"), 1),
        ((4, "response", "value", "coverage", "gaps"), []),
        ((7, "response", "data", "events", 0, "sourceOccurredAt"), "2026-01-01T00:00:00Z"),
        ((7, "response", "data", "events", 0, "type"), "organization.changed"),
        ((8, "error", "message"), WRONG_CODE),
        ((8, "request", "arguments", "readPoint", "recordedAt"), "2001-01-01T00:00:00Z"),
        ((9, "response", "data"), {}),
    ),
    "MC-14": (
        ((4, "response", "status"), "rejected"),
        ((5, "request", "arguments", "page", "cursor"), "substituted"),
        ((5, "response", "data", "entities"), []),
        ((5, "response", "readPoint", "commitSeq"), -1),
        ((-11, "error", "message"), WRONG_CODE),
        ((-10, "request", "arguments", "args"), {}),
        ((-9, "request", "arguments", "scope", "rootId"), "another-root"),
        ((-8, "request", "arguments", "page", "limit"), 1),
        ((-7, "request", "uri"), "sobol://v1/state/other"),
        ((-5, "response", "data"), {}),
        ((-3, "seconds"), 1),
        ((-2, "request", "arguments", "page", "cursor"), "not-a-receiver-cursor"),
        ((-1, "response", "page", "nextCursor"), None),
    ),
    "MC-18": (
        ((0, "response", "capabilities", "resources", "subscribe"), True),
        ((1, "request", "uri"), "sobol://v1/other/resource"),
        ((1, "error", "message"), "MCP -32602: UNSUPPORTED_CAPABILITY"),
        ((2, "push"), "PASS"),
        ((2, "pollRequests"), 1),
    ),
}


def changed_copies(case, rows):
    for path, replacement in CHANGES[case]:
        changed = copy.deepcopy(rows)
        target = changed
        for key in path[:-1]:
            target = target[key]
        require(target[path[-1]] != replacement, "negative test would leave the observation unchanged")
        target[path[-1]] = replacement
        try:
            evaluate(case, changed, HERE)
        except ValueError:
            continue
        raise ValueError(f"{case} accepted a substitution at {path!r}")


def check(directory, index_digest):
    index = json.loads(read_pinned(directory / "index.json", index_digest))
    require(index["schema"] == "sobol.installed-mcp-cases.v1", "unexpected receiver format")
    require(set(CHANGES) == set(GROUPS["read"]), "unexercised review case")
    for case in GROUPS["read"]:
        original = index["cases"][case]
        state = original["status"]
        require(state in {"PASS", "FAIL", "PARTIAL", "NOT_RUN"}, "unknown installed case outcome")
        if state != "PASS":
            print(case, state, "no complete positive observation to mutate")
            continue
        raw, rows = read_journal(case, original, directory)
        count = evaluate(case, rows, HERE)
        for label, expected in (("PARTIAL", "not_run"), ("FAIL", "fail"), ("NOT_RUN", "not_run")):
            verdict, executed, assertions, evidence = inspect_case(case, {**original, "status": label}, directory, HERE)
            require(verdict == expected and assertions == 0 and
                    (executed, evidence) == ((0, None) if label == "NOT_RUN" else (len(rows), raw)),
                    "nonpassing receiver outcome credited or its available journal dropped")
        changed_copies(case, rows)
        print(case, count, "assertions,", len(CHANGES[case]), "changed copies rejected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("index_sha256")
    options = parser.parse_args()
    check(options.directory, options.index_sha256)
