"""Only aggregate S20 milestones may leave the synthetic receiver."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from effect_scenario import receiver_progress


class ReceiverProgress(unittest.TestCase):
    def test_scoped_counts_and_unreadable_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"receiver.db"
            args = SimpleNamespace(verified=[], receiver_database=path)
            pending = dict(tree="tree",inputOid="file",inputSha256="digest",descriptor={"operationId":"secret"})
            def observe(complete):
                receiver_progress(args, "target", "activation", "model", "profile", pending, (3,2,2,2,4), 1, complete)
                record = args.verified[-1]
                self.assertNotIn("secret", json.dumps(record))
                self.assertTrue(all(type(v) is int for k,v in record.items() if k not in ("phase","stepId","scenarioId")))
                self.assertEqual(record["httpPosts"],4)
                return record
            self.assertEqual(observe(False)["readErrors"], 1)
            self.assertFalse(path.exists())
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE sobol_control_activations(id,status,reason);
                    INSERT INTO sobol_control_activations VALUES('activation','running','secret');
                    CREATE TABLE sobol_control_native_orders(activation,order_id,thread,model_id,instance,model,tree_oid,
                        prepared,submitted,run,attempt,native_session,settled,usage_problem,prompt);
                    INSERT INTO sobol_control_native_orders(activation,order_id) VALUES('activation','different'),('old','target');
                    CREATE TABLE sobol_control_native_physical(turn_attempt,work_order_id,attempt);
                    INSERT INTO sobol_control_native_physical VALUES('turn','target','post'),('turn','different','stale');
                    CREATE TABLE sobol_control_charges(attempt,settlement);
                    INSERT INTO sobol_control_charges VALUES('post','secret');
                    CREATE TABLE orchestration_v2_projection_runs(run_id,thread_id,status);
                    INSERT INTO orchestration_v2_projection_runs VALUES('run','thread','completed');
                    CREATE TABLE orchestration_v2_projection_run_attempts(run_id,attempt_id,status);
                    INSERT INTO orchestration_v2_projection_run_attempts VALUES('run','turn','completed');
                """)
                self.assertEqual(observe(False)["exactJobs"],0)
                db.execute("""INSERT INTO sobol_control_native_orders VALUES('activation','target','thread','profile','opencode',
                    'model','tree',1,1,'run','turn','secret',1,NULL,?)""",
                    (json.dumps(dict(workOrderId="target",workspaceTree="tree",description="secret",
                                     reviewInput=dict(oid="file",digest="sha256:digest"))),))
                db.commit()
            row = observe(True)
            self.assertEqual([row[k] for k in ("jobs","exactJobs","matchingModels","matchingTrees","matchingCapsules",
                "completedRuns","attempts","physical","settledCharges","providerPosts","readErrors")],[2,1,1,1,1,1,1,1,1,3,0])
