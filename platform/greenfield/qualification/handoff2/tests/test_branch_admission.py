import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from branch_barrier import rebind_main

class MainAdmission(unittest.TestCase):
    def test_only_a_distinct_command_for_the_same_unchanged_order(self):
        stamp = dict(branchRevision=8, policyRevision=5, activationGeneration=2)
        old = dict(requestId="old", scope={"rootId":"main-order","extent":"self"},
                   args={"reason":"main"}, expected=stamp)
        new = dict(old, requestId="fresh", expected=dict(stamp, branchRevision=9))
        state = {"entities":[{"id":"main-order","executionState":"paused"}]}
        self.assertIs(rebind_main(old,new,state,state),new)
        for delta in [{"requestId":"old"},{"scope":{"rootId":"foreign"}},{"args":{}},
                      *[{"expected":dict(stamp,**override)} for override in
                       [dict(policyRevision=6),dict(activationGeneration=3),dict(branchRevision=4)]]]:
            with self.subTest(delta=delta), self.assertRaises(AssertionError):
                rebind_main(old,dict(new,**delta),state,state)
        for changed in [{"entities":[]},{"entities":[{"id":"main-order","executionState":"running"}]}]:
            with self.subTest(changed=changed), self.assertRaises(AssertionError):
                rebind_main(old,new,state,changed)


class ComparisonAdmission(unittest.TestCase):
    def setUp(self):
        import sqlite3
        from advisor_scenario import NativeOfficeActor
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.actor = NativeOfficeActor(None)
        self.actor.binding = dict(runId="RUN1",attemptId="TRY1",nativeSessionId="NATIVE1",
                                  providerSessionId="SESSION1",providerInstanceId="PROFILE1",threadId="T1")
        self.db.executescript("""
            CREATE TABLE sobol_control_native_orders(thread,order_id,activation,instance,provider_thread,
                                                    provider_session,native_session,run,attempt,settled);
            INSERT INTO sobol_control_native_orders VALUES('T1','order','a','PROFILE1','p','SESSION1','NATIVE1','RUN1','TRY1',0);
            CREATE TABLE sobol_control_activations(id,branch,status);
            INSERT INTO sobol_control_activations VALUES('a','main','running');
            CREATE TABLE orchestration_v2_projection_threads(thread_id,active_provider_thread_id,archived_at,deleted_at);
            INSERT INTO orchestration_v2_projection_threads VALUES('T1','p',null,null);
            CREATE TABLE orchestration_v2_projection_runs(thread_id,run_id,status,payload_json);
            INSERT INTO orchestration_v2_projection_runs VALUES('T1','RUN1','running','{"activeAttemptId":"TRY1"}');
            CREATE TABLE orchestration_v2_projection_run_attempts(thread_id,run_id,attempt_id,provider_thread_id,status);
            INSERT INTO orchestration_v2_projection_run_attempts VALUES('T1','RUN1','TRY1','p','running');
            CREATE TABLE orchestration_v2_projection_provider_threads(
                thread_id,provider_thread_id,provider_session_id,owner_node_id,status,payload_json);
            INSERT INTO orchestration_v2_projection_provider_threads VALUES('T1','p','SESSION1',null,'active',
                '{"providerInstanceId":"PROFILE1","nativeThreadRef":{"strength":"strong","nativeId":"NATIVE1"}}');
        """)

    def check_live(self):
        import json
        from experiment_scenario import advisor_progress
        log = []
        live = advisor_progress(self.db,self.actor,"order","main","S19",log.append)
        self.assertEqual(log[0]["live"],live)
        for key in self.actor.binding.values():
            self.assertNotIn(key,json.dumps(log))
        return live

    def test_s19_requires_original_strong_binding_even_if_activation_stays_running(self):
        self.assertTrue(self.check_live())
        for mutation in (
            "UPDATE orchestration_v2_projection_runs SET status='completed'",
            "UPDATE orchestration_v2_projection_run_attempts SET status='failed'",
            "UPDATE orchestration_v2_projection_provider_threads SET status='idle'",
            "UPDATE orchestration_v2_projection_threads SET active_provider_thread_id='other'",
            "DELETE FROM orchestration_v2_projection_provider_threads",
            "UPDATE sobol_control_native_orders SET settled=1",
        ):
            with self.subTest(mutation=mutation):
                self.db.execute("SAVEPOINT change")
                self.db.execute(mutation)
                self.assertFalse(self.check_live())
                self.db.execute("ROLLBACK TO change")
                self.db.execute("RELEASE change")
        for field in self.actor.binding:
            original = self.actor.binding[field]
            self.actor.binding[field] = "OTHER"
            self.assertFalse(self.check_live())
            self.actor.binding[field] = original

    def test_s19_never_rebases_a_read_right_on_a_later_revocation(self):
        observed = 12
        self.db.execute("CREATE TABLE policy(revision,held)")
        self.db.execute("INSERT INTO policy VALUES(12,1)")
        def provision(op,scope,rights,expected):
            self.assertEqual((op,scope,rights),("control.grant",{"branchId":"main"},["sobol:history:read"]))
            if not self.db.execute("UPDATE policy SET held=1 WHERE revision=?",(expected,)).rowcount:
                raise ValueError("POLICY_CHANGED")
            return {"commitSeq":9,"policyRevision":expected}
        self.actor._provision = provision
        def revalidate():
            return self.actor.grant({"branchId":"main"},["sobol:history:read"],observed_policy=observed)
        self.assertEqual(revalidate()["policyRevision"],observed)
        self.db.execute("UPDATE policy SET revision=13,held=0")
        with self.assertRaisesRegex(ValueError,"POLICY_CHANGED"):
            revalidate()
        self.assertEqual(self.db.execute("SELECT * FROM policy").fetchone(),(13,0))
        self.assertEqual(len(self.actor.grants),1)
