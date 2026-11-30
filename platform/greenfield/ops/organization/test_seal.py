from pathlib import Path
import subprocess
import tempfile
import unittest

from seal import git_tree, attest
from freeze import collect
from workspace import checkout

class SealTest(unittest.TestCase):
    def test_tree_from_closed_directory_and_immutable_host_receipt(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            repo=root/"objects.git"
            subprocess.run(["git","init","--bare","-q",str(repo)],check=True)
            files=root/"work"
            files.mkdir()
            (files/"nested").mkdir()
            script=files/"nested"/"script"
            script.write_bytes(b"original")
            script.chmod(0o755)
            a=git_tree(repo,collect(files))
            script.write_bytes(b"edited")
            b=git_tree(repo,collect(files))
            self.assertNotEqual(a,b)
            self.assertEqual(checkout(repo,a)[0]["mode"],"100755")
            self.assertEqual(checkout(repo,b)[0]["data"],"ZWRpdGVk")
            body={"schema":"sobol.host-seal.v1","command":{"branch":"base","request":"seal"},"frozenDigest":"a"*64}
            attest(root,body)
            attest(root,body)
            with self.assertRaises(ValueError): attest(root,{**body,"frozenDigest":"b"*64})
            (files/"empty").mkdir()
            with self.assertRaisesRegex(ValueError,"empty"): git_tree(repo,collect(files))
