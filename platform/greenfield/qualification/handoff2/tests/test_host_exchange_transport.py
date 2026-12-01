"""The peer ZIP may become readable just after its immutable metadata appears."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import host_exchange as exchange


class PeerTransport(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.packed = self.root / "payload.zip"
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("target.json", b'{"value":1}')
        self.body = output.getvalue()
        self.meta = {"id": 13, "name": "h2-cutover-target-2", "expired": False, "workflow_run": {"id": 17},
                     "size_in_bytes": len(self.body), "digest": "sha256:" + hashlib.sha256(self.body).hexdigest()}
        self.routes = []
        self.remaining = []
        self.clock = 10
        self.sleep = self.enterContext(patch.object(exchange.time, "sleep", side_effect=self.advance))
        self.enterContext(patch.object(exchange.time, "monotonic", side_effect=lambda: self.clock))
        self.command = self.enterContext(patch.object(exchange.subprocess, "run", side_effect=self.gh))

    def advance(self, delay):
        self.clock += delay

    def gh(self, args, *, stdout, stderr, timeout):
        self.routes.append(args)
        self.assertEqual(args, ["gh", "api", "repos/example/sobol/actions/artifacts/13/zip"])
        self.assertEqual(stderr, subprocess.PIPE)
        self.assertTrue(0 < timeout <= 120)
        result = self.remaining.pop(0)
        if result == "timeout":
            stdout.write(b"abandoned partial transfer")
            self.clock += timeout
            raise subprocess.TimeoutExpired(args, timeout)
        status, content, message = result
        stdout.write(content)
        return subprocess.CompletedProcess(args, status, stderr=message)

    def test_receive_retries_same_original_and_discards_partial_file(self):
        self.remaining = [(1, b"x"*256, b"gh: Not Found (HTTP 404)"), (0, self.body, b"")]
        wrong_run = dict(self.meta, id=22, workflow_run={"id": 18})
        other_attempt = dict(self.meta, id=23, name="h2-cutover-target-1")
        response = json.dumps({"artifacts": [wrong_run, other_attempt, self.meta]}).encode()
        destination = self.root/"exchange/in"
        destination.mkdir(parents=True)
        env = {"GITHUB_RUN_ID": "17", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_REPOSITORY": "example/sobol", "CUTOVER_SURFACE": ""}
        with patch.dict(os.environ, env), patch.object(exchange, "gh_api", return_value=response) as list_original:
            exchange.receive_artifact(self.root, "target")
        self.assertEqual((destination/"target.json").read_bytes(), b'{"value":1}')
        list_original.assert_called_once_with("repos/example/sobol/actions/runs/17/artifacts?per_page=100&name=h2-cutover-target-2")
        self.assertEqual(len(self.routes), 2)
        self.sleep.assert_called_once_with(1)

    def test_transient_http_network_and_timeout(self):
        for fault in ((1, b"", b"gh: rate limited (HTTP 429)"), (1, b"", b"gh: Bad Gateway (HTTP 502)"),
                      (1, b"", b"read tcp: connection reset by peer"), "timeout"):
            with self.subTest(fault=fault):
                self.sleep.reset_mock()
                self.remaining = [fault, (0, self.body, b"")]
                exchange.download_peer_artifact("example/sobol", self.meta, self.packed)
                self.assertEqual(self.packed.read_bytes(), self.body)
                self.sleep.assert_called_once_with(1)

    def test_permanent_errors_and_invalid_download_do_not_retry(self):
        for status in (401, 403, 410, 422):
            self.remaining = [(1, b"", f"gh: error (HTTP {status})".encode())]
            with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, f"HTTP {status}"):
                exchange.download_peer_artifact("example/sobol", self.meta, self.packed)
        self.remaining = [(1, b"", b"x509: certificate signed by unknown authority")]
        with self.assertRaisesRegex(RuntimeError, "gh exit"):
            exchange.download_peer_artifact("example/sobol", self.meta, self.packed)
        for value, error in ((self.body[:-1], "size"), (self.body[:-1] + bytes([self.body[-1]^1]), "digest")):
            self.remaining = [(0, value, b"")]
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                exchange.download_peer_artifact("example/sobol", self.meta, self.packed)
        self.sleep.assert_not_called()

    def test_attempt_and_time_caps(self):
        error = (1, b"", b"gh: Not Found (HTTP 404)")
        self.remaining = [error]*7
        with self.assertRaisesRegex(RuntimeError, "HTTP 404"):
            exchange.download_peer_artifact("example/sobol", self.meta, self.packed)
        self.assertEqual(self.command.call_count, 7)
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [1,2,4,8,15,20])
        self.sleep.reset_mock()
        self.command.reset_mock()
        self.remaining = ["timeout", "timeout"]
        started = self.clock
        with self.assertRaisesRegex(RuntimeError, "network timeout"):
            exchange.download_peer_artifact("example/sobol", self.meta, self.packed)
        self.assertEqual(self.command.call_count, 2)
        self.sleep.assert_called_once_with(1)
        self.assertEqual(self.clock - started, 180)

    def test_invalid_immutable_coordinates_do_not_download(self):
        for field, value in (("id", True), ("id", 0), ("size_in_bytes", 0), ("digest", "unknown")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                exchange.download_peer_artifact("example/sobol", {**self.meta, field:value}, self.packed)
        self.command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
