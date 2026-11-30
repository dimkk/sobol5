import copy
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import freeze
import verify


FIXTURES = Path(__file__).resolve().parent / "fixtures"


def keypair(path):
    subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(path)],
                   check=True, capture_output=True)
    pub = path.with_suffix(".pub")
    subprocess.run(["openssl", "pkey", "-in", str(path), "-pubout", "-out", str(pub)],
                   check=True, capture_output=True)
    return pub


class Acceptance(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workspace = self.root / "candidate"
        self.workspace.mkdir()
        self.level = self.workspace / "levels" / "first.xsb"
        self.level.parent.mkdir()
        self.level.write_bytes((FIXTURES / "broken.xsb").read_bytes())
        self.store = self.root / "accepted-inputs"
        self.key = self.root / "verifier.key"
        self.public = keypair(self.key)
        self.criteria = json.loads((FIXTURES / "criteria.json").read_text())

    def binding(self):
        return {"workOrderId": "maze-fixture", "generation": 1,
                "input": freeze.sha(b"deliver a small single-box puzzle"),
                "plan": freeze.sha(b"build level, verify legal moves"),
                "criteria": freeze.sha(freeze.canonical(self.criteria)),
                "artifact": freeze.freeze_closed(self.workspace, self.store)}

    def test_real_defect_then_repaired_fixture(self):
        bad = self.binding()
        r = verify.issue(self.store, bad, self.criteria, self.key)
        self.assertEqual(verify.check(self.store, bad, self.criteria, self.public, r), "repair")
        self.assertEqual(r["body"]["evidence"][0]["reason"], "goal unreachable within move limit")
        self.level.write_bytes((FIXTURES / "repaired.xsb").read_bytes())
        good = self.binding()
        with self.assertRaises(ValueError):
            verify.check(self.store, good, self.criteria, self.public, r)
        accepted = verify.issue(self.store, good, self.criteria, self.key)
        self.assertEqual(verify.check(self.store, good, self.criteria, self.public, accepted), "accepted")
        self.assertEqual(accepted["body"]["evidence"][0]["moves"], "RR")
        self.assertEqual(verify.check(self.store, bad, self.criteria, self.public, r), "repair")

    def test_untracked_inputs_and_mode(self):
        subprocess.run(["git", "init", "--quiet", str(self.workspace)], check=True)
        old = self.binding()
        extra = self.workspace / "untracked.js"
        extra.write_bytes(b"// fixture\r\n")
        new = self.binding()
        self.assertNotEqual(old["artifact"], new["artifact"])
        entries = verify.load_inputs(self.store, new, self.criteria)
        self.assertNotIn(".git", entries)
        self.assertEqual(verify.base64.b64decode(entries["untracked.js"]["base64"]), extra.read_bytes())
        extra.chmod(0o755)
        self.assertNotEqual(self.binding()["artifact"], new["artifact"])

    def test_symlink_and_hardlink_publish_nothing(self):
        link = self.workspace / "outside"
        link.symlink_to(self.key)
        with self.assertRaises(ValueError):
            self.binding()
        link.unlink()
        os.link(self.key, link)
        with self.assertRaises(ValueError):
            self.binding()
        self.assertFalse(self.store.exists())

    def test_entry_limit_stops_streaming_walk(self):
        with patch.object(freeze, "MAX_ENTRIES", 1):
            with self.assertRaisesRegex(ValueError, "entry limit"):
                self.binding()
        self.assertFalse(self.store.exists())

    def test_interrupted_or_mutating_capture(self):
        with patch.object(freeze.os, "link", side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.binding()
        self.assertFalse(list(self.store.iterdir()))
        with patch.object(freeze, "collect", side_effect=[{"a": {}}, {"b": {}}]):
            with self.assertRaises(ValueError):
                self.binding()
        self.assertFalse(list(self.store.iterdir()))

    def test_atomic_receipt_interruption_and_retry(self):
        t = self.binding()
        body = freeze.canonical(verify.issue(self.store, t, self.criteria, self.key))
        dest = self.root / "receipts" / "verdict.json"
        with patch.object(freeze.os, "fsync", side_effect=OSError("interrupted stage")):
            with self.assertRaises(OSError):
                freeze.publish_once(dest, body)
        self.assertFalse(dest.exists())
        freeze.publish_once(dest, body)
        freeze.publish_once(dest, freeze.canonical(verify.issue(self.store, t, self.criteria, self.key)))
        with self.assertRaises(ValueError):
            freeze.publish_once(dest, b"other")
        self.assertEqual(dest.read_bytes(), body)

    def test_forged_receipt_or_changed_bytes(self):
        binding = self.binding()
        (self.workspace / "verdict.json").write_text('{"decision":"accepted"}')
        fake_key = self.workspace / "producer.key"
        keypair(fake_key)
        forged = verify.issue(self.store, binding, self.criteria, fake_key)
        with self.assertRaises(subprocess.CalledProcessError):
            verify.check(self.store, binding, self.criteria, self.public, forged)
        signed = verify.issue(self.store, binding, self.criteria, self.key)
        signed["body"]["decision"] = "accepted"
        with self.assertRaises(subprocess.CalledProcessError):
            verify.check(self.store, binding, self.criteria, self.public, signed)
        artifact = self.store / (binding["artifact"] + ".json")
        artifact.chmod(0o600)
        artifact.write_text("{}")
        with self.assertRaises(ValueError):
            verify.issue(self.store, binding, self.criteria, self.key)

    def test_missing_evidence_and_frozen_criteria(self):
        binding = self.binding()
        bad = copy.deepcopy(self.criteria)
        bad["criteria"] = []
        with self.assertRaises(ValueError):
            verify.issue(self.store, binding, bad, self.key)
        missing = self.criteria["criteria"][0]
        missing["path"] = "absent.xsb"
        b = self.binding()
        self.assertEqual(verify.verdict(self.store, b, self.criteria)["decision"], "repair")
        missing["id"] = "unknown-criterion"
        b = self.binding()
        self.assertEqual(verify.verdict(self.store, b, self.criteria)["decision"], "blocked")


if __name__ == "__main__":
    unittest.main()
