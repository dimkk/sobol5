import gzip
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

HANDOFF = Path(__file__).resolve().parents[1] / "qualification/handoff2"
sys.path.insert(0, str(HANDOFF))

from mcp_receiver_branches import qualify
from mcp_receiver_evidence import canonical, Evidence


class BranchProviderTest(unittest.TestCase):
    def observe(self, *, models, eligible, refusal=None):
        selection = "release-witness-provider/release-witness-model"
        model = "t3." + hashlib.sha256(canonical(["opencode", selection])).hexdigest()
        source = {"branchId": "branch"}
        calls = []

        def exchange(frame):
            self.assertEqual(frame, {"tag": "server.refreshProviders",
                                     "payload": {"instanceId": "opencode", "refreshModels": True}})
            calls.append("refresh")
            providers = [{"instanceId": instance, "models": [{"slug": slug} for slug in slugs]}
                         for instance, slugs in models]
            return {"_tag": "Success", "value": {"providers": providers, "ignored": "private-response-marker"}}

        def owner(record, operation, payload):
            self.assertEqual(payload["scope"], source)
            calls.append(operation)
            if operation == "capabilities.get":
                return {"data": {"allowedModelIds": [model] if eligible else []}}
            if operation == "organization.get":
                return {"readPoint": {"branchRevision": 3}}
            self.assertEqual(operation, "branches.list")
            return {"data": {"items": [{"id": "branch", "policyRevision": 5, "activationGeneration": 0}]}}

        def provision(*args):
            calls.append("grant")
            self.assertEqual(args[4:7], (source, 5, "control.grant"))
            self.assertIn("sobol:model:select:" + model, args[7])
            if refusal is None:
                return {"policyRevision": 6}
            raise HTTPError("http://127.0.0.1", 409, "private-response-marker", {}, io.BytesIO(refusal))

        def checked_client_call(name, payload):
            self.assertEqual(name, "sobol_capabilities_get")
            self.assertEqual(payload["scope"], source)
            calls.append("client-capabilities")
            return {"data": {"allowedModelIds": [], "availableOperations": ["scope.resume"]}}

        with tempfile.TemporaryDirectory() as work:
            args = SimpleNamespace(output=Path(work)/"observed", runtime_sha256="b"*64, generation="a"*64)
            evidence = Evidence(args)
            catalog = json.loads((HANDOFF/"contracts/mcp-tool-catalog.v1.json").read_bytes())
            with patch("mcp_receiver_branches.change_grant", side_effect=provision):
                qualify(evidence, owner, SimpleNamespace(http=None, call=checked_client_call), "session", "http://127.0.0.1", None, source,
                        {op["operation"]: op for op in catalog["operations"]}, None, SimpleNamespace(selection=selection),
                        None, {}, None, owner_rpc=exchange)
            entry = evidence.cases["MC-10"]
            self.assertEqual(entry["status"], "FAIL")
            self.assertEqual(evidence.cases["MC-09"], {"status": "NOT_RUN"})
            raw = gzip.decompress((args.output/entry["evidence"]).read_bytes())
            self.assertNotIn(b"private-response-marker", raw)
            self.assertNotIn("private-response-marker", entry["reason"])
            return calls, entry["reason"], json.loads(raw)

    def test_successful_grant_still_requires_independent_client_model_right(self):
        calls, reason, _ = self.observe(models=[("opencode", ["release-witness-provider/release-witness-model"])],
                                        eligible=True)
        self.assertEqual(calls, ["refresh", "capabilities.get", "organization.get", "branches.list", "grant", "client-capabilities"])
        self.assertEqual(reason, "source did not have positive control and model rights")

    def test_exact_refreshed_model_and_owner_eligibility_precede_grant(self):
        calls, reason, rows = self.observe(models=[("opencode", ["release-witness-provider/release-witness-model"])],
                                           eligible=True, refusal=b'{"error":"MODEL_NOT_ALLOWED"}')
        self.assertEqual(calls, ["refresh", "capabilities.get", "organization.get", "branches.list", "grant"])
        self.assertEqual(reason, "control.grant returned HTTP 409 (MODEL_NOT_ALLOWED)")
        rejection = next(r for r in rows if r["action"] == "native.owner-http.grant-rejected")
        self.assertEqual((rejection["httpStatus"], rejection["code"]), (409, "MODEL_NOT_ALLOWED"))

    def test_wrong_instance_other_slug_and_ambiguous_instances_stop_before_owner_or_grant(self):
        exact = "release-witness-provider/release-witness-model"
        for models in ([("other", [exact])], [("opencode", ["different"])],
                       [("opencode", [exact]), ("opencode", [])], [("opencode", [exact, exact])]):
            with self.subTest(models=models):
                calls, reason, _ = self.observe(models=models, eligible=True)
                self.assertEqual(calls, ["refresh"])
                self.assertIn("exact witness selection", reason)

    def test_registry_entry_without_owner_eligibility_stops_before_grant(self):
        calls, reason, _ = self.observe(models=[("opencode", ["release-witness-provider/release-witness-model"])],
                                        eligible=False)
        self.assertEqual(calls, ["refresh", "capabilities.get"])
        self.assertIn("cannot select", reason)

    def test_unrecognized_responses_never_enter_evidence(self):
        for body in (b'{"error":"private-response-marker"}', b'{"error":[]}', b'<html>private-response-marker',
                     b'{"error":"MODEL_NOT_ALLOWED","detail":"' + b'x'*1024 + b'"}'):
            with self.subTest(body=body[:24]):
                _, reason, _ = self.observe(models=[("opencode", ["release-witness-provider/release-witness-model"])],
                                            eligible=True, refusal=body)
                self.assertEqual(reason, "control.grant returned HTTP 409 (unrecognized)")


if __name__ == "__main__":
    unittest.main()
