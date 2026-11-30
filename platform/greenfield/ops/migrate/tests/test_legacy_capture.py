import json
from pathlib import Path
import sys
import tempfile
import unittest
import uuid

FOLDER=Path(__file__).resolve().parents[1]/"legacy"
sys.path.insert(0,str(FOLDER))
import import_capture as codec
import qualify as drill


class CaptureChecks(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)
        self.root=self.base/"capture"
        self.root.mkdir()
        self.dataset=str(uuid.uuid4())
        self.files=drill.seed(self.root,self.dataset,"original")
        self.store=codec.Store(self.base/"stage")

    def test_requires_matching_manifest_and_closed_synthetic_scope(self):
        _,digest,files=codec.snapshot(self.root)
        self.assertTrue(digest and files)
        (self.root/"tracker/EXPORT.json").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"manifest"):
            codec.snapshot(self.root)
        manifest=self.root/"capture.json"
        obj=json.loads(manifest.read_bytes())
        obj["synthetic"]=False
        manifest.write_bytes(codec.canonical(obj))
        with self.assertRaisesRegex(ValueError,"descriptor"):
            codec.snapshot(self.root)

    def test_linked_capture_is_not_followed(self):
        path=self.root/"alias"
        path.symlink_to(self.base,target_is_directory=True)
        with self.assertRaisesRegex(ValueError,"linked"):
            codec.snapshot(self.root)

    def test_missing_relationship_preserves_record_as_unresolved(self):
        self.files["matryoshkas/keeper/MATRYOSHKA.yaml"]=codec.canonical({"id":"keeper","parent":"not-captured"})
        nodes, _, issues = codec.capture_graph(self.dataset,self.files,self.store)
        self.assertIn("missing_passport_parent",issues)
        unresolved=[e for e in nodes.values() if any(l["rel"]=="unresolved-parent" for l in e["links"])]
        self.assertEqual(len(unresolved),1)
        self.assertEqual(unresolved[0]["links"][0]["external"],"legacy")
        self.assertIsNone(unresolved[0]["parent"])

    def test_duplicate_definition_and_cycles_fail_before_native_writes(self):
        self.files["matryoshkas/keeper/MATRYOSHKA.yaml"]=codec.canonical({"id":"counsel"})
        with self.assertRaisesRegex(ValueError,"duplicate source passport"):
            codec.capture_graph(self.dataset,self.files,self.store)
        self.files["matryoshkas/keeper/MATRYOSHKA.yaml"]=codec.canonical({"id":"keeper","parent":"counsel"})
        self.files["matryoshkas/advisor/MATRYOSHKA.yaml"]=codec.canonical({"id":"counsel","parent":"keeper"})
        nodes,_,_=codec.capture_graph(self.dataset,self.files,self.store)
        with self.assertRaisesRegex(ValueError,"cyclic legacy"):
            list(codec.ordered(nodes))

    def test_yaml_extension_alone_does_not_activate_unknown_dialect(self):
        self.files["matryoshkas/keeper/MATRYOSHKA.yaml"]=b"not: an understood passport"
        nodes,_,issues=codec.capture_graph(self.dataset,self.files,self.store)
        self.assertIn("unclassified_capture_record",issues)
        raw=self.files["matryoshkas/keeper/MATRYOSHKA.yaml"]
        self.assertTrue(any(e["state"]=="legacy-quarantined" and
            self.store.git("cat-file","blob",e["refs"][0]["oid"])==raw for e in nodes.values()))


if __name__=="__main__":
    unittest.main()
