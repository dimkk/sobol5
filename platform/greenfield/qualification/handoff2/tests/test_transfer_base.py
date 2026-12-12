"""A signed result must be transferred to the original, observed workspace cut."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from execution_scenario import freeze_transfer_base
from native_mcp import ProtocolFailure


class TransferBaseTests(unittest.TestCase):
    def setUp(self):
        self.scope = {"organizationId": "test", "branchId": "source", "rootId": None, "extent": "subtree"}
        self.expected = {"branchRevision": 15, "policyRevision": 3, "activationGeneration": 2}
        self.stage = {**self.expected, "scope": {**self.scope, "rootId": "producer"},
                      "workOrderId": "producer", "commitSeq": 23}
        self.mcp = Mock()
        self.mcp.call.side_effect = self.issue

    def issue(self, name, request):
        return {"status": "succeeded", "requestId": request["requestId"], "commitSeq": 24,
                "branchRevision": 15, "resultRef": {"kind": "checkpoint", "scope": self.scope,
                    "id": "point", "digest": "sha256:" + "1" * 64}}

    def capture(self):
        return freeze_transfer_base(self.mcp, lambda op: "sobol_" + op.replace(".", "_"), self.scope, self.stage)

    def test_exact_input_cut_and_stable_receipt(self):
        proof = self.capture()
        first, replay = self.mcp.call.call_args_list
        self.assertEqual(first, replay)
        name, request = first.args
        self.assertEqual(name, "sobol_checkpoint_create")
        self.assertEqual(request, proof["request"])
        self.assertEqual(request["expected"], self.expected)
        self.assertEqual(request["scope"], self.scope)
        self.assertEqual(request["args"]["fromReadPoint"], {"mode": "at", "branchId": "source", "commitSeq": 23})
        self.assertEqual(request["args"]["continuation"], "portable")
        self.assertIs(request["args"]["closureRequired"], True)
        self.assertEqual(proof["receipt"], self.issue(name, request))

    def test_different_branch_never_issues_a_checkpoint(self):
        self.stage["scope"]["branchId"] = "foreign"
        with self.assertRaises(AssertionError):
            self.capture()
        self.mcp.call.assert_not_called()

    def test_no_fallback_to_a_later_cut(self):
        self.mcp.call.side_effect = ProtocolFailure("CHECKPOINT_INCOMPLETE")
        with self.assertRaises(ProtocolFailure):
            self.capture()
        self.mcp.call.assert_called_once()

    def test_unstable_checkpoint_is_not_used_for_transfer(self):
        def replay(name, request):
            receipt = self.issue(name, request)
            receipt["resultRef"]["id"] = str(self.mcp.call.call_count)
            return receipt
        self.mcp.call.side_effect = replay
        with self.assertRaises(AssertionError):
            self.capture()
