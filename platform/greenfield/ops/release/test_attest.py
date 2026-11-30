import subprocess
import unittest
import attest
import test_assess


class ReviewerCommand(unittest.TestCase):
    def test_cross_key_roundtrip_and_missing_mandate(self):
        fixture = test_assess.ReleaseAssessment()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        output=fixture.root/"verdict"
        def issue(key, criterion):
            return attest.sign(fixture.bundle,fixture.subject_digest,"organization-fixture",fixture.trust_path,
                               fixture.trust_sha,fixture.reviewer,fixture.root/key,criterion,"fail",
                               [fixture.objects/fixture.example],output)
        with self.assertRaises(ValueError):
            issue("producer","A3-MATCHED")
        with self.assertRaises(subprocess.CalledProcessError):
            issue("producer",fixture.criterion)
        self.assertFalse(output.exists())
        ref=issue("reviewer",fixture.criterion)
        (fixture.receipts/ref).write_bytes(output.read_bytes())
        fixture.refs.append(ref)
        self.assertEqual(fixture.run_assessment()["blocked"],[fixture.criterion])
