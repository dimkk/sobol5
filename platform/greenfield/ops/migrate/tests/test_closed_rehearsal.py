import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import closed_rehearsal as too

LOCK = HERE.parents[1] / "candidate.lock.json"


class ClosedRehearsal(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.mount = self.tmp / "mount"
        self.work = self.mount / "checkout"
        self.work.mkdir(parents=True)
        self.git(self.work, "init", "-q", "-b", "test")
        self.file = self.work / "document"
        self.file.write_bytes(b"historical")
        self.git(self.work, "add", "document")
        self.git(self.work, "commit", "-qm", "fixture")
        self.file.write_bytes(b"staged")
        self.git(self.work, "add", "document")
        self.file.write_bytes(b"working")
        (self.work / "selected").write_bytes(b"kept")
        (self.work / "omitted").write_bytes(b"omitted random content")
        self.config = self.mount / "private-settings"
        self.config.write_bytes(b"SECRET-NOT-IN-RESULTS")
        self.config.chmod(0)
        self.addCleanup(self.config.chmod, 0o600)
        self.dbfile = self.mount / "sqlite"
        self.db = sqlite3.connect(self.dbfile)
        self.addCleanup(self.db.close)
        self.db.executescript("""PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0;
           CREATE TABLE orchestration_events(id,data); CREATE TABLE sobol_bindings(work_order_id);
           CREATE TABLE sobol_org_branches(base,imported); CREATE TABLE sobol_org_events(branch,subject,kind,rev,value);
           CREATE TABLE sobol_org_versions(digest,body); CREATE TABLE sobol_model_attempts(state);
           CREATE TABLE sobol_tool_reservations(invocation_id,work_order_id);
           CREATE TABLE sobol_delegation_grants(state,units,returned);
           INSERT INTO orchestration_events VALUES(1,'committed-in-wal');""")
        self.manifest = self.tmp / "private-manifest"
        self.doc = {"format": "sobol.closed-rehearsal-input.v1",
                    "repositories": [{"path": "checkout", "selectedUntracked": ["selected"]}], "databases": ["sqlite"],
                    "configReferences": [{"role": "t3-settings", "path": self.config.name}]}
        self.manifest.write_text(json.dumps(self.doc))
        self.dest = self.tmp / "new"

    def git(self, cwd, *args):
        return subprocess.check_output(["git", "-C", cwd, "-c", "user.name=Fixture",
               "-c", "user.email=test@example.invalid", "-c", "core.hooksPath=/dev/null", *args])

    def run_scope(self, fault=None):
        return too.rehearse(self.mount, self.manifest, LOCK, self.dest, fault=fault)

    def test_fresh_restored_git_layers_and_quarantined_wal_without_config_bytes(self):
        before = too.boundary(self.mount, [self.work], [self.dbfile], [self.config])
        self.assertGreater(Path(str(self.dbfile) + "-wal").stat().st_size, 0)
        result = self.run_scope()
        self.assertEqual(result["scopedVerdict"], "pass", result)
        self.assertEqual(result["productionDecision"], "hold")
        self.assertEqual(result["selectedUntracked"], 1)
        self.assertEqual(result["excludedUntracked"], 1)
        self.assertEqual(result["preflight"]["counts"]["orchestrationFacts"], 1)
        report = json.loads((self.dest / "private-receipt.json").read_bytes())
        self.assertEqual(report["sourceMetadataBoundarySha256"], before)
        self.assertEqual(report["databases"][0]["observedSourceSha256"]["wal"],
                         hashlib.sha256(Path(str(self.dbfile) + "-wal").read_bytes()).hexdigest())
        self.assertEqual(too.boundary(self.mount, [self.work], [self.dbfile], [self.config]), before)
        restored = self.dest / "restored/worktree-0"
        self.assertEqual(self.git(restored, "show", "HEAD:document"), b"historical")
        self.assertEqual(self.git(restored, "show", ":document"), b"staged")
        self.assertEqual((restored / "document").read_bytes(), b"working")
        self.assertEqual((restored / "selected").read_bytes(), b"kept")
        self.assertFalse((restored / "omitted").exists())
        image = self.dest / "restored/database-0/statev2.sqlite"
        self.assertEqual(hashlib.sha256(image.read_bytes()).hexdigest(), report["databases"][0]["restoredImageSha256"])
        with too.recovery.closed_database(image) as closed:
            self.assertEqual(closed.execute("SELECT data FROM orchestration_events").fetchone(), ("committed-in-wal",))
        self.assertFalse(image.stat().st_mode & 0o222)
        all_output = b"".join(p.read_bytes() for p in self.dest.rglob("*") if p.is_file())
        self.assertNotIn(b"SECRET-NOT-IN-RESULTS", all_output)
        public = json.dumps(result).encode()
        self.assertNotIn(b"private-settings", public)
        self.assertNotIn(report["worktrees"][0]["snapshot"].encode(), public)

    def test_concurrent_wal_commit_or_worktree_edit_and_revert_means_no_published_scope(self):
        def write():
            self.db.execute("INSERT INTO orchestration_events VALUES(2,'later')")
            self.db.commit()
        def edit_revert():
            self.file.write_bytes(b"changed")
            self.file.write_bytes(b"working")
        for fault in (write, edit_revert):
            receipt = self.run_scope(fault)
            self.assertEqual(receipt["reason"], "source_changed_during_rehearsal", receipt)
            self.assertFalse(self.dest.exists())
        self.assertFalse(list(self.tmp.glob(".closed-rehearsal-*")))

    def test_refuse_configuration_inside_a_worktree_and_existing_destination(self):
        self.doc["configReferences"][0]["path"] = "checkout/document"
        self.manifest.write_text(json.dumps(self.doc))
        self.assertEqual(self.run_scope()["reason"], "overlapping_source_roles")
        self.assertFalse(self.dest.exists())
        self.dest.mkdir()
        self.assertEqual(self.run_scope()["reason"], "new_private_destination_required")

    def test_config_hard_link_to_declared_database_stops_before_opening_the_database(self):
        self.config.unlink()
        os.link(self.dbfile, self.config)
        receipt = self.run_scope()
        self.assertEqual(receipt["reason"], "unresolved_or_aliased_config_reference")
        self.assertFalse(self.dest.exists())
