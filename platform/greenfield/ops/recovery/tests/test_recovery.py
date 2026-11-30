import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import recovery


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.root / "active.sqlite"
        self.lock = HERE.parents[1] / "candidate.lock.json"
        self.src = sqlite3.connect(self.db)
        self.addCleanup(self.src.close)
        self.src.execute("PRAGMA journal_mode=WAL")
        self.src.execute("PRAGMA wal_autocheckpoint=0")
        self.src.executescript("""
          CREATE TABLE orchestration_events(event_id TEXT PRIMARY KEY, payload BLOB);
          CREATE TABLE sobol_bindings(work_order_id TEXT PRIMARY KEY);
          CREATE TABLE outstanding(row_id TEXT PRIMARY KEY, cents INTEGER);
          INSERT INTO orchestration_events VALUES ('old', x'007fff');
          INSERT INTO sobol_bindings VALUES ('order-1');
          INSERT INTO outstanding VALUES ('uncertain', 125);
        """)
        self.store = self.root / "kits"
        self.out = self.root / "quarantine"

    def retain(self):
        return recovery.retain(self.db, self.lock, self.store)["anchor"]

    def cli(self, runner, *args, ok=True):
        result = subprocess.run([sys.executable, "-I", str(runner), *map(str, args)], cwd=self.root,
                                capture_output=True, text=True, env={"PATH": os.defpath})
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return json.loads(result.stdout) if ok else None

    def test_cli_wal_recovery_after_source_disappears(self):
        self.assertGreater((self.root / "active.sqlite-wal").stat().st_size, 0)
        evidence = self.cli(HERE / "recovery.py", "retain", self.db, self.lock, self.store)
        anchor = evidence["anchor"]
        self.assertEqual(self.retain(), anchor)
        self.src.close()
        self.db.unlink()
        copied = self.root / "offhost-kit"
        shutil.copytree(self.store / anchor, copied)
        shutil.rmtree(self.store)
        # Bootstrap from an independently anchored manifest before running the retained entrypoint.
        self.assertEqual(hashlib.sha256((copied / "manifest.json").read_bytes()).hexdigest(), anchor)
        files = json.loads((copied / "manifest.json").read_bytes())["files"]
        self.assertEqual(hashlib.sha256((copied / "recovery.py").read_bytes()).hexdigest(), files["recovery.py"])
        for _ in range(2):
            result = self.cli(copied / "recovery.py", "restore", copied, self.out, "--expect", anchor)
            self.assertEqual(result["activation"], "quarantined")
        with recovery.closed_database(self.out / "statev2.sqlite") as db:
            self.assertEqual(db.execute("SELECT * FROM orchestration_events").fetchall(), [("old", b"\x00\x7f\xff")])
            self.assertEqual(db.execute("SELECT * FROM outstanding").fetchall(), [("uncertain", 125)])
        self.assertFalse((self.out / "statev2.sqlite").stat().st_mode & 0o222)

    def test_new_fact_cannot_be_rewound(self):
        old = self.retain()
        self.src.execute("INSERT INTO orchestration_events VALUES ('new', 'accepted')")
        self.src.commit()
        new = self.retain()
        self.assertNotEqual(old, new)
        recovery.restore(self.store / new, new, self.out)
        with self.assertRaisesRegex(ValueError, "destination conflict"):
            recovery.restore(self.store / old, old, self.out)
        self.assertEqual(self.src.execute("SELECT count(*) FROM orchestration_events").fetchone()[0], 2)
        self.assertEqual(recovery.inspect_db(self.out / "statev2.sqlite")["event_rows"], 2)
        with self.assertRaises((OSError, ValueError)):
            recovery.restore(self.store / old, old, self.db)
        self.assertEqual(recovery.digest(self.out / "statev2.sqlite"),
                         recovery.digest(self.store / new / "statev2.sqlite"))

    def test_wrong_anchor_or_tampered_restore(self):
        anchor = self.retain()
        kit = self.store / anchor
        self.cli(HERE / "recovery.py", "restore", kit, self.out, "--expect", "0" * 64, ok=False)
        self.assertFalse(self.out.exists())
        lock = kit / "candidate.lock.json"
        lock.chmod(0o600)
        lock.write_bytes(b"{}")
        self.cli(HERE / "recovery.py", "verify", kit, "--expect", anchor, ok=False)
        self.assertFalse(self.out.exists())

    def test_retries_check_quarantine_permissions_and_aliases(self):
        anchor = self.retain()
        kit = self.store / anchor
        recovery.restore(kit, anchor, self.out)
        image = self.out / "statev2.sqlite"
        image.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "permissions or ownership"):
            recovery.restore(kit, anchor, self.out)
        self.assertEqual(image.stat().st_mode & 0o777, 0o600)
        image.chmod(0o400)
        self.out.chmod(0o750)
        with self.assertRaisesRegex(ValueError, "not a private quarantine"):
            recovery.restore(kit, anchor, self.out)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o750)
        self.out.chmod(0o700)
        alias = self.root / "unexpected alias"
        os.link(image, alias)
        with self.assertRaisesRegex(ValueError, "permissions or ownership"):
            recovery.restore(kit, anchor, self.out)
        self.assertEqual(image.stat().st_nlink, 2)

    def test_restore_interruption_then_concurrent_retries(self):
        anchor = self.retain()
        kit = self.store / anchor
        with mock.patch.object(recovery, "publish", side_effect=OSError("simulated interruption")):
            with self.assertRaises(OSError):
                recovery.restore(kit, anchor, self.out)
        self.assertFalse(self.out.exists())
        with concurrent.futures.ThreadPoolExecutor(4) as executor:
            answers = list(executor.map(lambda _: recovery.restore(kit, anchor, self.out), range(4)))
        self.assertEqual(len({json.dumps(r) for r in answers}), 1)
        self.assertEqual(recovery.inspect_db(self.out / "statev2.sqlite")["binding_rows"], 1)

    def test_reject_wrong_schema_symlink_and_modified_destination(self):
        unrelated = self.root / "unrelated.sqlite"
        with sqlite3.connect(unrelated) as db:
            db.execute("CREATE TABLE other(id INTEGER)")
        with self.assertRaisesRegex(ValueError, "expected a T3 database"):
            recovery.retain(unrelated, self.lock, self.store)
        self.assertFalse(any(self.store.iterdir()))
        anchor = self.retain()
        kit = self.store / anchor
        self.out.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "destination conflict"):
            recovery.restore(kit, anchor, self.out)
        self.out.rmdir()
        self.out.symlink_to(self.root)
        with self.assertRaises(ValueError):
            recovery.restore(kit, anchor, self.out)
        self.out.unlink()
        recovery.restore(kit, anchor, self.out)
        image = self.out / "statev2.sqlite"
        image.chmod(0o600)
        image.write_bytes(b"unrelated data")
        image.chmod(0o400)
        with self.assertRaisesRegex(ValueError, "destination conflict"):
            recovery.restore(kit, anchor, self.out)
        self.assertEqual(image.read_bytes(), b"unrelated data")


if __name__ == "__main__":
    unittest.main()
