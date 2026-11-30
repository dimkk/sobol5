"""Fast disposable release fixtures. The compiled qualification uses the pinned real Node binaries."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import assess
import select_routine as routine
import test_assess

TESTS = Path(routine.switch.__file__).parent / "tests"
sys.path.insert(0, str(TESTS))
import test_runtime_switch
import runtime_generation


class RoutineSelection(unittest.TestCase):
    def setUp(self):
        runtime = test_runtime_switch.InstallUpdate()
        runtime.setUp()
        self.addCleanup(runtime.doCleanups)
        self.install = runtime.home
        self.older, self.newer = [g[0] for g in runtime.generations[:2]]
        pins = {}
        for path, version in ((self.older,"26.13.0"),(self.newer,"26.13.1")):
            node = path/"bin/node"
            node.chmod(0o700)
            node.write_text(node.read_text().replace("v1.0.0", "v" + version))
            node.chmod(0o500)
            pins[version] = assess.sha(node.read_bytes())
            record = json.loads((path/"runtime.json").read_bytes())
            record.update(node=version, closure=runtime_generation.fingerprints(path))
            (path/"runtime.json").write_bytes(assess.canonical(record))
        self.enterContext(patch.dict(routine.NODES,pins))
        self.old = assess.sha((self.older/"runtime.json").read_bytes())
        self.original = routine.switch.select(self.install,self.older,self.old,0)
        self.d = test_assess.ReleaseAssessment()
        self.d.setUp()
        self.addCleanup(self.d.doCleanups)
        self.d.subject["profile"] = routine.PROFILE
        self.criteria = self.d.registry["profiles"][routine.PROFILE]
        self.d.trust["reviewers"][self.d.reviewer]["criteria"] = self.criteria
        self.d.trust_sha = self.d.json(self.d.trust_path,self.d.trust)
        self.policy = self.d.root/"policy.json"
        self.rebuild()

    def rebuild(self):
        d = self.d
        inputs = d.subject["inputs"]
        files = json.loads((self.newer / "runtime.json").read_bytes())["closure"]["files"]
        for field, name in assess.closure_files(files).items():
            inputs[field] = d.object((self.newer/name).read_bytes())
        self.new = inputs["runtimeClosure"] = d.object((self.newer/"runtime.json").read_bytes())
        d.subject_digest = d.json(d.bundle/"subject.json",d.subject)
        d.refs = []
        for criterion in self.criteria:
            d.signed(criterion)
        self.update_policy()

    def update_policy(self):
        d = self.d
        manifest = d.json(d.bundle/"manifest.json",{"format":"sobol.release-dossier/v1","subject":d.subject_digest,
                                                    "receipts":d.refs})
        self.permit = {"format":routine.POLICY,"profile":routine.PROFILE,"installationId":routine.switch.identifier(self.install),
            "installationPath":str(self.install.resolve()),"fromEpoch":1,"fromAnchor":self.old,"toAnchor":self.new,
            "dossierManifest":manifest,"reviewerTrust":d.trust_sha}

    def apply(self, fault=None):
        anchor = self.d.json(self.policy,self.permit)
        return routine.select_routine(self.install,self.newer,self.d.bundle,self.policy,anchor,self.d.trust_path,fault=fault)

    def test_crash_before_after_publication_retries_exact_transition(self):
        for phase,epoch in (("before_switch",1),("after_switch",2)):
            def crash(where):
                if where==phase:
                    raise InterruptedError
            with self.assertRaises(InterruptedError):
                self.apply(crash)
            self.assertEqual(routine.switch.status(self.install)["epoch"],epoch)
        transition = self.apply()
        self.assertEqual(self.apply(),transition)
        self.assertEqual(transition["routineSelection"]["rollback"],{"anchor":self.old,"epoch":1})
        self.assertEqual(set(transition["routineSelection"]["criteria"]),set(self.criteria))
        routine.switch.select(self.install,self.older,self.old,2)
        with self.assertRaisesRegex(ValueError,"stale"):
            self.apply()

    def test_untrusted_caller_or_unsigned_evidence_cannot_select(self):
        for field, bad in (("installationId","other"),("installationPath",str(self.older)),("fromEpoch",2),
                           ("fromAnchor","a"*64),("toAnchor","b"*64),("reviewerTrust","c"*64)):
            with self.subTest(field=field), patch.dict(self.permit,{field:bad}), self.assertRaises(ValueError):
                self.apply()
            self.assertEqual(routine.switch.status(self.install),self.original)
        self.d.refs.pop()
        self.update_policy()
        with self.assertRaisesRegex(ValueError,"unverified criteria"):
            self.apply()
        self.assertEqual(routine.switch.status(self.install),self.original)

    def test_otherwise_signed_target_cannot_change_files_or_node(self):
        extra = self.newer/"unexpected-asset.txt"
        extra.write_text("different runtime")
        manifest = self.newer/"runtime.json"
        record = json.loads(manifest.read_bytes())
        record["closure"] = runtime_generation.fingerprints(self.newer)
        manifest.write_bytes(assess.canonical(record))
        self.rebuild()
        with self.assertRaisesRegex(ValueError,"outside bin/node"):
            self.apply()
        extra.unlink()
        node = self.newer/"bin/node"
        node.chmod(0o700)
        node.write_bytes(node.read_bytes()+b"\n# different bytes\n")
        node.chmod(0o500)
        record["closure"] = runtime_generation.fingerprints(self.newer)
        manifest.write_bytes(assess.canonical(record))
        self.rebuild()
        with self.assertRaisesRegex(ValueError,"unqualified Node executable"):
            self.apply()
        self.assertEqual(routine.switch.status(self.install),self.original)

    def test_legacy_install_enrollment_and_active_fence(self):
        identity = self.install/"installation-id"
        old = identity.read_bytes()
        identity.unlink()
        with self.assertRaisesRegex(ValueError,"durable identity"):
            self.apply()
        with routine.switch.fence(self.install):
            new = routine.switch.identifier(self.install,create=True)
            self.assertNotEqual(new,old.decode().strip())
            self.assertEqual(routine.switch.identifier(self.install,create=True),new)
            with self.assertRaises(BlockingIOError):
                self.apply()
