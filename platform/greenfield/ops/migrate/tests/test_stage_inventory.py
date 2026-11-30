import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import discover_git
import native_inventory
import stage_inventory as e1

DATASET = "0a563836-aacb-4eb3-aaa6-99cce26b7fce"
OP = "55135994-6041-404c-a99c-b418be1e3aa7"
NEXT = "b3fcd037-15f2-4556-9436-aa15c9ef0948"
KEY = b"k" * 32


class InventoryStage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / "source"
        self.repo = self.src / "tracked"
        self.store = self.root / "private-stage"
        self.repo.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.commit("one")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), "-c", "user.name=Synthetic fixture",
                                       "-c", "user.email=fixture@example.invalid", *args]).strip()

    def commit(self, value):
        (self.repo / "data").write_text(value)
        self.git("add", "data")
        self.git("commit", "-qm", "Synthetic revision")

    def observation(self):
        return discover_git.inspect(self.src, identity_key=KEY)

    def rows(self, receipt):
        return [json.loads((self.store / "objects" / s).read_bytes()) for s in receipt["versions"]]

    def test_independent_git_enumeration_and_repeat(self):
        self.git("branch", "elsewhere")
        self.git("tag", "archived")
        raw = e1.canonical(self.observation())
        receipt = e1.stage(raw, self.store, DATASET, OP)
        native = self.git("for-each-ref", "--format=%(refname) %(objectname)").splitlines()
        expected = {}
        for line in native:
            ref, oid = line.split()
            ref_token = hmac.digest(KEY, b"ref\0tracked/.git\0" + ref, "sha256").hex()
            obj_token = hmac.digest(KEY, b"object\0" + oid, "sha256").hex()
            expected[ref_token] = obj_token
        rows = [r for r in self.rows(receipt) if r["kind"] == "ref"]
        self.assertEqual({r["sourceRef"]: r["sourceObject"] for r in rows}, expected)
        self.assertEqual((self.store / "objects" / hashlib.sha256(raw).hexdigest()).read_bytes(), raw)
        self.assertEqual(e1.stage(raw, self.store, DATASET, OP), receipt)
        second = e1.stage(raw, self.store, DATASET, NEXT)
        self.assertNotEqual(second["step"], receipt["step"])
        self.assertEqual(second["versions"], receipt["versions"])
        self.assertEqual(len(list((self.store / "objects").iterdir())), 5)
        self.commit("two")
        later = e1.stage(e1.canonical(self.observation()), self.store, DATASET, NEXT)
        self.assertEqual({r["entity"] for r in self.rows(later)}, {r["entity"] for r in self.rows(receipt)})
        self.assertEqual(len(set(later["versions"]) - set(receipt["versions"])), 1)

    def test_partial_dirty_and_quarantined_views_preserve_versions(self):
        (self.repo / "pending").write_text("unpublished")
        report = self.observation()
        report["coverage"] = "partial"
        repo = report["repositories"][0]
        original = repo["refs"][0]
        extra = copy.deepcopy(original)
        extra["object"] = "c" * 64
        repo["refs"].append(extra)
        repo["name_collision_groups"] = [[original["id"], "f" * 64]]
        receipt = e1.stage(e1.canonical(report), self.store, DATASET, OP)
        self.assertEqual(set(receipt["dispositions"]),
                         {"incomplete_coverage", "unmaterialized_worktree_changes", "unicode_or_case_collision",
                          "divergent_worktree_views"})
        refs = [r for r in self.rows(receipt) if r["kind"] == "ref"]
        self.assertEqual(len(refs), 2)
        self.assertEqual(refs[0]["entity"], refs[1]["entity"])
        self.assertEqual(receipt["t3Writes"], 0)

    def test_bad_bytes_and_unkeyed_source_preserved_without_targets(self):
        for raw in [b'{"bad":"raw", "bad":"ambiguous"}\n', b"\xff\x00invalid",
                    e1.canonical(discover_git.inspect(self.src))]:
            receipt = e1.stage(raw, self.store, DATASET, OP)
            self.assertEqual(receipt["entities"], 0)
            self.assertTrue(receipt["dispositions"])
            self.assertEqual((self.store / "objects" / receipt["rawReport"]).read_bytes(), raw)

    def test_crash_before_receipt_resume_and_content_conflict(self):
        raw = e1.canonical(self.observation())
        write = e1.put
        def fail(directory, key, contents):
            if directory.name == "steps":
                raise OSError("fault")
            write(directory, key, contents)
        with patch.object(e1, "put", side_effect=fail):
            with self.assertRaises(OSError):
                e1.stage(raw, self.store, DATASET, OP)
        self.assertEqual(list((self.store / "steps").iterdir()), [])
        receipt = e1.stage(raw, self.store, DATASET, OP)
        path = self.store / "objects" / receipt["versions"][0]
        path.chmod(0o600)
        path.write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "disagrees"):
            e1.stage(raw, self.store, DATASET, OP)

    def test_native_plan_pins_raw_git_bytes_and_preserves_foreign_targets(self):
        raw = e1.canonical(self.observation())
        receipt = e1.stage(raw, self.store, DATASET, OP)
        view = {"branch": "e1-trial", "paused": [], "at": 7, "entities": []}
        plan = native_inventory.prepare(self.store, receipt["step"], view)
        self.assertEqual([c["expected"] for c in plan["commands"]], [7, 8])
        self.assertEqual(plan, native_inventory.prepare(self.store, receipt["step"], view))
        repo = self.store / "evidence.git"
        retained = subprocess.check_output(["git", "--git-dir", repo, "show",
                                            f'{plan["evidenceTree"]}:{receipt["rawReport"]}'])
        self.assertEqual(retained, raw)
        view["entities"] = [c["entity"] for c in plan["commands"]]
        view["at"] = 9
        self.assertEqual(native_inventory.prepare(self.store, receipt["step"], view)["commands"], [])
        view["entities"][0]["state"] = "accepted"
        with self.assertRaisesRegex(ValueError, "disposition conflicts"):
            native_inventory.prepare(self.store, receipt["step"], view)

    def test_public_cli_keeps_private_locator_out_of_output(self):
        raw = self.root / "report.json"
        raw.write_bytes(e1.canonical(self.observation()))
        args = [sys.executable, str(HERE / "stage_inventory.py"), str(raw), str(self.store),
                "--dataset", DATASET, "--operation", OP]
        out = subprocess.check_output(args)
        self.assertNotIn(os.fsencode(self.repo), out)
        self.assertNotIn(b"sourceObject", out)
        self.assertEqual(json.loads(out)["entities"], 2)
        self.store.chmod(0o755)
        self.assertNotEqual(subprocess.run(args, capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
