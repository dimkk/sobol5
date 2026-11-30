import base64
import json
from pathlib import Path
import tempfile
import unittest

import grader
import trial
from contract import CRITERIA
import freeze
import verify


class RepairChecks(unittest.TestCase):
    def test_immutable_candidate_rejects_substitution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app = root / "candidate"
            app.mkdir()
            (app / "app.mjs").write_text("original")
            store = root / "store"
            digest = freeze.freeze_closed(app, store)
            self.assertEqual(grader.snapshot_source(store, digest), "original")
            (app / "extra.mjs").write_text("out of scope")
            with self.assertRaises(ValueError):
                grader.snapshot_source(store, freeze.freeze_closed(app, store))
            path = store / (digest + ".json")
            path.chmod(0o600)
            path.write_text("{}")
            with self.assertRaises(ValueError):
                grader.snapshot_source(store, digest)

    def test_signed_rejection_cannot_be_promoted_or_rebound(self):
        with tempfile.TemporaryDirectory() as temp:
            secret, public = grader.keys(Path(temp))
            evidence = {"clickTotals": [2,4], "beforeRestart": [4,4], "afterRestart": [4,4],
                        "identitiesDistinct": True, "identitiesStable": True, "viewportChanged": True}
            artifact = "a" * 64
            body = {"format":"sobol.tally-verdict.v1","decision":"repair","evidence":evidence,
                    "binding":{"workOrderId":"test","generation":1,"artifact":artifact,
                               "input":freeze.sha(grader.BRIEF.encode()),"criteria":freeze.sha(freeze.canonical(CRITERIA)),
                               "plan":grader.PLAN_DIGEST}}
            receipt = {"body": body, "signature": base64.b64encode(verify.openssl(freeze.canonical(body), secret)).decode()}
            self.assertEqual(grader.verify_receipt(receipt, public, "test", artifact), "repair")
            with self.assertRaises(ValueError):
                grader.verify_receipt(receipt, public, "test", "b"*64)
            body["decision"] = "accepted"
            with self.assertRaises(grader.subprocess.CalledProcessError):
                grader.verify_receipt(receipt, public, "test", artifact)

    def test_replay_requires_every_interaction_criterion(self):
        complete = {"clickTotals": [1,2], "beforeRestart": [2,2], "afterRestart": [2,2],
                    "identitiesDistinct": True, "identitiesStable": True, "viewportChanged": True}
        self.assertEqual(grader.decision(complete), "accepted")
        for key, val in complete.items():
            with self.subTest(key=key):
                self.assertEqual(grader.decision({**complete, key: False if isinstance(val,bool) else [2,4]}), "repair")

    def test_bundle_must_match_separate_compiled_receipt(self):
        from copy import deepcopy
        before, after = ({"binding":{"artifact":letter*64}} for letter in ("a","b"))
        manifest = {"format":"sobol.repair-trial.v1", "workOrderId":"order", "before":"a"*64, "after":"b"*64}
        native = {"status":"PASS", "scope":"native-a2-repair-turn", "sources":{"candidateLockSHA256":"lock"},
                  "executables":{"t3":{"type":"node-bundle"},"opencode":{"type":"compiled-binary"}},
                  "repair":{"workOrderId":"order","generation":1,"signedFailureInNativeRequest":True,
                            "acceptedArtifact":"b"*64,"before":before,"after":after},
                  "browserImageAtModelBoundary":{"sha256":"c"*64}, "plan":{"receiptAndEvent":True,"digest":grader.PLAN_DIGEST},
                  "binding":{"criteria_digest":freeze.sha(freeze.canonical(CRITERIA)), "artifact_digest":"a"*64}}
        grader.check_native(manifest,native,before,after,"lock")
        for component in ("before","after","workOrderId"):
            forged = deepcopy(manifest)
            forged[component] = "wrong"
            with self.assertRaises(ValueError):
                grader.check_native(forged,native,before,after,"lock")
        with self.assertRaises(ValueError):
            grader.check_native(manifest,native,before,after,"different-lock")

    def test_physical_request_rejects_missing_or_forged_feedback(self):
        with trial.RepairModel(Path("unused")) as model:
            model.before = "a"*64
            model.report = {"body":{"artifact":model.before,"decision":"repair","clicks":[2,4]}, "signature":"expected proof"}
            model.plan_step = lambda *args: None # This test stresses the subsequent tool-result boundary.
            messages = [{"role":"user", "content":grader.BRIEF}]
            body = {"messages":messages,"model":"inert","stream":True}
            step, _ = model.reply(body)
            self.assertEqual(json.loads(step["tool_calls"][0]["function"]["arguments"])["command"], trial.READ_REPORT)
            messages.append({"role":"tool", "tool_call_id":"sobol_read_failure",
                             "content":json.dumps([model.before, "repair", "expected proof"])})
            with self.assertRaisesRegex(ValueError, "signed rejection"):
                model.reply(body)


if __name__ == "__main__":
    unittest.main()
