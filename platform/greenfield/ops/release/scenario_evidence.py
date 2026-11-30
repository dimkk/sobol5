"""Verify signed installed E2E observations against the original three Handoff scenarios."""
import hashlib
import json
import re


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


SCHEMAS = {
    "E2E-01": ("sobol.h2.installed-repair.v1", "standalone"),
    "E2E-02": ("sobol.h2.installed-experiment.v1", "experiment"),
    "E2E-03": ("sobol.h2.installed-probe.v1", "donor"),
}


def sha256(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def installation_world(raw, criterion, variant, role, definition, runtime, generation):
    """Read the actual successful installed.py receipt, with its native world identity."""
    require(isinstance(raw, dict) and raw.get("schema") == SCHEMAS[criterion][0]
            and raw.get("generation") == generation and raw.get("runtimeSha256") == runtime,
            "wrong original installed receipt, runtime or generation")
    rows = raw.get("verified")
    require(isinstance(rows, list), "installed receipt lacks its primary observations")
    worlds = [r for r in rows if isinstance(r, dict) and r.get("schema") == "sobol.h2.scenario-variant-world.v1"
              and r.get("scenarioId") == criterion and r.get("role") == role]
    require(len(worlds) == 1, "missing or duplicate original installation world")
    world = worlds[0]
    require(world.get("phase") == "scenario-variant-world" and world.get("variant") == variant
            and world.get("runtimeSha256") == runtime and world.get("generation") == generation
            and world.get("fixtureSha256") == definition and sha256(world.get("installationSha256"))
            and sha256(world.get("bootSha256")), "own installation world, fixture or physical identity differs")
    machine = {k:world[k] for k in ("bootSha256", "installationSha256")}
    if criterion == "E2E-01":
        end = raw.get("terminal", {})
        require(raw.get("variant") == variant and end.get("schema") == "sobol.h2.repair-world.v1"
                and end.get("scenarioId") == criterion and end.get("variant") == variant
                and end.get("worldSha256") == assertion_id(world), "different original terminal repair world")
        clean = [r for r in rows if isinstance(r, dict) and r.get("phase") == "E2E-01.S01"]
        counts = {"branches","grants","commits","nativeOrders","activations","charges","modelAttempts","providerRequests"}
        require(len(clean) == 1 and clean[0].get("format") == "sobol.h2.clean-install.v1"
                and all(clean[0].get(k) == v for k,v in machine.items()) and clean[0].get("runtimeSha256") == runtime
                and clean[0].get("generationSha256") == generation and clean[0].get("databaseAbsentBeforeInstall") is True
                and isinstance(clean[0].get("initialCounts"),dict) and set(clean[0]["initialCounts"]) == counts
                and all(type(n) is int and n == 0 for n in clean[0]["initialCounts"].values()),
                "repair did not start from a distinct empty installation")
    elif criterion == "E2E-02":
        final = [r for r in rows if isinstance(r, dict) and r.get("phase") == "physical-scoped-advisor-experiment"]
        require(len(final) == 1 and final[0].get("seed") == 8017 and final[0].get("acceptedBranchResults"),
                "original experiment lacks its independent completed branch results")
    return machine


def exchange(donor, receiver, source, target):
    exported = donor.get("hostExport", {})
    require(isinstance(exported,dict) and exported.get("phase") == "source-export-survived-sigkill"
            and receiver.get("scope") == "installed-distinct-host-paused-restore"
            and receiver.get("producer") == source and receiver.get("receiver") == target
            and all(sha256(exported.get(k)) and receiver.get(k) == exported[k] for k in ("bundleSha256","semanticSha256")),
            "donor and receiver do not identify the same actual transfer")
    require(source["installationSha256"] != target["installationSha256"] and source["bootSha256"] != target["bootSha256"],
            "cross-machine transfer needs a different receiving installation and kernel boot")


def trace_evidence(record, load, verify, *, source, generation, load_receipt):
    """Load hash-pinned JSON objects and verify the transitive native evidence bytes."""
    criterion = record["criterion"]
    definition = DEFINITIONS[criterion]
    require(record.get("scenario") == definition, "missing or changed frozen E2E scenario")
    scenario = load(definition)
    variants = record.get("variants")
    require(isinstance(variants, dict) and all(isinstance(ref, str) for ref in variants.values())
            and set(variants) == set(scenario["surfaces"])
            and len(set(variants.values())) == len(variants), "missing independent E2E variant")
    require(isinstance(source,str) and re.fullmatch(r"[a-f0-9]{40}",source) and sha256(generation),
            "invalid frozen source or generation")
    resources, installations = set(), set()
    steps_seen = assertions_seen = 0
    for variant, ref in variants.items():
        run = load(ref)
        require(isinstance(run, dict) and run.get("format") == "sobol.h2-scenario-run.v1"
                and run.get("subject") == record["subject"] and run.get("scenario") == definition
                and run.get("seed") == scenario["seed"] and run.get("variant") == variant and run.get("source") == source,
                "E2E run identity differs")
        roles = [("installation", SCHEMAS[criterion][1])]
        if criterion == "E2E-03":
            roles.append(("receiverInstallation", "receiver"))
        hosts = []
        receipts = []
        for field, role in roles:
            original = run.get(field)
            require(sha256(original), "missing original " + field + " receipt")
            raw = load_receipt(original)
            machine = installation_world(raw, criterion, variant, role, definition, record["runtimeSha256"], generation)
            require(machine["installationSha256"] not in installations, "each E2E variant requires its own installation")
            installations.add(machine["installationSha256"])
            receipts.append(raw)
            hosts.append(machine)
        if criterion == "E2E-03":
            exchange(*receipts, *hosts)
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
