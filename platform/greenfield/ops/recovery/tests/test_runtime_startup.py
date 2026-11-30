import io
import json
import tempfile
import sys
from pathlib import Path
import unittest
import urllib.request
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import runtime_health as h


class Startup(unittest.TestCase):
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
