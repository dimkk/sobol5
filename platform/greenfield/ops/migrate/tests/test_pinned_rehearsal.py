import sys
from pathlib import Path
import tempfile
import unittest
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/"legacy"))
import pinned_rehearsal as p


class Rehearsal(unittest.TestCase):
    def test_historical_claim_alone_can_never_open_a_live_cutover(self):
        for flag in (False,True):
            status=p.inventory_status({"repositories":[{}],"live_inventory_complete":flag})
            self.assertEqual(set(status["currentEvidence"].values()),{"unverified"})
            self.assertEqual((len(status["currentEvidence"]),status["decision"],status["activation"]),(5,"hold",False))

    def test_reverse_revalidates_evidence_and_preserves_epoch(self):
        with tempfile.TemporaryDirectory() as tmp:
            install=Path(tmp)/"installation"
            p.fence.install_fixture(install)
            fixed={"verdict":"pass","state":1}
            def move(frm,to,epoch,proof):
                decision={"kind":"synthetic-fixture-decision","from":frm,"to":to,
                          "expectedEpoch":epoch,"evidenceDigest":p.fence.digest(fixed)}
                return p.fence.activate(install,frm,decision,lambda:proof)
            move("legacy","candidate",0,fixed)
            with self.assertRaisesRegex(ValueError,"evidence"):
                move("candidate","legacy",1,{"verdict":"pass","state":2})
            with p.fence.writer(install,1,"candidate"):
                pass
            self.assertEqual(move("candidate","legacy",1,fixed)["epoch"],2)
