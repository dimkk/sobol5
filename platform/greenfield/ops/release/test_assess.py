import base64
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import assess
from scenario_evidence import DEFINITIONS, assertion_id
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

    def test_handoff2_binds_exact_distribution_and_all_frozen_observations(self):
        profile = assess.H2_PROFILE
        registry = json.loads(assess.registry_for(profile).read_bytes())
        required = registry["profiles"][profile]
        self.assertEqual(len(required),146)
        self.assertEqual(len(set(required)),146)
        handoff=assess.HERE.parents[1]/"qualification"/"handoff2"/"TEST_CASE_REGISTRY.json"
        prescribed={case["id"] for case in json.loads(handoff.read_bytes())["testCases"]}
        self.assertEqual(set(required),prescribed | {f"OF-{i:02d}" for i in range(1,37)} | {f"MC-{i:02d}" for i in range(1,31)})
        self.assertIn("OF-36",required)
        self.assertIn("MC-30",required)
        self.assertIn("E2E-03",required)
        self.subject.update(profile=profile,registry=assess.sha(assess.registry_for(profile).read_bytes()))
        inputs = self.subject["inputs"]
        runtime = {"format":"sobol.offline-delivery.v1","generation":inputs["runtimeClosure"],
                   "tarSha256":"a"*64,"tarBytes":125,"extractorSha256":"b"*64}
        oci = {"verdict":"pass","runtime":{"chromiumDom":True},
               "restore":{"architecture":"amd64","archiveSha256":"c"*64}}
        source = "7"*40
        inputs["migrationScope"] = self.object(assess.canonical({"source":source}))
        inputs["runtimeDelivery"] = self.object(assess.canonical(runtime))
        inputs["workerDelivery"] = self.object(assess.canonical(oci))
        self.subject_digest = self.json(self.bundle/"subject.json",self.subject)
        self.trust["reviewers"][self.reviewer]["criteria"] = required
        self.trust_sha = self.json(self.trust_path,self.trust)
        self.assertEqual(self.run_assessment()["missing"], sorted(required))
        criterion = "E2E-02"
        observed = self.object(b"independent stock execution, synthetic unit fixture")
        index = {"format":"sobol.h2-execution.v1","subject":self.subject_digest,"criterion":criterion,
                 "runtimeSha256":runtime["tarSha256"],"workerSha256":oci["restore"]["archiveSha256"],
                 "installed":True,"channels":{"api":1,"mcp":1,"office":1},
                 "counts":{"executed":3,"assertions":7,"skipped":0,"failed":0},"observations":[observed]}

        fixtures = handoff.parent / "fixtures" / "scenarios"
        for scenario_path in fixtures.glob("*.json"):
            scenario = json.loads(scenario_path.read_bytes())
            self.assertEqual(assess.sha(scenario_path.read_bytes()), DEFINITIONS[scenario["scenarioId"]])
        scenario_path, = fixtures.glob(criterion + "-*.json")
        definition = self.object(scenario_path.read_bytes())
        scenario = json.loads(scenario_path.read_bytes())
        runs = {}
        variants = {}
        for surface in scenario["surfaces"]:
            steps = []
            for step in scenario["steps"]:
                actual = surface if step["surface"] == "variant" else step["surface"]
                result = {"id":step["id"], "operation":step["operation"], "surface":actual, "result":observed,
                          "checks":[{"assertion":assertion_id(check), "passed":True, "evidence":observed}
                                    for check in step["assertions"]]}
                if actual == "mcp_native":
                    result["nativeBinding"] = observed
                steps.append(result)
            world = {"schema":"sobol.h2.scenario-variant-world.v1","phase":"scenario-variant-world","role":"experiment",
                     "generation":runtime["generation"],"runtimeSha256":runtime["tarSha256"],"fixtureSha256":definition,
                     "scenarioId":criterion,"variant":surface,"bootSha256":"e"*64,"installationSha256":assess.sha(surface.encode())}
            primary = {"schema":"sobol.h2.installed-experiment.v1","generation":runtime["generation"],
                       "runtimeSha256":runtime["tarSha256"],"verified":[world,{"phase":"physical-scoped-advisor-experiment",
                       "seed":8017,"acceptedBranchResults":{"unitFixture":True}}]}
            run = {"format":"sobol.h2-scenario-run.v1", "subject":self.subject_digest, "variant":surface, "source":source,
                   "scenario":definition, "seed":scenario["seed"], "steps":steps,
                   "installation":self.object(assess.canonical(primary))}
            runs[surface] = run
            variants[surface] = self.object(assess.canonical(run))
        index.update(scenario=definition, variants=variants)
        index["counts"].update(executed=sum(len(run["steps"]) for run in runs.values()),
                               assertions=sum(len(step["checks"]) for run in runs.values() for step in run["steps"]))

        def verify(record):
            self.refs.clear()
            self.signed(criterion,evidence=[self.object(assess.canonical(record))])
            return self.run_assessment()

        result = verify(index)
        self.assertEqual(len(result["missing"]),145)
        self.assertEqual(result["decision"],"hold")
        self.assertEqual(result["verified"][criterion]["outcome"],"pass")
        for altered, reason in [
            ({"runtimeSha256":"d"*64},"subject mismatch"),
            ({"workerSha256":"d"*64},"subject mismatch"),
            ({"subject":"e"*64},"subject mismatch"),
            ({"criterion":"E2E-03"},"subject mismatch"),
            ({"installed":False},"installed artifact"),
            ({"counts":dict(index["counts"],executed=0)},"failed, skipped or empty"),
            ({"counts":dict(index["counts"],skipped=1)},"failed, skipped or empty"),
            ({"channels":{"api":1,"mcp":1}},"channel evidence incomplete"),
            ({"observations":["e"*64]},"missing release evidence"),
            ({"scenario":"a"*64},"frozen E2E scenario"),
            ({"variants":{"api":variants["api"]}},"independent E2E variant"),
            ({"counts":dict(index["counts"],executed=3)},"omit required steps")
        ]:
            with self.subTest(changes=altered), self.assertRaisesRegex(ValueError,reason):
                verify({**index,**altered})

        for reason, mutate in [
            ("missing required steps", lambda r: r["steps"].pop()),
            ("run identity", lambda r: r.update(seed=1)),
            ("run identity", lambda r: r.update(source="9"*40)),
            ("wrong original installed receipt", lambda r: r.update(installation=self.object(assess.canonical({"label":"api"})))) ,
            ("order, operation or surface", lambda r: r["steps"].reverse()),
            ("order, operation or surface", lambda r: r["steps"][1].update(surface="office")),
            ("own installation", lambda r: r.update(installation=runs["office"]["installation"])),
            ("native MCP binding", lambda r: next(step for step in r["steps"] if step["surface"]=="mcp_native").pop("nativeBinding")),
            ("frozen assertions", lambda r: next(step["checks"] for step in r["steps"] if step["checks"]).pop()),
            ("predicate failed", lambda r: next(step["checks"][0] for step in r["steps"] if step["checks"]).update(passed=False)),
            ("missing release evidence", lambda r: r["steps"][0].update(result="e"*64)),
        ]:
            run = copy.deepcopy(runs["api"])
            mutate(run)
            altered = dict(variants, api=self.object(assess.canonical(run)))
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                verify(dict(index, variants=altered))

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
