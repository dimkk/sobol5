import io
import sys
from pathlib import Path
import unittest
import urllib.request
from unittest import mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import runtime_health as h


class Startup(unittest.TestCase):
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
