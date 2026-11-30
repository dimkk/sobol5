import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import assemble
import assess
from test_assess import runtime_bytes


class DossierAssembly(unittest.TestCase):
    def test_frozen_subject_survives_independent_review_collection(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root/"config").write_bytes(b"offline test")
            subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(root/"private")],check=True)
            subprocess.run(["openssl","pkey","-in",str(root/"private"),"-pubout","-out",str(root/"producer.pub")],check=True)
            spec = {"format":"sobol.release-inputs/v1","profile":"organization-fixture",
                    "inputs":dict.fromkeys(assess.SUBJECT_FIELDS,"config"),
                    "producerPublicKeys":["producer.pub"], "receipts":[], "evidence":[]}
            (root/"runtime.json").write_bytes(runtime_bytes(dict.fromkeys(assess.SUBJECT_FIELDS, assess.sha(b"offline test"))))
            spec["inputs"]["runtimeClosure"]="runtime.json"
            descriptor = root/"inputs.json"
            descriptor.write_text(json.dumps(spec))
            before = assemble.assemble(descriptor, root/"before")
            trust = root/"trust.json"
            trust.write_text(json.dumps({"format":"sobol.release-trust/v1","reviewers":{}}))
            result = assess.assess(root/"before", before["manifest"], trust, assess.sha(trust.read_bytes()), spec["profile"])
            self.assertEqual((result["required"], result["decision"]), (11, "hold"))
            self.assertEqual(len(list((root/"before"/"objects").iterdir())), 2)
            with self.assertRaisesRegex(ValueError, "destination exists"):
                assemble.assemble(descriptor,root/"before")
            (root/"receipt").write_text('{"example":"untrusted"}')
            spec["receipts"]=["receipt"]
            descriptor.write_text(json.dumps(spec))
            after = assemble.assemble(descriptor, root/"after")
            self.assertEqual(after["subject"], before["subject"])
            self.assertNotEqual(after["manifest"], before["manifest"])
            spec["inputs"]["reducer"]="link"
            (root/"link").symlink_to(root/"config")
            descriptor.write_text(json.dumps(spec))
            with self.assertRaises(OSError):
                assemble.assemble(descriptor, root/"partial")
            self.assertFalse((root/"partial").exists())
