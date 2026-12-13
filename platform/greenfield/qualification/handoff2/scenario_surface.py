"""Dispatch frozen owner operations through the installed surface selected for this world."""
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import urllib.parse
from contextlib import closing

from handoff_host import canonical, machine
from native_mcp import ProtocolFailure


def physical_office(args, origin, bootstrap, scenario_id, step_id, operation, kind, payload, expected_error=None):
    script = Path(__file__).with_name("scenario_office.mjs")
    public_input = {"scenarioId": scenario_id, "stepId": step_id, "operation": operation,
                    "kind": kind, "payload": payload, "expectedError": expected_error}
    driver = subprocess.run([args.kit.resolve() / "generation/bin/node", script,
            args.playwright_root, args.chromium], text=True, capture_output=True, timeout=65,
            input=json.dumps({**public_input, "origin": origin, "bootstrap": bootstrap}))
    if driver.returncode:
        diagnostic = next((s for s in driver.stderr.splitlines() if s.startswith("OFFICE_STAGE ")), "")
        raise AssertionError("physical Office failed at " + diagnostic.removeprefix("OFFICE_STAGE ")[:100])
    answer = json.loads(driver.stdout)
    return answer["result"], answer["physical"]


class ScenarioSurface:
    def __init__(self, args, origin, bootstrap, database, mcp, catalog_rows, owner_call, *,
                 grant_mcp=None, scenario_id=None, role="standalone"):
        self.args = args
        self.origin = origin
        self.bootstrap = bootstrap
        self.database = database
        self.mcp = mcp
        self.catalog = {row["operation"]: row for row in catalog_rows}
        self.owner_call = owner_call
        self.grant_mcp = grant_mcp
        self.variant = args.scenario_variant
        self.scenario_id = scenario_id or args.scenario_id
        if self.variant not in ("api", "mcp", "office") or self.scenario_id not in ("E2E-01", "E2E-02", "E2E-03"):
            raise ValueError("unknown frozen scenario or variant")
        if urllib.parse.urlsplit(origin).hostname != "127.0.0.1":
            raise ValueError("scenario dispatch requires the isolated local receiver")
        here = Path(__file__).parent
        directory = here / "fixtures/scenarios" if (here / "fixtures/scenarios").is_dir() else here
        files = list(directory.glob(self.scenario_id + "-*.json"))
        if len(files) != 1:
            raise ValueError("missing or ambiguous frozen scenario")
        scenario = json.loads(files[0].read_bytes())
        self.steps = {step["id"]: step for step in scenario["steps"] if step["surface"] == "variant"}
        if role not in ("standalone", "donor", "receiver", "experiment"):
            raise ValueError("unknown installation role")
        self.world = {"schema":"sobol.h2.scenario-variant-world.v1", "phase":"scenario-variant-world",
                      "scenarioId":self.scenario_id, "variant":self.variant, "role":role,
                      "runtimeSha256":args.runtime_sha256, "generation":args.generation,
                      "fixtureSha256":hashlib.sha256(files[0].read_bytes()).hexdigest(), **machine(origin)}
        self.world_digest = hashlib.sha256(canonical(self.world)).hexdigest()
        self.args.verified.append(self.world)
        self.observations = []

    def prepare(self, step_id, operation, scope):
        self.prepare_group(scope, [(step_id, operation)])

    def prepare_group(self, scope, steps):
        """Validate every step and request each capability once in a single scope."""
        permissions = set()
        for step_id, operation in steps:
            self._step(step_id, operation)
            permissions.add(self.catalog[operation]["neededPermission"])
        if self.variant == "mcp" and self.grant_mcp and scope is not None and permissions:
            self.grant_mcp(scope, sorted(permissions))

    def _step(self, step_id, operation):
        step = self.steps.get(step_id)
        permitted = (step or {}).get("operation") == operation
        if self.scenario_id == "E2E-01" and step_id == "S02" and operation == "capabilities.get":
            permitted = (step or {}).get("operation") == "authenticate.owner"
        # S06 materializes every frozen link as well as containment.
        if self.scenario_id == "E2E-01" and step_id == "S06" and operation == "dependency.change":
            permitted = (step or {}).get("operation") == "structure.change"
        if not permitted or operation not in self.catalog:
            raise ValueError("operation does not belong to the frozen owner variant step")

    def invoke(self, step_id, operation, payload, *, expected_error=None):
        self._step(step_id, operation)
        row = self.catalog[operation]
        kind = "Query" if row["kind"] == "query" else "Command"
        if expected_error and not re.fullmatch(r"[A-Z][A-Z0-9_]{2,63}", expected_error):
            raise ValueError("invalid expected Office fault code")
        physical = None
        if self.variant == "office":
            result, physical = physical_office(self.args, self.origin, self.bootstrap, self.scenario_id,
                                               step_id, operation, kind, payload, expected_error)
        elif self.variant == "mcp":
            # Inspect the real structured result even when the tool marks it as an error.
            try:
                reply = self.mcp.post("tools/call", {"name": row["mcpName"], "arguments": payload})
            except ProtocolFailure as exc:
                fault = re.fullmatch(r"MCP -?\d+: ([A-Z][A-Z0-9_]+)", str(exc))
                if not fault or fault.group(1) != expected_error:
                    raise
                result = {"error": {"code": fault.group(1)}, "errorSurface": "mcp-protocol"}
            else:
                result = reply.get("structuredContent")
                if not isinstance(result, dict):
                    raise AssertionError("installed MCP tool did not return its structured result")
        else:
            result = self.owner_call(kind, operation, payload)
        error = (result.get("error") or {}).get("code")
        if error != expected_error:
            raise AssertionError(f"{self.variant} {operation} expected {expected_error!r}, observed {error!r}")
        raw_input = payload
        if physical and physical.get("uiRequestId"):
            raw_input = {**payload,"requestId":physical["uiRequestId"]}
        observation = {"schema":"sobol.h2.scenario-variant-operation.v1", "phase":"frozen-owner-surface",
                       "scenarioId":self.scenario_id, "stepId":step_id, "worldSha256":self.world_digest,
                       "surface":self.variant, "coverage":"operation", "operation":operation,
                       "outcome":error or result.get("status","read"),
                       "requestSha256":hashlib.sha256(canonical(raw_input)).hexdigest(),
                       "responseSha256":hashlib.sha256(canonical(result)).hexdigest()}
        # Preserve the primary contract values alongside their digests. The
        # public operation has no transport cookie, credential or HTTP headers.
        observation["request"] = raw_input
        observation["response"] = result
        if physical is not None:
            observation["physical"] = physical
        if error:
            observation["observedError"] = error
        if result.get("requestId"):
            observation["requestId"] = result["requestId"]
            observation["commitSeq"] = result["commitSeq"]
            observation["auditChannel"] = result["audit"]["channel"]
            observation["actorRef"] = result["audit"]["actorRef"]
            with closing(sqlite3.connect(self.database.as_uri()+"?mode=ro",uri=True)) as reader:
                stored = reader.execute(
                    "SELECT receipt FROM sobol_control_commits WHERE seq=? AND request=? AND operation_id=? AND operation=?",
                    (result["commitSeq"], result["requestId"], result["operationId"], operation)).fetchall()
            if len(stored)!=1 or not stored[0][0]:
                raise AssertionError("the native writer has no unique durable receipt for the observed request")
            durable = json.loads(stored[0][0])
            if durable != result:
                raise AssertionError("the observed response differs from the independent durable writer receipt")
            observation["durableReceipt"] = durable
        self.observations.append(observation)
        self.args.verified.append(observation)
        return result
