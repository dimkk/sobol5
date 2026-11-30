import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
import runtime_generation as r
import runtime_health


class RuntimeClosure(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source, self.gen = self.base / "t3", self.base / "generation"
        self.gen.mkdir(mode=0o700)
        self.server = self.source/"apps/server"
        self.server.mkdir(parents=True)
    def module(self,name,meta,js,slot=None):
        src = self.source/"node_modules/.pnpm"/(slot or name)/"node_modules"/name
        src.mkdir(parents=True)
        (src/"package.json").write_text(json.dumps({"name":name,"version":"1.0.0",**meta}))
        (src/"index.js").write_text(js)
        return src
    def test_relocation_actual_node_peer_graph_and_optional_absence(self):
        a = self.module("external",{"dependencies":{"peer":"1"},"optionalDependencies":{"not-installed":"1"}},
                        "module.exports=require('peer')+1")
        b = self.module("peer",{},"module.exports=41")
        r.relative_link(a,self.server/"node_modules/external")
        r.relative_link(b,a.parent/"peer")
        r.relative_link(b/"index.js",a/"linked-peer.js")
        self.assertEqual(r.stage_modules(self.source,self.gen,["external"]),2)
        old = r.fingerprints(self.gen)
        moved = self.base/"elsewhere"
        self.gen.rename(moved)
        shutil.rmtree(self.source)
        self.assertEqual(r.fingerprints(moved),old)
        answer = subprocess.check_output([shutil.which("node"),"-p","require('external')"],cwd=moved,
                                         env={"PATH":os.defpath}).strip()
        self.assertEqual(answer,b"42")
        file = moved/"node_modules/external/linked-peer.js"
        self.assertTrue(file.is_symlink() and file.resolve().is_relative_to(moved))
        self.assertEqual(file.read_text(),"module.exports=41")
        bad = moved/"node_modules/external"
        bad.unlink()
        bad.symlink_to(self.base)
        with self.assertRaisesRegex(ValueError,"escapes"):
            r.fingerprints(moved)
    def test_missing_required_dependency_and_unsafe_module_link(self):
        a = self.module("external",{"dependencies":{"required":"1"}},"module.exports=0")
        r.relative_link(a,self.server/"node_modules/external")
        with self.assertRaisesRegex(ValueError,"unresolved"):
            r.stage_modules(self.source,self.gen,["external"])
        (a/"package.json").write_text('{"name":"external"}')
        (a/"stray").symlink_to(self.base)
        with self.assertRaisesRegex(ValueError,"escapes"):
            r.stage_modules(self.source,self.gen,["external"])
    def test_foreground_state_reuse_preserves_later_database_facts(self):
        state = self.base/"private"
        home, _, _ = runtime_health.config(self.gen,state)
        database = home/"userdata/statev2.sqlite"
        database.write_bytes(b"later committed fact")
        runtime_health.config(self.gen,state)
        with self.assertRaisesRegex(ValueError,"settings differ"):
            runtime_health.config(self.base/"different-generation",state)
        self.assertEqual(database.read_bytes(),b"later committed fact")
