"""Settlement and the matching workspace seal are separate commits."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from execution_scenario import observe_settlement


class SettledWorkspace(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(temp)/"office.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE sobol_control_native_orders(thread,run,attempt,native_session,provider_session,model,
                    settled,sealed_tree,activation,order_id);
            CREATE TABLE sobol_control_activations(id,generation);
            CREATE TABLE sobol_control_charges(attempt,settlement);
            CREATE TABLE orchestration_v2_projection_runs(run_id,thread_id,status);
            CREATE TABLE orchestration_v2_projection_run_attempts(run_id,attempt_id,status);
            INSERT INTO sobol_control_activations VALUES ('active',2);
            INSERT INTO sobol_control_native_orders VALUES
                ('t','r','a','s','p','model',1,NULL,'active','keeper'),
                ('other','r2','b','s2','p2','model',1,'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa','active','other');
            INSERT INTO sobol_control_charges VALUES ('a','[17,5]');
            INSERT INTO orchestration_v2_projection_runs VALUES ('r','t','completed');
            INSERT INTO orchestration_v2_projection_run_attempts VALUES ('r','a','completed');
        """)

    def test_waits_until_the_same_terminal_workspace_is_sealed(self):
        def commit_seal(_):
            with self.db:
                self.db.execute("UPDATE sobol_control_native_orders SET sealed_tree=? WHERE thread='t'",("0"*40,))
        with patch("execution_scenario.time.monotonic",side_effect=[0,1]), \
                patch("execution_scenario.time.sleep",side_effect=commit_seal) as wait:
            row=observe_settlement(self.path,"keeper","active",2,require_seal=True)
            wait.assert_called_once_with(.2)
        self.assertEqual(row["attempt"],"a")
        self.assertNotIn("sealed_tree",row)

    def test_neither_other_order_nor_missing_usage_can_release_the_wait(self):
        for sealed in (None,"1"*64):
            if sealed:
                with self.db:
                    self.db.execute("UPDATE sobol_control_native_orders SET sealed_tree=? WHERE thread='t'",(sealed,))
                    self.db.execute("UPDATE sobol_control_charges SET settlement=NULL")
            with patch("execution_scenario.time.monotonic",side_effect=[0,2]), \
                    patch("execution_scenario.time.sleep"), self.assertRaises(TimeoutError):
                observe_settlement(self.path,"keeper","active",2,require_seal=True)

    def test_settlement_only_call_keeps_its_original_semantics(self):
        with patch("execution_scenario.time.monotonic",return_value=0), \
                patch("execution_scenario.time.sleep",side_effect=AssertionError("unexpected wait")):
            row=observe_settlement(self.path,"keeper","active",2)
        self.assertEqual(row["settlement"],"[17,5]")

    def test_non_object_id_is_not_a_seal(self):
        with self.db:
            self.db.execute("UPDATE sobol_control_native_orders SET sealed_tree='invalid' WHERE thread='t'")
        with patch("execution_scenario.time.monotonic",return_value=0), self.assertRaises(AssertionError):
            observe_settlement(self.path,"keeper","active",2,require_seal=True)
