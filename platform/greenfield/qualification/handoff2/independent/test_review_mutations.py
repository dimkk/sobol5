"""Qualification of the review command on a synthetic release fixture and actual native mutation runs."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import tarfile
import unittest

import review_mutations as reviewer
from assess import CLOSURE_FILES, H2_PROFILE, assess, canonical, sha, subject_fields
from assemble import assemble


class MutationReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.scratch.cleanup)
        cls.root = Path(cls.scratch.name)
        cls.repo = reviewer.HERE.parents[4]
        cls.greenfield = cls.repo / "platform/greenfield"
        cls.source = reviewer.git(cls.repo, "rev-parse", "HEAD")
        cls.node = Path(shutil.which("node")).resolve()
        cls.version = subprocess.check_output([cls.node,"--version"], text=True).strip()
        cls.report = cls.root / "producer.json"
        subprocess.run(["python3","-B",reviewer.HERE.parent/"isolated_mutations.py","--product",cls.repo/"product",
                        "--output",cls.report], check=True, stdout=subprocess.DEVNULL)
        cls.witness = json.loads(cls.report.read_bytes())
        cls.frozen = cls.root / "frozen"
        cls.frozen.mkdir()
        (cls.frozen / "test-bytes").write_bytes(b"synthetic release fixture for verifier tests only")
        inputs = dict.fromkeys(subject_fields(H2_PROFILE), "test-bytes")
        inputs.update(candidateLock=str(cls.greenfield / "candidate.lock.json"),
                      reducer=str(cls.repo / "product/apps/server/src/sobol/orgTime.ts"))
        def store(field, data):
            name = field+".json"
            (cls.frozen/name).write_bytes(canonical(data))
            inputs[field] = name
            return reviewer.digest(cls.frozen/name)
        product = reviewer.git(cls.repo,"rev-parse","HEAD:product")
        store("migrationScope",{"source":cls.source,"productTree":product,"scope":"test fixture"})
        files = {path:[reviewer.digest(cls.frozen/inputs[k]), k=="openCodeExecutable"] for k,path in CLOSURE_FILES.items()}
        files["bin/node"] = [reviewer.digest(cls.node),True]
        closure = store("runtimeClosure",{"schema":"sobol.offline-linux-runtime/v1","node":cls.version.removeprefix("v"),
                                          "closure":{"files":files}})
        cls.kit=cls.root/"node-only-test-kit.tar.gz"
        with tarfile.open(cls.kit,"w:gz",compresslevel=1) as kit:
            kit.add(cls.node,arcname="generation/bin/node")
        store("runtimeDelivery",{"format":"sobol.offline-delivery.v1","generation":closure,
                                 "tarSha256":reviewer.digest(cls.kit),"tarBytes":cls.kit.stat().st_size,"extractorSha256":"b"*64})
        store("workerDelivery",{"verdict":"pass","runtime":{"chromiumDom":True},"restore":{"architecture":"amd64","archiveSha256":"c"*64}})
        key=cls.root/"producer.key"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",cls.frozen/"producer.pub"],check=True)
        cls.spec={"format":"sobol.release-inputs/v1","profile":H2_PROFILE,"producerPublicKeys":["producer.pub"],
                  "inputs":inputs,"receipts":[],"evidence":[]}
        descriptor=cls.frozen/"inputs.json"
        descriptor.write_bytes(canonical(cls.spec))
        cls.anchors=assemble(descriptor,cls.frozen/"dossier")

    def test_fresh_replay_signs_only_the_eleven_mutation_criteria(self):
        run = self.root / "independent"
        out = self.root / "public"
        subject, manifest = self.anchors["subject"],self.anchors["manifest"]
        first = reviewer.review(self.repo,self.frozen,self.report,None,subject,manifest,run,None,None,self.kit)
        independent = run/"replayed-mutations.json"
        self.assertEqual(first["replaySha256"],reviewer.digest(independent))
        with self.assertRaisesRegex(ValueError,"digest mismatch"):
            reviewer.review(self.repo,self.frozen,self.report,None,subject,manifest,out,independent,"d"*64)
        with self.assertRaisesRegex(ValueError,"wrong independent replay"):
            reviewer.review(self.repo,self.frozen,self.report,None,subject,manifest,out,self.report,reviewer.digest(self.report))
        result = reviewer.review(self.repo,self.frozen,self.report,None,subject,manifest,out,independent,first["replaySha256"])
        package=json.loads((out/"review.json").read_bytes())
        self.assertEqual(result["reviewSha256"],reviewer.digest(out/"review.json"))
        self.assertFalse(any("PRIVATE KEY" in p.read_text() for p in out.iterdir()))
        descriptor=copy.deepcopy(self.spec)
        for key in ("receipts","evidence"):
            descriptor[key]=[str(out / name) for name in package[key]]
            for name,digest in package[key].items():
                self.assertEqual(reviewer.digest(out/name),digest)
        combined=self.frozen/"reviewed.json"
        combined.write_bytes(canonical(descriptor))
        dossier=self.root/"assessed"
        ids=assemble(combined,dossier)
        decision=assess(dossier,ids["manifest"],out/"trust.json",result["trustSha256"],H2_PROFILE)
        self.assertEqual(set(decision["verified"]),set(reviewer.MANDATE))
        self.assertEqual((decision["required"],len(decision["missing"]),decision["decision"],decision["activated"]),(146,135,"hold",False))
        trust=json.loads((out/"trust.json").read_bytes())
        self.assertEqual(trust["reviewers"][package["reviewer"]]["criteria"],list(reviewer.MANDATE))

    def test_delivered_node_requires_the_pinned_archive_and_unique_regular_member(self):
        directory = self.root / "node-extraction"
        directory.mkdir()
        with self.assertRaisesRegex(ValueError,"different delivered runtime archive"):
            reviewer.delivered_node(self.kit,directory,"0"*64)
        repeated = self.root / "repeated-node.tar.gz"
        small = self.frozen/"test-bytes"
        with tarfile.open(repeated,"w:gz") as kit:
            for _ in range(2):
                kit.add(small,arcname="generation/bin/node")
        with self.assertRaisesRegex(ValueError,"repeated Node"):
            reviewer.delivered_node(repeated,directory,reviewer.digest(repeated))

    def test_different_source_missing_variant_wrong_or_skipped_assertion_and_bytes(self):
        def rejected(data, reason):
            with self.assertRaisesRegex(ValueError,reason):
                reviewer.verify_report(data,self.source,self.version,self.repo)
        rejected({**self.witness,"commit":"a"*40},"wrong mutation source")
        rejected({**self.witness,"results":self.witness["results"][1:]},"missing or duplicate")
        for field, value in (("sourceSha256","a"*64), ("testSha256","a"*64), ("mutatedSourceSha256","a"*64),
                             ("mutantTapSha256","a"*64), ("observedExitCode",True)):
            changed=copy.deepcopy(self.witness)
            changed["results"][0][field]=value
            rejected(changed,"differ|changed TAP|did not distinguish")
        for old,new in (("# skipped 0","# skipped 1"),("ERR_ASSERTION","ERR_OTHER")):
            changed=copy.deepcopy(self.witness)
            row=changed["results"][0]
            row["mutantTap"]=row["mutantTap"].replace(old,new)
            row["mutantTapSha256"]=sha(row["mutantTap"].encode())
            rejected(changed,"incomplete TAP|wrong failure")
