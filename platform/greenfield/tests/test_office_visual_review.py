import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qualification/handoff2"))
import office_visual_review as visual


class VisualReceiptBinding(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.profile = self.root / "profile"
        self.cutover = self.root / "cutover"
        self.shots = self.cutover / "public/signed-transfer-views"
        self.profile.mkdir()
        self.shots.mkdir(parents=True)
        self.identity = {"runtimeSha256": "a" * 64, "generation": "b" * 64}
        self.source = self.make_report(self.profile, "office-profile.json", "L1-desktop")
        self.decision = self.make_report(self.shots, "office-visual-decision.json", "staged-transfer")
        self.runtime_receipt = {"schemaVersion": "sobol.office-browser-installed.v1", **self.identity,
                                "mode": "visual", "qualified": True, "reportSha256": visual.sha(self.source)}
        self.installed_receipt = {"schema": "sobol.h2.installed-probe.v1", **self.identity,
                                  "fundedNativeWorkOrder": {"signedRepair": {"crossBranchTransfer": {
                                      "independentViews": visual.read(self.decision)}}}}
        self.profile_path = self.profile / "office-installed-receipt.json"
        self.cutover_path = self.cutover / "receipt.json"
        self.profile_path.write_text(json.dumps(self.runtime_receipt))
        self.cutover_path.write_text(json.dumps(self.installed_receipt))

    def make_report(self, directory, report, name):
        png = directory / (name + ".png")
        png.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO2zzl8AAAAASUVORK5CYII="))
        path = directory / report
        path.write_text(json.dumps({"shots": [{"file": png.name, "name": name, "sha256": visual.sha(png)}]}))
        return path

    def build(self):
        return visual.build([self.profile, self.cutover])

    def test_both_installed_receipts_bind_the_observed_reports(self):
        shots = self.build()["screenshots"]
        self.assertEqual(shots["L1-desktop"]["installedReceiptSha256"], visual.sha(self.profile_path))
        self.assertEqual(shots["staged-transfer"]["installedReceiptSha256"], visual.sha(self.cutover_path))

    def test_two_different_generation_identities_cannot_be_combined(self):
        self.cutover_path.write_text(json.dumps({**self.installed_receipt, "generation": "c" * 64}))
        with self.assertRaisesRegex(ValueError, "different installed generations"):
            self.build()

    def test_unqualified_profile_and_substituted_decision_cannot_be_graded(self):
        self.profile_path.write_text(json.dumps({**self.runtime_receipt, "qualified": False}))
        report = visual.read(self.decision)
        self.decision.write_text(json.dumps({**report, "workOrderId": "different-order"}))
        result = self.build()
        self.assertIsNone(result["screenshots"]["staged-transfer"]["installedReceiptSha256"])
        dossier = self.root / "dossier.json"
        dossier.write_text(json.dumps(result))
        names = visual.VISUALS["VIS-01"]
        judgments = self.root / "judgments.json"
        judgments.write_text(json.dumps({"dossierSha256": visual.sha(dossier), "reviewer": "reader", "independent": True,
            "visuals": {"VIS-01": {"outcome": "accepted", "observations": "test",
                                    "examined": dict.fromkeys(names, "d" * 64)}}}))
        with self.assertRaisesRegex(ValueError, "lacks its successful installed receipt"):
            visual.grade(dossier, judgments, None, None)
