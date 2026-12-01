import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from assess import H2_PROFILE, canonical, key_identity, sha
from review_package import collect_review


class CollectIndependentReview(unittest.TestCase):
    def test_transport_pins_do_not_expand_mandate_or_change_subject(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        key = root / "reviewer.key"
        pub = root / "reviewer.pub"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", key], check=True)
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", pub], check=True)
        signer = key_identity(pub)
        def save(name, data):
            raw = canonical(data)
            (root / name).write_bytes(raw)
            return sha(raw)
        trust_sha = save("trust.json", {"format": "sobol.release-trust/v1", "reviewers": {
            signer: {"publicKey": pub.read_text(), "criteria": ["MUT-01"]}}})
        receipt_sha = save("receipt.json", {"body": {"subject": "fixture", "signer": signer, "criterion": "MUT-01", "outcome": "pass"}})
        sample_sha = save("observed.json", {"fixture": True})
        packet = {"format": "sobol.h2-review-package.v1", "profile": H2_PROFILE, "source": "revision",
                  "subject": "fixture", "reviewer": signer, "trust": {"path": "trust.json", "sha256": trust_sha},
                  "receipts": {"receipt.json": receipt_sha}, "evidence": {"observed.json": sample_sha}}
        def collect(record, mandate, required_outcome=None):
            spec = {"receipts": [], "evidence": []}
            collect_review(root, save("review.json", record), trust_sha, "fixture", "revision", mandate,
                           {"reviewers": {}}, spec, required_outcome=required_outcome)
            return spec
        self.assertEqual(collect(packet, {"MUT-01"})["evidence"], [str(root / "observed.json")])
        with self.assertRaisesRegex(ValueError, "unassigned review outcome"):
            collect(packet, {"MUT-01"}, required_outcome="fail")
        for altered, mandates in [(dict(packet, source="other"), {"MUT-01"}),
                                  (packet, {"LIFE-01"}),
                                  (dict(packet, evidence={"../observed.json": sample_sha}), {"MUT-01"}),
                                  (dict(packet, evidence={"observed.json": "0"*64}), {"MUT-01"})]:
            with self.subTest(mandates=mandates), self.assertRaises(ValueError):
                collect(altered, mandates)
