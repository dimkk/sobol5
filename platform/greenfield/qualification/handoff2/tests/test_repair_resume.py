"""The guardian is needed through native admission. Terminal proof is a separate step."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import repair_resume_witness as witness
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "independent"))
from repair_parity_world import live_repair_admission


class ResumeAdmissionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.database=Path(tmp.name)/"statev2.sqlite"
        self.db=sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE sobol_control_activations(id,status,generation,branch,org,root,extent,principal);
            CREATE TABLE sobol_control_activation_receipts(operation,seq,receipt);
            CREATE TABLE sobol_control_native_orders(thread,previous_thread,repair_marker,order_id,order_key,run,attempt,native_session,
                                                       tree_oid,sealed_tree,activation,prepared,submitted,settled,usage_problem);
            CREATE TABLE orchestration_v2_projection_runs(run_id,thread_id,status);
            CREATE TABLE orchestration_v2_projection_run_attempts(attempt_id,run_id,thread_id,status);
            CREATE TABLE sobol_control_native_physical(attempt,turn_attempt,work_order_id,session_id,generation,kind,body_digest);
            CREATE TABLE sobol_control_charges(attempt,hold,settlement);
            CREATE TABLE sobol_control_native_prices(attempt,model_id,input_rate,output_rate);
            CREATE TABLE sobol_control_keeper_continuations(operation,attempt);
            INSERT INTO sobol_control_activations VALUES ('op','ready',2,'branch','org','root','self','native:guardian');
            INSERT INTO sobol_control_activation_receipts VALUES ('op',1,'{"error":null}');
            INSERT INTO sobol_control_native_orders(thread,order_id,sealed_tree,attempt,settled)
              VALUES ('base','order','sealed','prev-attempt',1);
            INSERT INTO sobol_control_native_orders(thread,previous_thread,repair_marker,order_id,order_key,tree_oid,activation,prepared,submitted,settled)
              VALUES ('repair','base','signed-rejection','order','root','sealed','op',1,1,0);
            INSERT INTO sobol_control_native_orders(thread,order_id,attempt,run) VALUES ('guardian','keeper-order','g-attempt','g-run');
            INSERT INTO sobol_control_native_physical VALUES ('physical','g-attempt','keeper-order','g-session',1,'primary','body');
            INSERT INTO sobol_control_charges VALUES ('physical','{"tokens":22}',NULL);
            INSERT INTO sobol_control_native_prices VALUES ('physical','instance:model',1,4);
            INSERT INTO sobol_control_keeper_continuations VALUES ('op','physical');
        """)
        self.prior={"thread":"base","attempt":"prev-attempt","sealed_tree":"sealed"}
        self.signed={"receipt":{"resultRef":{"id":"signed-rejection"}}}
        self.keeper={"threadId":"guardian"}
        self.progress={}

    def wait(self,deadline=0):
        return witness.await_repair_admission(self.database,"order","op",self.prior,self.signed,self.keeper,self.progress,deadline)

    def admit(self, *_):
        self.db.execute("UPDATE sobol_control_native_orders SET run='r',attempt='attempt',native_session='s' WHERE thread='repair'")
        self.db.execute("INSERT INTO orchestration_v2_projection_runs VALUES ('r','repair','running')")
        self.db.execute("INSERT INTO orchestration_v2_projection_run_attempts VALUES ('attempt','r','repair','running')")
        self.db.commit()

    def test_receipt_without_native_attempt_does_not_release_keeper(self):
        with self.assertRaises(TimeoutError):
            self.wait()
        snapshot=self.progress["whileKeeperLive"]
        self.assertIsNone(snapshot["jobs"][0]["attempt"])
        self.assertEqual(snapshot["keeperContinuation"][0]["attempt"],"physical")
        self.assertIsNone(snapshot["keeperContinuation"][0]["settlement"])

    def test_waits_until_own_grant_then_releases_before_child_settlement(self):
        with patch.object(witness.time,"sleep",side_effect=self.admit) as turn:
            child=self.wait(time.monotonic()+2)
        turn.assert_called_once()
        self.assertEqual((child["thread"],child["run"],child["attempt"],child["native_session"]),("repair","r","attempt","s"))
        self.assertEqual(child["settled"],0)

    def test_comparison_requires_the_original_live_claim_and_later_settlement(self):
        self.admit()
        self.wait()
        issue = {"operationId": "op", "resultRef": {"scope": {"branchId": "branch", "organizationId": "org"}}}
        phase = {"keeperWorkOrderId": "keeper-order", "producerWorkOrderId": "order",
                 "priorProducer": self.prior, "signedReturnId": "signed-rejection",
                 "settlement": {"runId": "g-run"}, "before": {"order": "root"}}
        self.progress.update(phase, keeperSettlement=phase["settlement"], acceptedOperationId="op", keeperBinding=self.keeper)
        with self.db:
            self.db.execute("UPDATE sobol_control_charges SET settlement='[7,1]' WHERE attempt='physical'")
        final = witness.resume_snapshot(self.database, "order", "op")
        job = dict(final["jobs"][0], original_tree="sealed")
        continuation = final["keeperContinuation"][0]
        args = (phase, issue, self.keeper, job, continuation)
        live_repair_admission(self.progress, *args)
        for edit in (lambda w: w["activation"].update(branch="other"),
                     lambda w: w["activation"].update(status="cancelled"),
                     lambda w: w["keeperContinuation"][0].update(settlement="[7,1]"),
                     lambda w: w["keeperContinuation"][0].update(attempt="another"),
                     lambda w: w["jobs"][0].update(run="another")):
            progress = json.loads(json.dumps(self.progress))
            edit(progress["whileKeeperLive"])
            with self.assertRaises(ValueError):
                live_repair_admission(progress, *args)

    def test_attempt_projection_from_another_thread_cannot_release_keeper(self):
        self.admit()
        with self.db:
            self.db.execute("UPDATE orchestration_v2_projection_run_attempts SET thread_id='foreign'")
        with self.assertRaises(TimeoutError):
            self.wait()

    def test_different_authority_return_tree_or_root_does_not_bind(self):
        self.admit()
        for edit in ("UPDATE sobol_control_activations SET root='foreign'",
                     "UPDATE sobol_control_activations SET principal='native:other'",
                     "UPDATE sobol_control_native_orders SET repair_marker='other' WHERE thread='repair'",
                     "UPDATE sobol_control_native_orders SET tree_oid='other' WHERE thread='repair'",
                     "UPDATE sobol_control_activations SET status='failed'"):
            with self.subTest(edit=edit):
                with self.db:
                    self.db.execute(edit)
                with self.assertRaises(AssertionError):
                    self.wait()
                with self.db:
                    self.db.execute("UPDATE sobol_control_activations SET root='root', principal='native:guardian',status='ready'")
                    self.db.execute("UPDATE sobol_control_native_orders SET tree_oid='sealed',repair_marker='signed-rejection',attempt='attempt' WHERE thread='repair'")


if __name__=="__main__":
    unittest.main()
