"""Regression checks for the installed independent grader's plan provenance."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_grading_input import verifies_producer_plan


def encoded(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class ManagedPlanTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE sobol_control_input_imports(response);
            CREATE TABLE sobol_control_plan_versions(thread,order_id,revision,digest,body,graph_key);
            CREATE TABLE sobol_control_native_plan_posts(thread,context,attempt);
            CREATE TABLE sobol_control_plan_snapshots(thread,context,revision,digest,body);
            CREATE TABLE sobol_control_native_physical(attempt,turn_attempt,session_id,work_order_id,kind);
            CREATE TABLE sobol_control_charges(attempt,settlement);
            CREATE TABLE sobol_org_events(branch,kind,subject,rev,value);
            CREATE TABLE sobol_org_versions(digest,body);
        """)
        self.job = {"order_id":"order","order_key":"key","thread":"thread","attempt":"turn","native_session":"session","branch":"branch"}
        source = {"path":"app.mjs","oid":"source-oid","digest":"source-sha"}
        self.prompt = {"reviewInput":source,"plan":None}
        imported = {"purpose":"managed-work-plan","workOrderId":"order","reviewInputPath":"app.mjs","inputs":[source]}
        plan = {"steps":[{"text":"Observe the defect","verify":"Check the original output."}]}
        body = encoded(plan)
        self.sha = digest(body)
        fields = {"revision":1,"sha256":self.sha,"plan":plan}
        graph = encoded({"key":"plan-key","kind":"plan","parent":"key","state":"committed","text":encoded(fields)})
        self.db.execute("INSERT INTO sobol_control_input_imports VALUES (?)",(encoded(imported),))
        self.db.execute("INSERT INTO sobol_control_plan_versions VALUES ('thread','order',1,?,?,'plan-key')",(self.sha,body))
        self.db.execute("INSERT INTO sobol_control_native_plan_posts VALUES ('thread','context','physical')")
        self.db.execute("INSERT INTO sobol_control_plan_snapshots VALUES ('thread','context',1,?,?)",(self.sha,body))
        self.db.execute("INSERT INTO sobol_control_native_physical VALUES ('physical','turn','session','order','primary')")
        self.db.execute("INSERT INTO sobol_control_charges VALUES ('physical','settled')")
        self.db.execute("INSERT INTO sobol_org_events VALUES ('branch','put','plan-key',5,?)",(digest(graph),))
        self.db.execute("INSERT INTO sobol_org_versions VALUES (?,?)",(digest(graph),graph))

    def verify(self):
        return verifies_producer_plan(self.db, self.job, self.prompt, self.sha)

    def test_native_managed_plan_after_admission(self):
        self.assertTrue(self.verify())

    def test_older_revision_and_wrong_turn_do_not_authorize_signing(self):
        for edit in ("UPDATE sobol_control_native_physical SET turn_attempt='other'",
                     "UPDATE sobol_control_charges SET settlement=NULL",
                     "UPDATE sobol_org_versions SET body='{}'",
                     "INSERT INTO sobol_control_plan_versions VALUES ('thread','order',2,'other','{}','other')",
                     "DELETE FROM sobol_control_plan_versions"):
            with self.subTest(edit=edit):
                self.db.execute("SAVEPOINT edit")
                self.db.execute(edit)
                self.assertFalse(self.verify())
                self.db.execute("ROLLBACK TO edit")
                self.db.execute("RELEASE edit")

    def test_unmanaged_order_requires_its_original_admission_plan(self):
        self.db.execute("DELETE FROM sobol_control_input_imports")
        self.assertFalse(self.verify())
        self.prompt["plan"] = {"digest":"sha256:"+self.sha}
        self.assertTrue(self.verify())


if __name__ == "__main__":
    unittest.main()
