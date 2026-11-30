"""Dispatch frozen owner operations through the installed surface selected for this world."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import urllib.parse

from handoff_host import canonical
from native_mcp import ProtocolFailure


class ScenarioSurface:
    def __init__(self, args, origin, bootstrap, database, mcp, catalog_rows, owner_call, *, grant_mcp=None, scenario_id=None):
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
        self.observations = []

    def prepare(self, step_id, operation, scope):
        """Provision a narrow receiver grant before constructing the expected revision."""
        self._step(step_id, operation)
        if self.variant == "mcp" and self.grant_mcp and scope is not None:
            self.grant_mcp(scope, [self.catalog[operation]["neededPermission"]])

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
            script = Path(__file__).with_name("scenario_office.mjs")
            public_input = {"scenarioId": self.scenario_id, "stepId": step_id, "operation": operation,
                            "kind": kind, "payload": payload, "expectedError": expected_error}
            driver = subprocess.run([self.args.kit.resolve() / "generation/bin/node", script,
                    self.args.playwright_root, self.args.chromium], text=True, capture_output=True, timeout=65,
                    input=json.dumps({**public_input, "origin": self.origin, "bootstrap": self.bootstrap}))
            if driver.returncode:
                diagnostic = next((s for s in driver.stderr.splitlines() if s.startswith("OFFICE_STAGE ")), "")
                raise AssertionError("physical Office failed at " + diagnostic.removeprefix("OFFICE_STAGE ")[:100])
            answer = json.loads(driver.stdout)
            physical = answer["physical"]
            result = answer["result"]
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
        observation = {"phase":"frozen-owner-surface", "scenarioId":self.scenario_id, "stepId":step_id,
                       "surface":self.variant, "coverage":"operation", "operation":operation,
                       "responseSha256":hashlib.sha256(canonical(result)).hexdigest()}
        if physical is not None:
            observation["physical"] = physical
        if error:
            observation["observedError"] = error
        if result.get("requestId"):
            observation["requestId"] = result["requestId"]
            observation["commitSeq"] = result["commitSeq"]
            observation["auditChannel"] = result["audit"]["channel"]
            observation["actorRef"] = result["audit"]["actorRef"]
        self.observations.append(observation)
        self.args.verified.append(observation)
        return result
