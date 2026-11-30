import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from discover_git import inspect


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "sources"
        self.root.mkdir()
        self.env = {"HOME": self.temp.name, "PATH": os.defpath, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "f@invalid",
                    "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "f@invalid"}

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], env=self.env, capture_output=True,
                              check=True).stdout.decode().strip()

    def repo(self, rel):
        p = self.root / rel
        p.mkdir(parents=True)
        self.git(p, "init", "-b", "main")
        (p / "tracked").write_text("first\n")
        self.git(p, "add", "tracked")
        self.git(p, "commit", "-m", "fixture")
        return p

    def snapshot(self):
        return {p.relative_to(self.root): (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest())
                for p in self.root.rglob("*") if p.is_file() and not p.is_symlink()}

    def test_all_refs_linked_views_dirty_and_privacy(self):
        r = self.repo("ТОЧКА/same")
        self.repo("other/same")
        (r / ".gitattributes").write_text("*.bin filter=lfs\n")
        self.git(r, "add", ".gitattributes")
        self.git(r, "commit", "-m", "lfs marker")
        base = self.git(r, "rev-parse", "HEAD")
        self.git(r, "update-ref", "refs/remotes/origin/main", base)
        unusual = ("refs/heads/Résumé", "refs/heads/Re\u0301sume\u0301", "refs/heads/THING", "refs/heads/thing",
                   "refs/custom/snapshot", "refs/tags/release")
        for ref in unusual:
            self.git(r, "update-ref", ref, base)
        self.git(r, "pack-refs", "--all")
        self.git(r, "commit", "--allow-empty", "-m", "local only")
        self.git(r, "worktree", "add", "--detach", str(self.root / "linked fixture"), base)
        self.git(r, "update-index", "--add", "--cacheinfo", f"160000,{base},sub")
        (r / "tracked").write_text("modified\n")
        (r / "untracked\nprivate").write_text("private-blob-value")
        self.git(r, "config", "remote.origin.url", "https://private.invalid/project")
        before = self.snapshot()
        with patch.dict(os.environ, {"GIT_DIR": "/invalid/environment", "GIT_INDEX_FILE": "/nonexistent"}):
            result = inspect(self.root)
        self.assertEqual(result, inspect(self.root))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(result["coverage"], "observed_within_scope")
        self.assertEqual(len(result["repositories"]), 2)
        entry = next(repo for repo in result["repositories"] if len(repo["worktrees"]) == 2)
        self.assertEqual(sorted(len(g) for g in entry["name_collision_groups"]), [2, 2])
        self.assertEqual(sum(ref["kind"] == "branch" for ref in entry["refs"]), 5)
        self.assertTrue(any(ref["publication"] == "commits_absent_from_cache" for ref in entry["refs"]))
        self.assertTrue(any(ref["kind"] == "other" for ref in entry["refs"]))
        native_refs = self.git(r, "for-each-ref", "--format=%(refname)").splitlines()
        self.assertEqual(len(entry["refs"]), len(native_refs))
        self.assertEqual(len({ref["id"] for ref in entry["refs"]}), len(native_refs))
        main = next(w for w in entry["worktrees"] if w["head"] == "branch")
        self.assertEqual(main["changes"], {"staged": 1, "unstaged": 1, "untracked": 1})
        self.assertEqual(main["index_gitlinks"], 1)
        self.assertTrue(main["lfs_attribute_marker"])
        self.assertTrue(any(w["head"] == "detached" for w in entry["worktrees"]))
        output = json.dumps(result, ensure_ascii=False)
        for private in (base, "private.invalid", "private-blob-value", "Résumé", "linked fixture", "ТОЧКА"):
            self.assertNotIn(private, output)

    def test_bare_unborn_and_outside_worktree(self):
        r = self.repo("main")
        self.git(r, "worktree", "add", "--detach", str(self.root.parent / "external checkout"), "HEAD")
        (self.root / "out").symlink_to(self.root.parent / "external checkout", target_is_directory=True)
        empty = self.root / "bare.git"
        empty.mkdir()
        self.git(empty, "init", "--bare", "-b", "main")
        result = inspect(self.root)
        self.assertEqual(len(result["repositories"]), 2)
        self.assertEqual(result["coverage"], "partial")
        self.assertEqual(result["symlinks_skipped"], 1)
        bare = next(repo for repo in result["repositories"] if repo["worktrees"][0]["kind"] == "bare")
        self.assertEqual(bare["worktrees"][0]["head"], "unborn_or_missing")
        self.assertTrue(any("outside_root" in repo["gaps"] for repo in result["repositories"]))

    def test_includes_filters_and_external_store(self):
        r = self.repo("first")
        sentinel = self.root.parent / "not-invoked"
        self.git(r, "config", "filter.test.clean", "touch " + str(sentinel))
        self.git(r, "config", "include.path", str(self.root.parent / "missing-config"))
        (r / ".gitattributes").write_text("tracked filter=test\n")
        (r / "tracked").write_text("changed\n")
        result = inspect(self.root)
        self.assertIn("status_config_omitted", result["repositories"][0]["gaps"])
        self.assertFalse(sentinel.exists())
        (r / ".git/objects/info/alternates").write_text("/private/path\n")
        result = inspect(self.root)
        self.assertIn("alternate_object_store", result["repositories"][0]["gaps"])
        self.assertIsNone(result["repositories"][0]["worktrees"][0]["changes"])

    def test_stable_private_source_tokens_track_new_revisions(self):
        r = self.repo("subject")
        key = os.urandom(32)
        initial = inspect(self.root, identity_key=key)
        self.assertEqual(initial, inspect(self.root, identity_key=key))
        first = initial["repositories"][0]
        self.git(r, "commit", "--allow-empty", "-m", "new revision")
        second = inspect(self.root, identity_key=key)["repositories"][0]
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(first["refs"][0]["id"], second["refs"][0]["id"])
        self.assertNotEqual(first["refs"][0]["object"], second["refs"][0]["object"])
        self.assertNotEqual(first["id"], inspect(self.root, identity_key=os.urandom(32))["repositories"][0]["id"])
        self.assertNotIn(key.hex(), json.dumps(initial))

    def test_sha256_and_reftable_when_available(self):
        r = self.root / "modern"
        r.mkdir()
        try:
            self.git(r, "init", "-b", "main", "--ref-format=reftable", "--object-format=sha256")
        except subprocess.CalledProcessError:
            self.skipTest("requires Git with reftable and SHA-256")
        self.git(r, "commit", "--allow-empty", "-m", "modern")
        self.git(r, "tag", "one")
        result = inspect(self.root)
        self.assertEqual(result["coverage"], "observed_within_scope")
        self.assertEqual(sorted(ref["kind"] for ref in result["repositories"][0]["refs"]), ["branch", "tag"])

    def test_command_line_outputs_only_json_and_uses_exit_codes(self):
        self.repo("private")
        script = Path(__file__).resolve().parents[1] / "discover_git.py"
        command = [sys.executable, str(script), str(self.root)]
        with tempfile.TemporaryFile() as key:
            key.write(os.urandom(32))
            key.seek(0)
            result = subprocess.run(command + ["--identity-key-fd", str(key.fileno())],
                                    pass_fds=(key.fileno(),), capture_output=True, check=True)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(json.loads(result.stdout)["identity"], "keyed_source_tokens")
        partial = subprocess.run(command + ["--max-entries", "1"], capture_output=True)
        self.assertEqual(partial.returncode, 2)
        self.assertEqual(json.loads(partial.stdout)["coverage"], "partial")
        self.assertNotIn(str(self.root).encode(), partial.stdout + partial.stderr)

    def test_bounds_are_partial(self):
        self.repo("safe")
        self.assertEqual(inspect(self.root, entries=2)["coverage"], "partial")
        self.assertEqual(inspect(self.root, size=4)["coverage"], "partial")
        self.assertEqual(inspect(self.root, seconds=0.000001)["coverage"], "partial")


if __name__ == "__main__":
    unittest.main()
