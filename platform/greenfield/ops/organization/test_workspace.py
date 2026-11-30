"""Exercise the actual Node materializer in a disposable workspace using real Git objects."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import workspace

class WorkspaceTest(unittest.TestCase):
    def test_exact_content_and_mode_isolation_retry_and_drift(self):
        with tempfile.TemporaryDirectory() as root:
            root=Path(root)
            source=root/"source"
            source.mkdir()
            subprocess.run(["git","init","-q",str(source)],check=True)
            script=source/"work.sh"
            script.write_text("echo hello\n")
            script.chmod(0o755)
            subprocess.run(["git","-C",str(source),"add","."],check=True)
            tree=subprocess.check_output(["git","-C",str(source),"write-tree"],text=True).strip()
            files=workspace.checkout(source/".git",tree)
            self.assertEqual(files[0]["mode"],"100755")
            def run(dest):
                return subprocess.run(["node","-e",workspace.INSTALL],cwd=dest,
                                      input=json.dumps(files),capture_output=True,text=True)
            child=root/"child"
            child.mkdir()
            self.assertEqual(run(child).stdout,"verified")
            self.assertEqual(run(child).stdout,"verified")
            self.assertTrue(os.access(child/"work.sh",os.X_OK))
            self.assertEqual((child/"work.sh").read_bytes(),script.read_bytes())
            (child/"work.sh").write_text('changed')
            self.assertNotEqual(run(child).returncode,0)
            self.assertEqual(script.read_text(),"echo hello\n")
            (child/"work.sh").unlink()
            (child/"work.sh").symlink_to(script)
            self.assertNotEqual(run(child).returncode,0)
            self.assertEqual(script.read_text(),"echo hello\n")
