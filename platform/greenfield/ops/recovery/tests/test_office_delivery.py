import functools
import hashlib
import http.server
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import runtime_health
import verify_toolkit


class InstalledOperatorToolkit(unittest.TestCase):
    def test_authenticated_worker_and_capture_before_offline_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = {}
            profiles = {
                "tools": ("runtime_generation.py", "runtime_health.py", "component_stage.py", "recovery.py"),
                "worker": ("worker.py", "worker_capture.py", "image.lock.json"),
            }
            for directory, names in profiles.items():
                (root / directory).mkdir()
                for name in names:
                    content = name.encode()
                    path = Path(directory) / name
                    (root / path).write_bytes(content)
                    files[str(path)] = [hashlib.sha256(content).hexdigest(), name == "worker.py"]
            manifest = json.dumps({"closure": {"files": files}}).encode()
            (root / "runtime.json").write_bytes(manifest)
            anchor = hashlib.sha256(manifest).hexdigest()
            verify_toolkit.verify(root, anchor)
            capture = root / "worker/worker_capture.py"
            capture.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "worker operator digest"):
                verify_toolkit.verify(root, anchor)
            capture.unlink()
            with self.assertRaisesRegex(ValueError, "frozen generation inventory"):
                verify_toolkit.verify(root, anchor)

    def test_historical_profiles_and_portable_generation_match_their_exact_inventory(self):
        names = ["runtime_generation.py", "runtime_health.py", "component_stage.py", "recovery.py",
                 "runtime_switch.py", "runtime_upgrade_drill.py", "native_inference.py", "portable.py"]
        for size in (4, 6, 7, 8):
            with self.subTest(size=size), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                tools = root / "tools"
                tools.mkdir()
                files = {}
                for name in names[:size]:
                    data = name.encode()
                    (tools / name).write_bytes(data)
                    files["tools/" + name] = [hashlib.sha256(data).hexdigest(), False]
                manifest = json.dumps({"closure": {"files": files}}).encode()
                (root / "runtime.json").write_bytes(manifest)
                anchor = hashlib.sha256(manifest).hexdigest()
                verify_toolkit.verify(root, anchor)
                (tools / "unlisted.py").write_text("other bytes")
                with self.assertRaisesRegex(ValueError, "unexpected operator toolkit"):
                    verify_toolkit.verify(root, anchor)
                (tools / "unlisted.py").unlink()
                member = tools / names[size - 1]
                member.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "digest mismatch"):
                    verify_toolkit.verify(root, anchor)
                member.unlink()
                with self.assertRaisesRegex(ValueError, "toolkit"):
                    verify_toolkit.verify(root, anchor)


class ServedAssets(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.components = self.root / "components"
        self.prefix = Path(runtime_health.T3).parent / "client"
        self.client = self.components / self.prefix
        (self.client / ".vite").mkdir(parents=True)
        self.files = {"index.html": b"<title>Office</title>", "entry.js": b"entry",
                      "office.js": b"office", "space.js": b"scene", "office.css": b"css"}
        for name, content in self.files.items():
            (self.client / name).write_bytes(content)
        self.manifest = {"index.html": {"file": "entry.js", "dynamicImports": ["src/office/OfficePage.tsx"]},
                         "src/office/OfficePage.tsx": {"file": "office.js", "isDynamicEntry": True,
                             "dynamicImports": ["src/office/Space.tsx"], "css": ["office.css"]},
                         "src/office/Space.tsx": {"file": "space.js", "isDynamicEntry": True}}
        self.manifest_path = self.client / ".vite/manifest.json"
        self.manifest_path.write_text(json.dumps(self.manifest))
        qualified = {str(self.prefix / k): hashlib.sha256(v).hexdigest() for k, v in self.files.items()}
        (self.components / "subject.json").write_text(json.dumps({"qualifiedOutputs": qualified}))

        class Fallback(http.server.SimpleHTTPRequestHandler):
            def do_GET(self):
                if not Path(self.translate_path(self.path)).is_file():
                    self.path = "/index.html"
                super().do_GET()

            def log_message(self, *args):
                pass

        handler = functools.partial(Fallback, directory=self.client)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.port = server.server_port

    def test_exact_served_bytes_and_spa_fallback(self):
        result = runtime_health.check_office_assets(self.root, self.port)
        self.assertEqual(set(result), {"/office", "/entry.js", "/office.js", "/space.js", "/office.css"})
        (self.client / "space.js").unlink()
        with self.assertRaisesRegex(ValueError, "served bytes differ for space.js"):
            runtime_health.check_office_assets(self.root, self.port)

    def test_orphan_scene_is_rejected_even_when_chunk_exists(self):
        del self.manifest["src/office/OfficePage.tsx"]["dynamicImports"]
        self.manifest_path.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(ValueError, "cannot reach src/office/Space.tsx"):
            runtime_health.check_office_assets(self.root, self.port)
