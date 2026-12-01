import io
import json
import os
import shutil
import subprocess
import tempfile
import sys
from pathlib import Path
import unittest
import urllib.request
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import runtime_health as h


class Startup(unittest.TestCase):
    def test_native_health_observation_keeps_only_fixed_labels_and_status(self):
        private = b"\nCannot find module '/private/fixture'\ncredential=private-value\n"
        cases = [
            (b"ServeError: \n [cause]: Error: Failed to start server. Is port 32123 in use?", "ServeError LISTEN_FAILED"),
            (b"PlatformError: BadResource: FileSystem.makeDirectory (/private/fixture)\n [cause]: Error: ENOTDIR", "PlatformError ENOTDIR"),
            (b"EffectDrizzleQueryError: Failed query: private SQL\n(cause: SQLiteError: table `private_table` already exists)", "SQLiteError SQLITE_TABLE_EXISTS"),
            (b"effect/sql/SqlError: Failed to execute statement\n  [cause]: SQLiteError: database is locked", "SQLiteError SQLITE_BUSY"),
            (b"private-error: private-value", "Unclassified UNCLASSIFIED"),
            (b"", "Unclassified EMPTY_STDERR"),
        ]
        for data, labels in cases:
            proc = mock.Mock(args=["/private/fixture/opencode", "serve"])
            proc.poll.return_value = 1
            log = io.BytesIO(data + private if data else b"")
            with self.subTest(labels=labels), mock.patch.dict(os.environ, {"SOBOL_RECEIVER_HEALTH_REPORT":"1"}), mock.patch.object(os, "write") as send:
                with self.assertRaises(RuntimeError) as raised:
                    h.read_when_ready(proc, urllib.request.Request("http://127.0.0.1/"), log)
                self.assertNotIn("private", str(raised.exception))
                send.assert_called_once_with(3, (labels + " 1\n").encode())

    def test_rehearsal_classifies_an_actual_fenced_service_before_node_exec(self):
        with tempfile.TemporaryDirectory(prefix="private-fixture-") as temp:
            switch = Path(h.__file__).with_name("runtime_switch.py")
            root = Path(temp) / "installation"
            subprocess.run([sys.executable, "-B", switch, "init", root], check=True, stdout=subprocess.DEVNULL)
            args = [sys.executable, "-B", switch, "serve", root, "--epoch", "2", "--expect", "0" * 64]
            for enabled in ("1", "0"):
                options = {"SOBOL_RUNTIME_START_DIAGNOSTICS": enabled}
                with self.subTest(diagnostic=enabled), mock.patch.dict(os.environ, options), tempfile.TemporaryFile() as log:
                    log.write(b"SOBOL_START_FRAME private-fixture-name.py:77\nSOBOL_START_FRAME runtime_switch.py:7/private\n")
                    log.flush()
                    proc = subprocess.Popen(args, stdout=log, stderr=log)
                    self.assertEqual(proc.wait(timeout=10), 1)
                    with self.assertRaises(RuntimeError) as raised:
                        h.read_when_ready(proc, urllib.request.Request("http://127.0.0.1/"), log)
                    message = str(raised.exception)
                    if enabled == "1":
                        self.assertRegex(message, r"runtime_switch\.py:\d+")
                        self.assertRegex(message, r"recovery\.py:\d+")
                    else:
                        self.assertNotIn("runtime_switch.py:", message)
                    self.assertNotIn("reached packaged Node exec", message)
                    self.assertNotIn("private", message)

    def test_rehearsal_distinguishes_a_process_exiting_after_real_node_exec(self):
        with tempfile.TemporaryDirectory(prefix="private-fixture-") as temp:
            root = Path(temp) / "generation"
            (root / "bin").mkdir(parents=True)
            node = shutil.which("node")
            self.assertIsNotNone(node)
            (root / "bin/node").symlink_to(node)
            entry = root / "components" / h.T3
            entry.parent.mkdir(parents=True)
            entry.write_text("console.error('private-fixture-message'); process.exit(37);\n")
            script = "from pathlib import Path; import sys; from runtime_health import serve; serve(Path(sys.argv[1]), Path(sys.argv[2]), 4444)"
            args = [sys.executable, "-B", "-c", script, root, Path(temp) / "state"]
            with mock.patch.dict(os.environ, {"SOBOL_RUNTIME_START_DIAGNOSTICS": "1"}), tempfile.TemporaryFile() as log:
                proc = subprocess.Popen(args, cwd=Path(h.__file__).parent, stdout=log, stderr=log)
                self.assertEqual(proc.wait(timeout=10), 37)
                with self.assertRaises(RuntimeError) as raised:
                    h.read_when_ready(proc, urllib.request.Request("http://127.0.0.1/"), log)
                self.assertIn("exit 37, reached packaged Node exec", str(raised.exception))
                self.assertNotIn("private", str(raised.exception))

    def test_startup_exit_reports_only_the_process_result_and_recognized_codes(self):
        request = urllib.request.Request("http://127.0.0.1/")
        for status, outcome in ((-9, "signal 9"), (1, "exit 1")):
            with self.subTest(status=status):
                proc = mock.Mock(args=["/private/generation/bin/node", "--private-argument"])
                proc.poll.return_value = status
                log = io.BytesIO(b"x" * 70000 + b" Token secret-value EPERM Cannot find package '@test/module'")
                with self.assertRaises(RuntimeError) as raised:
                    h.read_when_ready(proc, request, log)
                self.assertEqual(str(raised.exception),
                                 f"node exited during health probe ({outcome}, EPERM, missing @test/module)")

    def test_read_retry_but_ambiguous_mutation_is_not_replayed(self):
        process=mock.Mock();process.poll.return_value=None
        api=mock.Mock()
        ok=lambda:io.BytesIO(b'{"ready":true}')
        with mock.patch.object(h.urllib.request,"build_opener",return_value=api),mock.patch.object(h.time,"sleep"):
            api.open.side_effect=[ConnectionResetError(104,"cold socket"),ok()]
            self.assertTrue(h.read_when_ready(process,urllib.request.Request("http://127.0.0.1/"),io.BytesIO())["ready"])
            api.open.reset_mock()
            api.open.side_effect=[ConnectionResetError(104,"uncertain write"),ok()]
            with self.assertRaises(ConnectionResetError):
                h.read_when_ready(process,urllib.request.Request("http://127.0.0.1/",data=b"init"),io.BytesIO())
            self.assertEqual(api.open.call_count,1)
            api.open.side_effect=[ConnectionResetError(104,"lost stable receipt"),ok()]
            self.assertTrue(h.read_when_ready(process,urllib.request.Request("http://127.0.0.1/",data=b"stable"),
                             io.BytesIO(),replayable=True)["ready"])

    def test_restart_whole_private_drill_only_once(self):
        with mock.patch.object(h,"_fresh_drill",side_effect=[ConnectionResetError(104,"reset"),{"ready":True}]) as fresh:
            result=h.drill(Path("/unused"))
            self.assertEqual((fresh.call_count,result["freshRetriesAfterSocketClose"]),(2,1))
        with mock.patch.object(h,"_fresh_drill",side_effect=ValueError("wrong anchor")) as fresh:
            with self.assertRaises(ValueError):
                h.drill(Path("/unused"))
            self.assertEqual(fresh.call_count,1)

    def test_product_serve_preserves_native_provider_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, state = Path(tmp) / "generation", Path(tmp) / "service"
            home, _, env = h.config(root, state, engineering=False)
            self.assertNotIn("OPENCODE_CONFIG_CONTENT", env)
            self.assertNotIn("OPENCODE_DISABLE_MODELS_FETCH", env)
            settings = home / "userdata" / "settings.json"
            adjusted = json.loads(settings.read_bytes())
            adjusted["providerInstances"]["user-driver"] = {
                "driver": "opencode", "enabled": True, "config": {"serverUrl": "http://127.0.0.1:5555"},
            }
            content = json.dumps(adjusted).encode()
            settings.write_bytes(content)
            h.config(root, state, engineering=False)
            self.assertEqual(settings.read_bytes(), content)
            _, _, engineering = h.config(root, Path(tmp) / "qualification")
            self.assertEqual(json.loads(engineering["OPENCODE_CONFIG_CONTENT"])["policies"][0]["effect"], "deny")
