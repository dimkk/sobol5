import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import component_stage as components
from recovery import canonical, digest
import runtime_generation
import runtime_switch as switch
import test_components


class InstallUpdate(unittest.TestCase):
    def setUp(self):
        fixture = test_components.ComponentStage()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.home = fixture.root / "installation"
        self.generations = []
        for name in ("a", "b", "c"):
            generation = fixture.root / ("generation-" + name)
            generation.mkdir(mode=0o700)
            if name == "c":
                # A different application generation carries its own lock, and both
                # receipts must attest the tree selected by that lock.
                pkg = fixture.root / "incompatible-inputs"
                (pkg / "worker").mkdir(parents=True)
                lock = json.loads(fixture.files["candidate.lock.json"].read_bytes())
                lock["sources"]["opencode"]["patchedTree"] = "c" * 40
                (pkg / "candidate.lock.json").write_bytes(canonical(lock))
                (pkg / "worker/image.lock.json").write_bytes(fixture.files["worker-image.lock.json"].read_bytes())
                fixture.pkg = pkg
                fixture.files = components.source_evidence(fixture.demo, pkg)
                fixture.populate()
            components.stage(fixture.demo, fixture.pkg, generation / "components", fixture.anchor)
            (generation / "bin").mkdir()
            (generation / "bin/opencode").symlink_to("../components/" + components.NATIVE_OC)
            (generation / "bin/opencode-fixture").symlink_to("../components/" + components.OC)
            node = generation / "bin/node"
            node.write_text("""#!/usr/bin/python3
import os, sqlite3, sys, time
if sys.argv[1] == "--version":
    print("v1.0.0")
    raise SystemExit
db = sqlite3.connect(os.environ["T3CODE_HOME"] + "/userdata/statev2.sqlite")
db.execute("CREATE TABLE IF NOT EXISTS facts(generation TEXT)")
db.execute("INSERT INTO facts VALUES (?)", (GEN,))
db.commit()
open(os.environ["HOME"] + "/ready", "w").write(GEN)
time.sleep(45)
""".replace("GEN", repr(name)))
            node.chmod(0o500)
            manifest = generation / "runtime.json"
            manifest.write_bytes(canonical({"schema":runtime_generation.SCHEMA, "node":"1.0.0",
                "componentAnchor":fixture.anchor, "modules":0, "closure":runtime_generation.fingerprints(generation)}))
            self.generations.append((generation, digest(manifest)))
        self.assertEqual(switch.init(self.home), {"epoch":0, "anchor":None})

    def start(self, n, epoch):
        generation, anchor = self.generations[n]
        ready = self.home / "state/ready"
        ready.unlink(missing_ok=True)
        proc = subprocess.Popen([sys.executable, "-B", HERE / "runtime_switch.py", "serve", self.home,
                                "--epoch",str(epoch),"--expect",anchor], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.stop, proc)
        for _ in range(100):
            if ready.exists():
                return proc
            if proc.poll() is not None:
                self.fail(proc.communicate()[1].decode())
            time.sleep(.03)
        self.fail("controlled foreground process did not start")

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
        proc.communicate(timeout=4)

    def test_upgrade_rollback_retries_and_live_writer_keep_new_facts(self):
        a, b, incompatible = self.generations
        first = switch.select(self.home,*a,0)
        app = self.start(0,1)
        with self.assertRaises(BlockingIOError):
            switch.select(self.home,*b,1)
        self.stop(app)
        unchanged = (self.home / "state/t3/userdata/settings.json").read_bytes()
        def fail_before(phase):
            if phase == "before_switch":
                raise InterruptedError
        with self.assertRaises(InterruptedError):
            switch.select(self.home,*b,1,fail_before)
        self.assertEqual(switch.status(self.home), first)
        def fail_after(phase):
            if phase == "after_switch":
                raise InterruptedError
        with self.assertRaises(InterruptedError):
            switch.select(self.home,*b,1,fail_after)
        self.assertEqual(switch.select(self.home,*b,1)["epoch"],2)
        self.stop(self.start(1,2))
        with self.assertRaisesRegex(ValueError,"compatibility"):
            switch.select(self.home,*incompatible,2)
        with self.assertRaisesRegex(ValueError,"stale"):
            switch.select(self.home,*a,0)
        db_path = self.home / "state/t3/userdata/statev2.sqlite"
        inode = db_path.stat().st_ino
        self.assertEqual(switch.select(self.home,*a,2)["epoch"],3)
        self.stop(self.start(0,3))
        self.assertEqual(db_path.stat().st_ino, inode)
        self.assertEqual((self.home / "state/t3/userdata/settings.json").read_bytes(), unchanged)
        with sqlite3.connect(db_path) as db:
            self.assertEqual(db.execute("SELECT * FROM facts ORDER BY rowid").fetchall(),[("a",),("b",),("a",)])
        with self.assertRaisesRegex(ValueError,"fenced"):
            switch.start(self.home,1,a[1],12345)

    def test_wrong_anchor_and_tamper_leave_selection_unchanged(self):
        a,b,_ = self.generations
        first = switch.select(self.home,*a,0)
        with self.assertRaisesRegex(ValueError,"trusted digest"):
            switch.select(self.home,b[0],"0"*64,1)
        p = b[0]/"bin/node"
        p.chmod(0o700)
        p.write_text("#!/bin/sh\nexit 1\n")
        with self.assertRaisesRegex(ValueError,"integrity"):
            switch.select(self.home,*b,1)
        self.assertEqual(switch.status(self.home),first)
