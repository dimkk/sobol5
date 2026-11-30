from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops"))
import candidate


class CandidateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.patches = self.root / "patches"
        self.patches.mkdir()
        self.mirrors = self.root / "mirrors"
        mirror = self.mirrors / "t3"
        mirror.mkdir(parents=True)
        def git(*args):
            return candidate.git(mirror, *args)
        git("init", "--quiet")
        (mirror / "deps.lock").write_text("v1\n")
        source = mirror / "main.txt"
        source.write_text("upstream\n")
        git("add", ".")
        git("-c", "user.name=test", "-c", "user.email=test@localhost", "commit", "-qm", "upstream")
        source.write_text("patched\n")
        patch = self.patches / "edit.patch"
        patch.write_text(git("diff") + "\n")
        self.lock = self.root / "lock.json"
        spec = {"url": "invalid", "commit": git("rev-parse", "HEAD"),
                "dependencyLock": {"path": "deps.lock", "sha256": candidate.digest(mirror / "deps.lock")},
                "patches": [{"path": "patches/edit.patch", "sha256": candidate.digest(patch)}]}
        self.lock.write_text(json.dumps({"sources": {"t3": spec}}))
        self.dest = self.root / "built"

    def prepare(self):
        return candidate.prepare(self.dest, self.lock, self.mirrors)

    def test_concurrent_prepare_and_offline_verify(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(lambda _: self.prepare(), range(2)))
        self.assertEqual(first, second)
        self.assertEqual(first, candidate.verify(self.dest, self.lock))
        self.assertEqual((self.dest / "t3/main.txt").read_text(), "patched\n")

    def test_tampered_queue_rejected_before_publication(self):
        (self.patches / "edit.patch").write_text("tampered")
        with self.assertRaisesRegex(candidate.CandidateError, "digest mismatch"):
            self.prepare()
        self.assertFalse(self.dest.exists())

    def test_edited_source_rejected_and_preserved(self):
        self.prepare()
        source = self.dest / "t3/main.txt"
        source.write_text("owner edit\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.prepare()
        self.assertEqual(source.read_text(), "owner edit\n")
        candidate.git(self.dest / "t3", "add", "main.txt")
        with self.assertRaisesRegex(candidate.CandidateError, "tree differs"):
            self.prepare()

    def test_extra_files_rejected(self):
        self.prepare()
        (self.dest / "t3/extra").touch()
        with self.assertRaisesRegex(candidate.CandidateError, "extra files"):
            self.prepare()

    def test_bad_second_source_does_not_publish_partial(self):
        doc = json.loads(self.lock.read_bytes())
        doc["sources"]["unavailable"] = doc["sources"]["t3"]
        self.lock.write_text(json.dumps(doc))
        with self.assertRaises(FileNotFoundError):
            self.prepare()
        self.assertFalse(self.dest.exists())

    def test_workspace_replaces_queue_and_uses_only_staged_lock_inputs(self):
        product = self.root / "product"
        product.mkdir()
        (product / "main.txt").write_text("canonical source\n")
        dep = product / "deps.lock"
        dep.write_text("dependency 1\n")
        git = lambda *args: candidate.git(self.root, *args)
        git("init", "--quiet")
        git("add", "product")
        spec = json.loads(self.lock.read_bytes())["sources"]["t3"]
        spec.update(workspacePath="product", patches=[])
        self.lock.write_text(json.dumps({"sources": {"t3": spec}}))

        dep.write_text("unstaged dependency\n")
        candidate.pin_workspace(self.lock)
        git("add", self.lock.name)
        git("-c", "user.email=t@example.invalid", "-c", "user.name=test", "commit", "-qm", "product")
        expected = git("rev-parse", "HEAD:product")
        source = self.prepare()["sources"]["t3"]
        self.assertEqual(source["patchedTree"], expected)
        self.assertEqual((self.dest / "t3/deps.lock").read_text(), "dependency 1\n")
        self.assertEqual(candidate.git(self.dest / "t3", "status", "--porcelain"), "")
        self.assertEqual(candidate.verify(self.dest, self.lock)["sources"]["t3"], source)

        git("add", "product")
        git("-c", "user.email=t@example.invalid", "-c", "user.name=test", "commit", "-qm", "changed input")
        with self.assertRaisesRegex(candidate.CandidateError, "workspace checkout differs"):
            candidate.verify(self.dest, self.lock)
        with self.assertRaisesRegex(candidate.CandidateError, "differs from candidate lock"):
            candidate.prepare(self.root / "stale", self.lock, self.mirrors)

    def test_existing_directory_preserved(self):
        self.dest.mkdir()
        sentinel = self.dest / "owner-file"
        sentinel.write_text("keep")
        with self.assertRaises(candidate.CandidateError):
            self.prepare()
        self.assertEqual(sentinel.read_text(), "keep")
