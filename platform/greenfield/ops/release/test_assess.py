import base64
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import assess
from verify import openssl

def runtime_bytes(inputs):
    files={path:[inputs[key],key=="openCodeExecutable"] for key,path in assess.CLOSURE_FILES.items()}
    files["bin/node"]=[assess.sha(b"realistic test node"),True]
    return assess.canonical({"schema":"sobol.offline-linux-runtime/v1","closure":{"files":files}})


class ReleaseAssessment(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bundle=self.root/"candidate"
        self.objects=self.bundle/"objects"
        self.receipts=self.bundle/"receipts"
        self.objects.mkdir(parents=True)
        self.receipts.mkdir()
        self.registry=json.loads(assess.REGISTRY.read_bytes())
        self.criterion=self.registry["profiles"]["organization-fixture"][0]
        self.author=self.key("producer")
        self.reviewer=self.key("reviewer")
        self.subject={"format":"sobol.release-subject/v1","profile":"organization-fixture",
                      "registry":assess.sha(assess.REGISTRY.read_bytes()),
                      "inputs":{k:self.object(("fixture-"+k).encode()) for k in assess.SUBJECT_FIELDS},
                      "producerKeys":[self.author]}
        self.subject["inputs"]["runtimeClosure"]=self.object(runtime_bytes(self.subject["inputs"]))
        self.subject_digest=self.json(self.bundle/"subject.json",self.subject)
        self.trust={"format":"sobol.release-trust/v1","reviewers":{self.reviewer:{
            "publicKey":(self.root/"reviewer.pub").read_text(),"criteria":list(self.registry["profiles"]["organization-fixture"])}}}
        self.trust_path=self.root/"trust.json"
        self.trust_sha=self.json(self.trust_path,self.trust)
        self.refs=[]
        self.example=self.object(b"synthetic independent observation")

    def key(self,name):
        key=self.root/name
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(key)],check=True,capture_output=True)
        subprocess.run(["openssl","pkey","-in",str(key),"-pubout","-out",str(key)+".pub"],check=True,capture_output=True)
        return assess.key_identity(self.root/(name+".pub"))

    def object(self,body):
        digest=assess.sha(body)
        (self.objects/digest).write_bytes(body)
        return digest

    def json(self,path,obj):
        raw=assess.canonical(obj)
        path.write_bytes(raw)
        return assess.sha(raw)

    def signed(self,criterion,**overrides):
        body={"format":"sobol.release-verdict/v1","subject":self.subject_digest,
              "criterion":criterion,"signer":self.reviewer,"outcome":"pass","evidence":[self.example],**overrides}
        signature=openssl(assess.canonical(body),self.root/"reviewer")
        receipt={"body":body,"signature":base64.b64encode(signature).decode()}
        raw=assess.canonical(receipt)
        ref=assess.sha(raw)
        (self.receipts/ref).write_bytes(raw)
        self.refs.append(ref)

    def run_assessment(self,profile=None):
        anchor=self.json(self.bundle/"manifest.json",{"format":"sobol.release-dossier/v1","subject":self.subject_digest,"receipts":self.refs})
        return assess.assess(self.bundle,anchor,self.trust_path,self.trust_sha,profile or self.subject["profile"])

    def test_complete_fixture_is_scoped_and_does_not_activate(self):
        for name in self.registry["profiles"]["organization-fixture"]:self.signed(name)
        result=self.run_assessment()
        self.assertEqual(result["decision"],"qualified_for_scope")
        self.assertFalse(result["activated"])
        self.assertEqual(result["missing"],[])

    def test_substituted_node_generation_or_entrypoint_requires_new_acceptance(self):
        self.subject["inputs"]["t3Executable"]=self.object(b"another valid executable")
        self.subject_digest=self.json(self.bundle/"subject.json",self.subject)
        with self.assertRaisesRegex(ValueError,"differs from installed generation"):
            self.run_assessment()

    def test_missing_and_failed_have_different_results(self):
        self.signed(self.criterion,outcome="fail")
        x=self.run_assessment()
        self.assertEqual(x["decision"],"hold")
        self.assertIn(self.criterion,x["blocked"])
        self.assertEqual(len(x["missing"]),10)

    def test_changed_object_or_rebound_receipt_rejected(self):
        self.signed(self.criterion,subject="a"*64)
        with self.assertRaisesRegex(ValueError,"subject mismatch"):self.run_assessment()
        self.refs=[]
        self.signed(self.criterion)
        (self.objects/self.example).write_bytes(b"different")
        with self.assertRaisesRegex(ValueError,"changed release evidence"):self.run_assessment()

    def test_producer_conflict_and_unmandated_grade_rejected(self):
        self.signed(self.criterion,signer=self.author)
        with self.assertRaisesRegex(ValueError,"producer or untrusted"):self.run_assessment()
        self.refs=[]
        self.signed(self.criterion)
        self.signed(self.criterion,outcome="not_run")
        with self.assertRaisesRegex(ValueError,"conflicting"):self.run_assessment()
        self.refs=self.refs[:1]
        self.trust["reviewers"][self.reviewer]["criteria"]=[]
        self.trust_sha=self.json(self.trust_path,self.trust)
        with self.assertRaisesRegex(ValueError,"mandate"):self.run_assessment()

    def test_changed_subject_requires_new_attestations(self):
        self.signed(self.criterion)
        self.subject["inputs"]["t3Executable"]=self.object(b"modified")
        self.subject["inputs"]["runtimeClosure"]=self.object(runtime_bytes(self.subject["inputs"]))
        self.subject_digest=self.json(self.bundle/"subject.json",self.subject)
        with self.assertRaisesRegex(ValueError,"subject mismatch"):self.run_assessment()

    def test_controlled_migration_requires_all_registry_families(self):
        self.subject["profile"]="controlled-migration"
        self.subject_digest=self.json(self.bundle/"subject.json",self.subject)
        x=self.run_assessment()
        self.assertEqual(x["decision"],"hold")
        for criterion in ["A3-MATCHED","MIG-15","STA-14","UPD-15","SELFUPD-11","X1-DOMAIN","ORG-11"]:
            self.assertIn(criterion,x["missing"])

    def test_external_profile_exact_mandate_and_portability(self):
        self.signed(self.criterion)
        with self.assertRaisesRegex(ValueError,"profile mismatch"):
            self.run_assessment("controlled-migration")
        real=self.root/"external"
        self.objects.rename(real)
        self.objects.symlink_to(real, target_is_directory=True)
        with self.assertRaisesRegex(ValueError,"self-contained"): self.run_assessment()
        self.objects.unlink()
        real.rename(self.objects)
        self.trust["reviewers"][self.reviewer]["criteria"]="not-"+self.criterion+"-authorized"
        self.trust_sha=self.json(self.trust_path,self.trust)
        with self.assertRaisesRegex(ValueError,"mandate"): self.run_assessment()
