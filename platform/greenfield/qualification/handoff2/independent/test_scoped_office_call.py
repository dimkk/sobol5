"""Keep the original Office intent and actor checks on the installed Code Mode receiver."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from handoff_host import canonical
from scoped_office_call import applied_request, choose_scoped, failed_scoped_wire


class ConditionalIntentTest(unittest.TestCase):
    def setUp(self):
        self.scope = {"organizationId": "o", "branchId": "b", "rootId": "w", "extent": "self"}
        self.prior = {"branchRevision": 6, "policyRevision": 2, "activationGeneration": 3}
        self.request = {"requestId": "r", "scope": self.scope, "expected": self.prior,
                        "args": {"workOrderId": "w", "title": "Retain the received obligation"}}
        self.actual = {**self.request, "expected": {**self.prior, "branchRevision": 7}}
        self.operation = "workOrder.update"
        digest = hashlib.sha256(canonical({"schemaVersion": "sobol.office-mcp.v1",
                                          "operation": self.operation, **self.actual})).hexdigest()
        self.receipt = {"schemaVersion": "sobol.office-mcp.v1", "operationId": "operation", "requestId": "r", "status": "rejected",
                        "intentDigest": "sha256:" + digest, "audit": {"actorRef": "native:worker", "channel": "mcp", "causationRequestId": "r",
                        "operation": self.operation, "expected": self.actual["expected"]}}

    def test_whole_native_intent_and_original_replay(self):
        self.assertEqual(applied_request(self.operation, self.request, self.receipt, fresh=True, thread_id="worker"), self.actual)
        self.assertEqual(applied_request(self.operation, self.actual, self.receipt, fresh=False, thread_id="worker"), self.actual)
        with self.assertRaises(AssertionError):
            applied_request(self.operation, self.request, self.receipt, fresh=False, thread_id="worker")
        for thread in ("other-worker", ""):
            with self.subTest(thread=thread), self.assertRaises(AssertionError):
                applied_request(self.operation, self.request, self.receipt, fresh=True, thread_id=thread)
        for field in ("branchRevision", "policyRevision", "activationGeneration"):
            changed = deepcopy(self.receipt)
            changed["audit"]["expected"][field] += 1
            with self.subTest(field=field), self.assertRaises(AssertionError):
                applied_request(self.operation, self.request, changed, fresh=True, thread_id="worker")
        for updated in ({**self.request, "scope": {**self.scope, "rootId": "different"}},
                        {**self.request, "args": {"workOrderId": "other", "title": "changed"}}):
            with self.assertRaises(AssertionError):
                applied_request(self.operation, updated, self.receipt, fresh=True, thread_id="worker")

    def test_guard_branch_and_model_result(self):
        physical = {"tools": [{"function": {"name": "execute"}}]}
        tool = "sobol_work_order_update"
        self.assertEqual(choose_scoped(physical, self.operation, tool, self.request, True, self.scope)["name"], "execute")
        for field in ("organizationId", "branchId"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                choose_scoped(physical, self.operation, tool, self.request, True, {**self.scope, field: "outside"})
        with self.assertRaises(AssertionError):
            choose_scoped({}, self.operation, tool, self.request, True, self.scope)
        reported = json.dumps(self.receipt) + "\n\nFailed call: scoped fixture"
        self.assertEqual(failed_scoped_wire(reported, self.operation, "r"), self.receipt)
        self.assertIsNone(failed_scoped_wire(reported, self.operation, "other"))
        self.assertIsNone(failed_scoped_wire(reported, "scope.resume", "r"))
        self.assertIsNone(failed_scoped_wire(json.dumps(self.receipt), self.operation, "r"))


if __name__ == "__main__":
    unittest.main()
