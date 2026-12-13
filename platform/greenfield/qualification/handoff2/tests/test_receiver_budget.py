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

    def test_receiver_s18_owner_approves_one_input_then_only_mcp_records_it(self):
        import hashlib
        import os
        import sqlite3
        import tempfile
        from handoff_host import canonical
        from transfer_surface import connect
        session="synthetic-mcp"
        actor="session:"+hashlib.sha256(canonical(session)).hexdigest()
        self.args.runtime_sha256="a"*64
        self.args.generation=1
        self.args.scenario_variant="mcp"
        catalog=json.loads((Path(__file__).resolve().parents[1]/"contracts/mcp-tool-catalog.v1.json").read_bytes())
        order=[]
        def approve(origin,owner,http,cmd):
            self.assertEqual(cmd["op"],"control.approveEffectDecision")
            self.assertEqual(cmd["targetSessionId"],session)
            payload=cmd["input"]
            order.append(("approve",payload))
            digest="sha256:"+hashlib.sha256(canonical({"operation":"decision.record",
                "schemaVersion":"sobol.office-mcp.v1",**payload})).hexdigest()
            return dict(request=payload["requestId"],recipient=actor,digest=digest,operation=None,revoked=0,live=1)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,SOBOL_E2E03_SURFACE="mcp"), \
             patch("scenario_surface.machine",return_value={}), patch("office_mcp_scenario.administrative_token"), \
             patch("office_mcp_scenario.owner_command",side_effect=approve) as owner, \
             patch("office_mcp_scenario.change_grant") as grant, patch("rendezvous.owner_rpc") as substitute:
            root=Path(directory)
            dbpath=root/"t3/userdata/statev2.sqlite"
            dbpath.parent.mkdir(parents=True)
            def invoke(method,cmd):
                self.assertEqual((method,cmd["name"]),("tools/call","sobol_decision_record"))
                payload=cmd["arguments"]
                self.assertEqual(order,[("approve",payload)])
                order.append(("mcp",payload))
                digest="sha256:"+hashlib.sha256(canonical({"operation":"decision.record",
                    "schemaVersion":"sobol.office-mcp.v1",**payload})).hexdigest()
                result=dict(requestId=payload["requestId"],operationId="op",commitSeq=7,status="succeeded",
                            intentDigest=digest,audit={"channel":"mcp","actorRef":actor})
                db=sqlite3.connect(dbpath)
                try:
                    db.execute("CREATE TABLE sobol_control_commits(seq,request,operation_id,operation,receipt)")
                    db.execute("INSERT INTO sobol_control_commits VALUES(?,?,?,?,?)",
                               (7,payload["requestId"],"op","decision.record",json.dumps(result)))
                    db.commit()
                finally:
                    db.close()
                return {"structuredContent":result}
            mcp=Mock()
            mcp.post.side_effect=invoke
            surface=connect(self.args,"http://127.0.0.1","fixture",root,mcp,session,
                            catalog["operations"],role="receiver")
            fallback=Mock()
            receipt,payload=product_command(surface,"S18","decision.record",self.target,
                {"decision":"approved"},lambda:{"policyRevision":4},fallback)
            self.assertEqual(surface.observations[-1]["durableReceipt"],receipt)
            self.assertEqual(order,[("approve",payload),("mcp",payload)])
            self.assertEqual(receipt["audit"]["actorRef"],actor)
            self.assertEqual(owner.call_count,1)
            owner.return_value={}
            owner.side_effect=HTTPError("private",409,"private",None,None)
            with self.assertRaises(HTTPError):
                product_command(surface,"S18","decision.record",self.target,{},lambda:{},fallback)
            mcp.post.assert_called_once()
            grant.assert_not_called()
            substitute.assert_not_called()
            fallback.assert_not_called()
