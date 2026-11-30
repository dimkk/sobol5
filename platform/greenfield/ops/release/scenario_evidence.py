"""Verify signed installed E2E observations against the original three Handoff scenarios."""
import hashlib
import json


DEFINITIONS = {
    "E2E-01": "278db5fcfc8a687fa48bafd312a5366b550dae93f9a54a86e63a30749359edf7",
    "E2E-02": "6457b72e566020b640bcc9c7f60c422e0b3dfeed5b8d8b1878ffed2d4b2ec9b6",
    "E2E-03": "654748dd3da4306fded749209743b8e99f361572fb655b110e689481de991864",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def assertion_id(assertion):
    raw = json.dumps(assertion, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def trace_evidence(record, load, verify):
    """Load hash-pinned JSON objects and verify the transitive native evidence bytes."""
    criterion = record["criterion"]
    definition = DEFINITIONS[criterion]
    require(record.get("scenario") == definition, "missing or changed frozen E2E scenario")
    scenario = load(definition)
    variants = record.get("variants")
    require(isinstance(variants, dict) and all(isinstance(ref, str) for ref in variants.values())
            and set(variants) == set(scenario["surfaces"])
            and len(set(variants.values())) == len(variants), "missing independent E2E variant")
    resources, installations = set(), set()
    steps_seen = assertions_seen = 0
    for variant, ref in variants.items():
        run = load(ref)
        require(isinstance(run, dict) and run.get("format") == "sobol.h2-scenario-run.v1"
                and run.get("subject") == record["subject"] and run.get("scenario") == definition
                and run.get("seed") == scenario["seed"] and run.get("variant") == variant,
                "E2E run identity differs")
        installation = run.get("installation")
        require(isinstance(installation, str) and installation not in installations,
                "each E2E variant requires its own installation evidence")
        resources.add(installation)
        installations.add(installation)
        steps = run.get("steps")
        require(isinstance(steps, list) and len(steps) == len(scenario["steps"]),
                "E2E run is missing required steps")
        for expected, observed in zip(scenario["steps"], steps):
            surface = variant if expected["surface"] == "variant" else expected["surface"]
            require(isinstance(observed, dict) and observed.get("id") == expected["id"] and observed.get("operation") == expected["operation"]
                    and observed.get("surface") == surface, "E2E step order, operation or surface differs")
            require(isinstance(observed.get("result"), str), "missing E2E operation result")
            resources.add(observed["result"])
            if surface == "mcp_native":
                require(isinstance(observed.get("nativeBinding"), str), "missing native MCP binding evidence")
                resources.add(observed["nativeBinding"])
            expected_checks = [assertion_id(item) for item in expected["assertions"]]
            checks = observed.get("checks")
            require(isinstance(checks, list) and all(isinstance(check, dict) for check in checks)
                    and [check.get("assertion") for check in checks] == expected_checks,
                    "E2E step lacks its frozen assertions")
            for check in checks:
                require(check.get("passed") is True and isinstance(check.get("evidence"), str),
                        "E2E predicate failed or lacks observed output")
                resources.add(check["evidence"])
            steps_seen += 1
            assertions_seen += len(checks)
    require(record["counts"]["executed"] >= steps_seen and record["counts"]["assertions"] >= assertions_seen,
            "E2E counts omit required steps or predicates")
    for ref in resources:
        verify(ref)
