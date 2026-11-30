import shutil
import tempfile
import unittest
from pathlib import Path
import grade
import freeze


class AuditPilot(unittest.TestCase):
    def setUp(self):
        self.tmp=self.enterContext(tempfile.TemporaryDirectory())
        self.work=Path(self.tmp)/"report"
        self.store=Path(self.tmp)/"store"
        shutil.copytree(grade.HERE/"example", self.work)

    def receipt(self):
        return grade.evaluate(self.store,freeze.freeze_closed(self.work,self.store))

    def test_known_outcome_equals_independent_source_and_frozen_pair(self):
        result=self.receipt()
        self.assertEqual(result["decision"],"fixture_pass")
        self.assertEqual(result["businessAcceptance"],"not_assessed")
        self.assertTrue(any(c["criterion"]=="evidence-signed" for c in result["checks"]))
        path=self.store/(result["artifact"]+".json")
        path.chmod(0o600)
        path.write_bytes(path.read_bytes()+b" ")
        with self.assertRaisesRegex(ValueError,"frozen bytes"): grade.evaluate(self.store,result["artifact"])

    def test_misleading_but_well_formed_products(self):
        for name,before,after,criterion in [
            ("annex.csv","evidence.xhtml#s2","evidence.xhtml#p2-draft","evidence-signed"),
            ("annex.csv","evidence.xhtml#s2","evidence.xhtml#previous","evidence-signed"),
            ("annex.csv","evidence.xhtml#s2","evidence.xhtml#other","evidence-signed"),
            ("annex.csv","evidence.xhtml#s2","evidence.xhtml#missing","evidence-signed"),
            ("annex.csv","2026-11,P2","2026-11,P1","population"),
            ("conclusion.xhtml",">80%<",">100%<","summary-percentage"),
            ("conclusion.xhtml",">Exhibit North<",">Exhibit South<","summary-subject"),
            ("conclusion.xhtml", "still unsupported by signed evidence", "fully verified; no discrepancy remains", "supported-visible-assertions"),
            ("conclusion.xhtml", '<a href="annex.csv">', '<a href="annex.csv"></a><a href="old.csv">', "annex-link"),
            ("conclusion.xhtml", '<span id="confirmed">4</span>', '<head><span id="confirmed">4</span></head>', "visible-sections"),
            ("conclusion.xhtml", "<body>", '<body style="display:none">', "visible-deliverable"),
            ("annex.csv", ",evidence.xhtml#s2", "", "complete-annex-row"),
            ("conclusion.xhtml",'href="annex.csv"','href="old.csv"',"annex-link"),
        ]:
            with self.subTest(criterion=criterion,after=after):
                p=self.work/name
                original=p.read_bytes()
                self.assertIn(before.encode(),original)
                p.write_bytes(original.replace(before.encode(),after.encode()))
                observed=self.receipt()
                self.assertEqual(observed["decision"],"repair")
                self.assertIn(criterion,[c["criterion"] for c in observed["checks"] if not c["passed"]])
                p.write_bytes(original)
