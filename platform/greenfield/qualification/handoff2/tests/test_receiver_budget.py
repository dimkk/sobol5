"""Fresh owner funding and the original frozen resume surface must stay separate."""
import json
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from effect_scenario import allocate_receiver_budget, receiver_command
from transfer_surface import product_command


class ReceiverBudget(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(verified=[])
        self.seed = {"branchId":"opening"}
        self.target = {"branchId":"restored"}
        self.funding = {"budgetId":"fresh", "budgetRevision":4}

    def read(self, op, scope):
        if op == "organization.get":
            return {"readPoint":{"branchRevision":7 if scope == self.seed else 9}}
        self.assertEqual(op, "branches.list")
        return {"data":{"items":[{"id":scope["branchId"], "policyRevision":12,
                                  "activationGeneration":int(scope == self.target)}]}}

    def allocate(self):
        return allocate_receiver_budget(self.args,"local","not-logged",self.seed,self.target,self.read,self.funding)

    @patch("rendezvous.owner_rpc")
    def test_imported_root_uses_one_receiver_owner_request_after_activation(self, rpc):
        rpc.return_value = {"status":"succeeded","operationId":"allocation"}
        self.assertEqual(self.allocate(), rpc.return_value)
        rpc.assert_called_once()
        actor, origin, _, kind, op, request = rpc.call_args.args
        self.assertIs(actor,self.args)
        self.assertEqual((origin,kind,op),("local","Command","budget.allocate"))
        self.assertEqual(request["scope"],self.seed)
        self.assertEqual(request["expected"],{"policyRevision":12,"branchRevision":7,"activationGeneration":0})
        self.assertEqual(request["args"],{
            "sourceScope":self.seed,"sourceBudgetId":"fresh","sourceBudgetRevision":4,
            "targetScope":self.target,"targetExpected":{"policyRevision":12,"branchRevision":9,"activationGeneration":1},
            "amount":{"money":{"currency":"XTS","minorUnits":20000},"tokens":20000,"wallTimeMs":None}})
        self.assertEqual(self.args.verified,[])

    @patch("rendezvous.owner_rpc")
    def test_refusal_exposes_only_step_and_public_code_and_never_retries(self, rpc):
        rpc.return_value = {"status":"rejected","error":{"code":"SCOPE_MISMATCH","detail":"not-logged"}}
        with self.assertRaisesRegex(AssertionError,"S19 budget.allocate failed: SCOPE_MISMATCH"):
            self.allocate()
        rpc.assert_called_once()
        self.assertEqual(self.args.verified,[{"phase":"receiver-command-refused","at":"S19",
                                               "requestedOperation":"budget.allocate","errorCode":"SCOPE_MISMATCH"}])

    def test_grant_refusal_identifies_pre_activation_stage(self):
        error=HTTPError("not-logged",409,"not-logged",None,None)
        error.sobol_operation="control.grant"
        with self.assertRaises(AssertionError):
            receiver_command(self.args,"S18","decision.record",Mock(side_effect=error))
        self.assertEqual(self.args.verified,[{"phase":"receiver-command-refused","at":"S18","httpStatus":409,
                        "operation":"control.grant","requestedOperation":"decision.record","errorCode":None}])

    def test_resume_uses_frozen_variant_without_owner_substitution(self):
        for variant in ["api","mcp","office"]:
            with self.subTest(variant=variant):
                surface, fallback = Mock(), Mock()
                surface.variant=variant
                surface.observations=[{}]
                surface.invoke.return_value={"status":"accepted","requestId":"resume"}
                receipt, _ = receiver_command(self.args,"S20","scope.resume",
                    lambda:product_command(surface,"S20","scope.resume",self.target,{},lambda:{},fallback))
                self.assertEqual(receipt["status"],"accepted")
                surface.invoke.assert_called_once()
                self.assertEqual(surface.invoke.call_args.args[:2],("S20","scope.resume"))
                fallback.assert_not_called()

    def test_invalid_or_unexpected_codes_cannot_reach_the_public_receipt(self):
        for value in ("not-logged", "SENSITIVE_TEST", None):
            call=Mock(return_value=({"status":"rejected","error":{"code":value}},{}))
            with self.assertRaises(AssertionError):
                receiver_command(self.args,"S20","scope.resume",call)
            self.assertIsNone(self.args.verified[-1]["errorCode"])
            call.assert_called_once()
        self.assertNotIn("SENSITIVE_TEST",json.dumps(self.args.verified))

    def test_surface_error_preserves_public_code_and_rejects_repeated_submission(self):
        call=Mock(side_effect=AssertionError("mcp scope.resume expected None, observed 'MODEL_NOT_ALLOWED'"))
        with self.assertRaisesRegex(AssertionError,"MODEL_NOT_ALLOWED"):
            receiver_command(self.args,"S20","scope.resume",call)
        call.assert_called_once()
        self.assertEqual(self.args.verified[-1]["errorCode"],"MODEL_NOT_ALLOWED")
