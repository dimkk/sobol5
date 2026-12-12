"""Small Git repositories exercise the same source boundaries as the T3 checkout."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops"))
import thin_source as src


def commit(path):
    src.git(path, "add", "-A")
    src.git(path, "-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "test")
    return src.git(path, "rev-parse", "HEAD").decode().strip()


class ThinSource(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.upstream = self.base / "upstream"
        self.repo = self.base / "source"
        self.thin = self.base / "thin"
        self.checkout = self.base / "hydrated"
        for root in (self.upstream, self.repo):
            root.mkdir()
            src.git(root, "init", "-q")
        app = self.repo / "product"
        app.mkdir()
        (self.upstream / "removed").write_text("only upstream")
        for root, data in ((self.upstream, "upstream"), (app, "native extension")):
            (root / "untouched").write_text("stock")
            (root / "host").write_text(data)
        added = app / "domain"
        added.write_text("local only")
        added.chmod(0o755)
        commit(self.repo)
        lock = self.repo / src.LOCK
        lock.parent.mkdir(parents=True)
        self.tree = src.git(self.repo, "rev-parse", "HEAD:product").decode().strip()
        lock.write_text(json.dumps({"sources": {"t3": {"workspacePath": "product", "patches": [],
            "commit": commit(self.upstream), "patchedTree": self.tree}}}))
        commit(self.repo)
        added.write_text("unstaged data")
        src.export(self.repo, self.thin, self.upstream)

    def test_roundtrip_owns_only_delta(self):
        self.assertEqual(list((self.thin / "product").iterdir()), [self.thin / "product/domain"])
        self.assertEqual((self.thin / "product/domain").read_text(), "local only")
        result = src.hydrate(self.thin, self.checkout, self.upstream)
        self.assertEqual(result["productTree"], self.tree)
        self.assertEqual(src.git(self.checkout, "rev-parse", "HEAD^{tree}"), src.git(self.repo, "rev-parse", "HEAD^{tree}"))
        self.assertEqual(src.git(self.checkout, "status", "--porcelain"), b"")
        self.assertEqual((self.checkout / "product/host").read_text(), "native extension")
        self.assertEqual((self.checkout / "product/untouched").read_text(), "stock")
        self.assertTrue((self.checkout / "product/domain").stat().st_mode & 0o111)
        self.assertFalse((self.checkout / "product/removed").exists())

    def test_modified_files_cannot_be_promoted(self):
        (self.thin / "product/domain").write_text("unreviewed")
        with self.assertRaisesRegex(ValueError, "source changed"):
            src.hydrate(self.thin, self.checkout, self.upstream)
        self.assertFalse(self.checkout.exists())
        (self.thin / src.PATCH).write_text("another patch")
        with self.assertRaisesRegex(ValueError, "native patch mismatch"):
            src.hydrate(self.thin, self.checkout, self.upstream)

    def test_existing_directory_and_stale_lock_are_rejected(self):
        self.checkout.mkdir()
        sentinel = self.checkout / "owner"
        sentinel.write_text("preserved")
        with self.assertRaises(FileExistsError):
            src.hydrate(self.thin, self.checkout, self.upstream)
        self.assertEqual(sentinel.read_text(), "preserved")
        commit(self.repo)
        with self.assertRaisesRegex(ValueError, "pin the product tree"):
            src.export(self.repo, self.base / "other", self.upstream)

if __name__ == "__main__":
    unittest.main()
