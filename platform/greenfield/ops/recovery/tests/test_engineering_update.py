import base64
import fcntl
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engineering_update as update
from recovery import canonical, digest
from runtime_generation import fingerprints


class PinnedTransitions(unittest.TestCase):
    def test_multi_profile_installers_are_explicitly_supported(self):
        self.assertSetEqual(update.MULTI_PROFILE_PREDECESSORS, {
            "521c395061892b9fa2ed9e64c83d6f8fe985014034fa21dcfc3106c038c65c65",
            "b81273357e23ad6e7f1bf2df3d231ee36a60f81436cef1c7f39fd7f2d613828f",
            "7a99875f17e431e257ac7c33983c69cc170c4f212d60480600d105b281b9c2fb",
            "f284951b8c34c9dfacad8fa30b173889622f04f6ef94786ea87ae5bdf91b08d6",
            "d454a8bbd4334924ba84c680b7b74616e585ba4aace32d7654848408c333b69f",
        })
        self.assertLessEqual(update.MULTI_PROFILE_PREDECESSORS, update.PREDECESSORS)


class Update(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.kit, self.app = root / "kit", root / "app"
        self.state = self.app / "state"
        self.hermes = self.state / "hermes"
        for path in (self.kit, self.app, self.state, self.hermes):
            path.mkdir(mode=0o700)
        self.runtime = self.app / "runtime"
        self.shim = self.hermes / "sobol_hermes.py"
        self.py = self.hermes / ".venv/bin/python"
        self.py.parent.mkdir(parents=True)
        self.py.symlink_to(sys.executable)
        self.put(self.shim, b"prior")
        self.put(self.hermes / "profile.json", canonical({"model": None}))
        self.put(self.hermes / "t3-provider.json", canonical({"providerInstances": {"sobol-hermes": {
            "driver": "acpRegistry", "displayName": "Hermes Agent", "enabled": False, "usageAccess": "denied",
            "config": {"source": "local", "commandPath": str(self.py), "commandArgs": ["-I", "-B", str(self.shim)]}}}}))
        self.release = {"shim": digest(self.shim), "profile": digest(self.hermes / "profile.json")}
        self.put(self.hermes / "release.json", canonical(self.release))
        old = self.build(self.app, self.shim)
        prior = digest(self.app / "distribution.json")
        self.enterContext(mock.patch.object(update, "PREDECESSORS", frozenset({prior, "0" * 64})))
        self.put(self.runtime / "runtime.json", canonical({**old, "hermes": self.release}))
        self.put(self.app / "sobol", update.launcher(digest(self.runtime / "runtime.json")))
        adapter = self.kit / "hermes/sobol_hermes.py"
        adapter.parent.mkdir()
        self.put(adapter, b"next")
        self.build(self.kit, adapter)
        self.enterContext(mock.patch.object(update, "NATIVE_TRANSITION",
            (digest(self.runtime / "bin/opencode"), digest(self.kit / "runtime/bin/opencode"))))

    @staticmethod
    def put(path, data):
        path.write_bytes(data)
        path.chmod(0o600)

    def build(self, root, adapter):
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        self.put(runtime / "version", adapter.read_bytes())
        (runtime / "bin").mkdir(mode=0o700)
        native = runtime / "bin/opencode"
        self.put(native, b"engine-" + adapter.read_bytes())
        native.chmod(0o500)
        record = {"schema": "sobol.engineering-install/v1", "releaseQualified": False,
                  "nativeOpenCodeSha256": digest(native),
                  "closure": fingerprints(runtime), "sources": {"sources": {"opencode": "same"}},
                  "hermesFiles": {"install.py": "same", "sobol_hermes.py": digest(adapter)}}
        self.put(root / "distribution.json", canonical(record))
        return record

    def change(self, **kw):
        def unpack(target):
            shutil.copytree(self.kit / "runtime", target)
            return json.loads((self.kit / "distribution.json").read_bytes())
        return update.change(self.app, self.kit, unpack, **kw)

    def test_roundtrip_preserves_state_and_retry_is_safe(self):
        self.put(self.state / "preserved", b"fact")
        for rollback, expected in ((False, b"next"), (False, b"next"), (True, b"prior"), (False, b"next")):
            self.change(rollback=rollback)
            self.assertEqual(self.shim.read_bytes(), expected)
            self.assertEqual((self.runtime / "version").read_bytes(), expected)
            self.assertEqual((self.runtime / "bin/opencode").read_bytes(), b"engine-" + expected)
            self.assertEqual((self.state / "preserved").read_bytes(), b"fact")

    def test_switches_preserve_migrated_history_and_the_ledger(self):
        db = self.state / "t3/userdata/statev2.sqlite"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(db)
        try:
            conn.executescript("""
                CREATE TABLE orchestration_events(x);
                CREATE TABLE sobol_bindings(x);
                CREATE TABLE sobol_control_commits(seq INTEGER PRIMARY KEY, branch TEXT, operation TEXT);
                CREATE TABLE effect_sql_migrations(migration_id INTEGER PRIMARY KEY, name TEXT);
                INSERT INTO sobol_control_commits VALUES (1, 'main', 'native.observe');
            """)
            self.change()
            # Simulate the first candidate startup. The installer must never alter these rows.
            conn.executescript("""
                CREATE INDEX sobol_control_ordinal_only ON sobol_control_commits(branch,seq)
                    WHERE operation IN ('native.observe','legacy.observe');
                INSERT INTO effect_sql_migrations VALUES (158, 'SobolOfficeHistoryIndex');
                INSERT INTO sobol_control_commits VALUES (2, 'main', 'legacy.observe');
            """)
        finally:
            conn.close()
        after_start = digest(db)
        for rollback in (True, False):
            self.change(rollback=rollback)
            self.assertEqual(digest(db), after_start)

    def test_native_pin_is_mandatory_even_with_a_matching_distribution(self):
        manifest = self.kit / "distribution.json"
        record = json.loads(manifest.read_bytes())
        binary = self.kit / "runtime/bin/opencode"
        binary.unlink()
        self.put(binary, b"unreviewed")
        binary.chmod(0o500)
        record["nativeOpenCodeSha256"] = digest(binary)
        record["closure"] = fingerprints(self.kit / "runtime")
        self.put(manifest, canonical(record))
        with self.assertRaisesRegex(ValueError, "unsupported OpenCode"):
            self.change()
        self.assertFalse((self.app / "retained").exists())
        self.assertEqual((self.runtime / "bin/opencode").read_bytes(), b"engine-prior")

    def test_other_native_dependencies_are_immutable(self):
        manifest = self.kit / "distribution.json"
        original = json.loads(manifest.read_bytes())
        for kind in ("files", "links", "directories"):
            record = json.loads(canonical(original))
            if kind == "directories":
                record["closure"][kind].append("worker/new")
            else:
                record["closure"][kind]["worker/new"] = "new"
            with self.assertRaisesRegex(ValueError, "native dependency update"):
                update.compatible(json.loads((self.runtime / "runtime.json").read_bytes()),
                                  {**record, "hermes": {**self.release,"shim":record["hermesFiles"]["sobol_hermes.py"]}},
                                  digest(self.app / "distribution.json"))

    def test_updating_the_app_cannot_add_other_hermes_profiles(self):
        target = json.loads((self.kit / "distribution.json").read_bytes())
        target["hermes"] = {**self.release, "shim": target["hermesFiles"]["sobol_hermes.py"],
                            "profiles": [{"model": "extra", "effort": "high"}]}
        with self.assertRaisesRegex(ValueError, "profile change"):
            update.compatible(json.loads((self.runtime / "runtime.json").read_bytes()), target,
                              digest(self.app / "distribution.json"))

    def test_multi_profile_pair_preserves_each_profile_and_the_same_executable(self):
        previous = digest(self.app / "distribution.json")
        self.put(self.hermes / "profile.json", canonical({"model": "local", "effort": "low"}))
        provider = self.hermes / "t3-provider.json"
        data = json.loads(provider.read_bytes())
        primary = data["providerInstances"]["sobol-hermes"]
        primary["enabled"] = True
        primary["config"]["customModels"] = ["local"]
        self.put(provider, canonical(data))
        release = {**self.release, "profile": digest(self.hermes / "profile.json"),
                   "profiles": [{"model": "local", "effort": "high"}]}
        self.put(self.hermes / "release.json", canonical(release))
        old = json.loads((self.app / "distribution.json").read_bytes())
        self.put(self.runtime / "runtime.json", canonical({**old, "hermes": release}))
        self.put(self.app / "sobol", update.launcher(digest(self.runtime / "runtime.json")))
        prior = old["nativeOpenCodeSha256"]
        candidate = self.kit / "runtime"
        self.put(self.kit / "hermes/sobol_hermes.py", self.shim.read_bytes())
        with mock.patch.object(update, "MULTI_PROFILE_PREDECESSORS", {previous}), \
                mock.patch.object(update, "NATIVE_TRANSITION", ("0" * 64, prior)):
            self.put(self.kit / "distribution.json", canonical({**old, "closure": fingerprints(candidate)}))
            with self.assertRaisesRegex(ValueError, "unsupported OpenCode"):
                self.change()
            binary = candidate / "bin/opencode"
            binary.unlink()
            shutil.copy2(self.runtime / "bin/opencode", binary)
            self.put(self.kit / "distribution.json", canonical({**old, "closure": fingerprints(candidate)}))
            for rollback in (False, True, False):
                self.change(rollback=rollback)
                self.assertEqual(digest(self.runtime / "bin/opencode"), prior)
                self.assertEqual((self.hermes / "release.json").read_bytes(), canonical(release))
                self.assertEqual(len(update.hermes_providers(self.hermes)), 2)

    def test_interruption_requires_same_direction(self):
        for rollback, stage in ((False, "after_exchange"), (True, "before_launcher")):
            def fault(point):
                if point == stage:
                    raise RuntimeError("interrupted")
            with self.assertRaises(RuntimeError):
                self.change(rollback=rollback, fault=fault)
            with self.assertRaisesRegex(ValueError, "retry the original"):
                self.change(rollback=not rollback)
            self.change(rollback=rollback)

    def test_multi_profile_pair_cannot_drop_or_reorder_entries(self):
        old = json.loads((self.runtime / "runtime.json").read_bytes())
        profiles = [{"model": "local", "effort": effort} for effort in ("medium", "high")]
        old["hermes"]["profiles"] = profiles
        for revised in (profiles[:1], profiles[::-1]):
            target = {**old, "hermes": {**old["hermes"], "profiles": revised}}
            for prior in update.MULTI_PROFILE_PREDECESSORS:
                with self.subTest(distribution=prior), self.assertRaisesRegex(ValueError, "profile change"):
                    update.compatible(old, target, prior)

    def test_failed_flush_never_publishes_staged_application(self):
        original = update.flush
        for failed in ("version", "runtime"):
            def flush(path):
                if path.name == failed:
                    raise OSError("flush failed")
                original(path)
            with mock.patch.object(update, "flush", flush), self.assertRaisesRegex(OSError, "flush failed"):
                self.change()
            self.assertFalse((self.app / "retained").exists())
            self.assertEqual(self.shim.read_bytes(), b"prior")
            self.assertEqual((self.runtime / "version").read_bytes(), b"prior")
        self.change()
        self.assertEqual(self.shim.read_bytes(), b"next")

    def test_live_or_active_refused(self):
        fd = os.open(self.state, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.change()
        finally:
            os.close(fd)
        db = self.state / "t3/userdata/statev2.sqlite"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(db)
        conn.executescript("""CREATE TABLE orchestration_events(x); CREATE TABLE sobol_bindings(x);
          CREATE TABLE orchestration_v2_projection_runs(status);
          INSERT INTO orchestration_v2_projection_runs VALUES ('running');""")
        conn.close()
        with self.assertRaisesRegex(ValueError, "active runs"):
            self.change()
        self.assertFalse((self.app / "retained").exists())

    def test_reject_modified_retained_application(self):
        self.change()
        (self.app / "retained/runtime/version").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "application changed"):
            self.change(rollback=True)
        self.assertEqual(self.shim.read_bytes(), b"next")

    def test_existing_pair_cannot_be_replaced_by_a_third_build(self):
        self.change()
        retained = self.app / "retained/runtime/runtime.json"
        before = digest(retained)
        allowed = {digest(path / "distribution.json") for path in (self.app, self.kit)}
        unrelated = self.app.parent / "third"
        unrelated.mkdir()
        self.put(unrelated / "distribution.json", b"unrelated")
        with mock.patch.object(update, "PREDECESSORS", frozenset(allowed)):
            with self.assertRaisesRegex(ValueError, "unexpected retained application"):
                update.change(self.app, unrelated, None)
        self.assertEqual(digest(retained), before)
        self.change(rollback=True)
        self.assertEqual(self.shim.read_bytes(), b"prior")

    def test_unknown_predecessor_cannot_be_upgraded(self):
        with mock.patch.object(update, "PREDECESSORS", frozenset({"0" * 64, "1" * 64})):
            with self.assertRaisesRegex(ValueError, "unsupported application pair"):
                self.change()
        self.assertFalse((self.app / "retained").exists())

    def test_reserved_work_or_pending_charge_blocks_switch(self):
        db = self.state / "t3/userdata/statev2.sqlite"
        db.parent.mkdir(parents=True)
        conn = sqlite3.connect(db)
        try:
            conn.executescript("""CREATE TABLE orchestration_events(x); CREATE TABLE sobol_bindings(x);
              CREATE TABLE sobol_control_activations(status); INSERT INTO sobol_control_activations VALUES ('ready');
              CREATE TABLE sobol_control_charges(settlement); INSERT INTO sobol_control_charges VALUES (NULL);""")
            with self.assertRaisesRegex(ValueError, "pause active"):
                self.change()
            conn.executescript("UPDATE sobol_control_activations SET status='cancelled';")
            with self.assertRaisesRegex(ValueError, "outstanding usage"):
                self.change()
        finally:
            conn.close()
        self.assertFalse((self.app / "retained").exists())

    def test_profile_change_is_not_an_upgrade(self):
        (self.hermes / "profile.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.change()
        self.assertEqual(self.shim.read_bytes(), b"prior")

    def test_owner_verifier_set_stays_identical_across_switches(self):
        verifier = self.runtime / "verifier.pem"
        keys = b"".join(b"-----BEGIN PUBLIC KEY-----\n" +
                        base64.b64encode(bytes.fromhex("302a300506032b6570032100") + bytes([i]) * 32) +
                        b"\n-----END PUBLIC KEY-----\n" for i in (3, 5))
        self.put(verifier, keys)
        manifest = self.runtime / "runtime.json"
        record = json.loads(manifest.read_bytes())
        record["verifierSha256"] = digest(verifier)
        record["closure"] = fingerprints(self.runtime)
        self.put(manifest, canonical(record))
        self.put(self.app / "sobol", update.launcher(digest(manifest)))
        for rollback in (False, True):
            self.change(rollback=rollback)
            self.assertEqual(verifier.read_bytes(), keys)
            self.assertEqual(json.loads(manifest.read_bytes())["verifierSha256"], record["verifierSha256"])
