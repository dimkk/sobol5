import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from controller import prepare

class ControllerTest(unittest.TestCase):
    def test_separate_owner_identity_and_limited_actions(self):
        with tempfile.TemporaryDirectory() as temp:
            target=Path(temp)/"worker.py"
            with patch.dict(os.environ,{"SOBOL_WORKER_TOKEN":"synthetic-token","HOME":"/engine-owner"}):
                self.assertEqual(prepare(target),prepare(target))
            source=target.read_text()
            self.assertNotIn("synthetic-token",source)
            self.assertIn("/engine-owner",source)
            denied=subprocess.run(["/usr/bin/python3","-I",str(target),"prepare"],capture_output=True)
            self.assertNotEqual(denied.returncode,0)
            self.assertIn(b"requires an admitted action",denied.stderr)
            self.assertEqual(target.stat().st_mode & 0o777,0o600)
            with patch.dict(os.environ,{"HOME":"/another-owner"}):
                with self.assertRaises(ValueError): prepare(target)
