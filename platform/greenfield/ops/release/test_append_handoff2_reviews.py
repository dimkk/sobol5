"""Negative controls for release-native detached aggregation. No product is started."""
import base64
import copy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import append_handoff2_reviews as append
from assess import H2_PROFILE, key_identity, openssl
from review_package import collect_review

SOURCE="b"*40
SUBJECT="a"*64
PIN="c"*64
DIMS=("positive","invalid-command","crash-restart","replay-fork","concurrency","external","targeted-mutation")


def issuer(case=None):
    item={"run":2 if case else 1,"attempt":1,"verifierSource":("e"*40 if case else SOURCE),"branch":"qualification/offline-bundle",
          "workflow":".github/workflows/test.yml" if case else ".github/workflows/candidate.yml","workflowSha256":PIN,
          "job":20 if case else 10,"jobName":"review" if case else "handoff2-release-assessment","signStep":"check","uploadStep":"save",
          "artifact":25 if case else 15,"artifactName":"scoped" if case else "h2-release-assessment","zipBytes":30,"zipSha256":PIN}
    if case:
        item.update(criterion=case,review=PIN,trust=PIN,receipt=PIN)
    else:
        item.update(manifest=PIN,assessment=PIN,trust=PIN)
    return item


def plan():
    return {"format":"sobol.h2.review-addendum-inputs.v1","source":SOURCE,"subject":SUBJECT,"originRun":1,"base":issuer(),
            "reviews":[issuer("LIFE-05")]}


def coverage():
    cells={f"INV-{k:02d}":{d:[] for d in DIMS} for k in range(1,12)}
    return {"required":77,"registry":PIN,"cells":cells,"missing":[{"invariant":k,"dimension":d} for k in cells for d in DIMS]}


def transitions():
    original={"subject":SUBJECT,"profile":H2_PROFILE,"required":146,"registry":PIN,"activated":False,
              "verified":{"BASE":{"outcome":"pass","receipt":"0"*64}},"missing":["LIFE-05","E2E-01"],"invariantCoverage":coverage()}
    add={"LIFE-05":{"outcome":"pass","receipt":PIN,"signer":"e"*64}}
    updated=copy.deepcopy(original);updated["verified"]["LIFE-05"]={"outcome":"pass","receipt":PIN}
    updated["missing"].remove("LIFE-05")
    return original,updated,add


class AppendControls(unittest.TestCase):
    def test_candidate_scope_duplicates_and_replay(self):
        good=plan()
        append.valid_plan(good,SOURCE,1)
        controls=[
            lambda p:p.update(source="d"*40),
            lambda p:p.update(originRun=2),
            lambda p:p["base"].update(verifierSource="d"*40),
            lambda p:p["reviews"][0].update(criterion="OTHER"),
            lambda p:p["reviews"].append(dict(p["reviews"][0])),
            lambda p:p["reviews"].append(dict(p["reviews"][0],criterion="E2E-01")),
            lambda p:p["reviews"][0].update(artifact=p["base"]["artifact"]),
            lambda p:p["reviews"][0].update(unexpectedPayload="extra")]
        for edit in controls:
            with self.subTest(edit=edit):
                other=copy.deepcopy(good);edit(other)
                with self.assertRaises((ValueError,TypeError)):
                    append.valid_plan(other,SOURCE,1)

    def test_original_and_cell_preservation(self):
        old,current,add=transitions();append.check_transition(old,current,add)
        changed=copy.deepcopy(current);del changed["verified"]["BASE"]
        with self.assertRaises(ValueError):append.check_transition(old,changed,add)
        changed=copy.deepcopy(current);changed["verified"]["BASE"]["receipt"]="f"*64
        with self.assertRaises(ValueError):append.check_transition(old,changed,add)
        changed=copy.deepcopy(current);cell=changed["invariantCoverage"]
        cell["cells"]["INV-02"]["positive"].append({"invariant":"INV-02","dimension":"positive","criterion":"LIFE-05","reviewer":add["LIFE-05"]["signer"],"receipt":PIN})
        cell["missing"].remove({"invariant":"INV-02","dimension":"positive"})
        with self.assertRaises(ValueError):append.check_transition(old,changed,add)
        changed=copy.deepcopy(current);changed["invariantCoverage"]["missing"].pop()
        with self.assertRaises(ValueError):append.check_transition(old,changed,add)
        changed=copy.deepcopy(current);changed["missing"].append("LIFE-05")
        with self.assertRaises(ValueError):append.check_transition(old,changed,add)

    def test_only_the_scoped_repair_invariant_can_gain_bound_proof(self):
        old,current,add=transitions();new=copy.deepcopy(old)
        new["verified"]["E2E-01"]={"receipt":PIN,"outcome":"pass"};new["missing"].remove("E2E-01")
        repair={"E2E-01":{"receipt":PIN,"outcome":"pass","signer":"e"*64}}
        cell=new["invariantCoverage"]
        proof={"criterion":"E2E-01","invariant":"INV-07","dimension":"external","receipt":PIN,"reviewer":"e"*64}
        cell["cells"]["INV-07"]["external"].append(proof)
        cell["missing"].remove({"invariant":"INV-07","dimension":"external"})
        append.check_transition(old,new,repair)
        invalid=copy.deepcopy(new);invalid["invariantCoverage"]["cells"]["INV-07"]["external"][0]["reviewer"]="a"*64
        with self.assertRaises(ValueError):append.check_transition(old,invalid,repair)

    def test_pinned_issuer_metadata_and_anchors(self):
        x=issuer("LIFE-05")
        action=b"name: unit\n";x["workflowSha256"]=sha256(action).hexdigest()
        run={"id":x["run"],"run_attempt":1,"head_sha":x["verifierSource"],"path":x["workflow"],"head_branch":x["branch"],
             "repository":{"id":append.REPO_ID,"full_name":append.REPO},"head_repository":{"id":append.REPO_ID}}
        when="2026-01-01T00:00:00Z";after="2026-01-01T00:00:01Z"
        job={"id":x["job"],"run_id":run["id"],"run_attempt":1,"head_sha":x["verifierSource"],"name":x["jobName"],"status":"completed","conclusion":"success",
             "steps":[{"name":n,"status":"completed","conclusion":"success","started_at":when,"completed_at":after} for n in ("check","save")]}
        artifact={"id":x["artifact"],"name":x["artifactName"],"size_in_bytes":x["zipBytes"],"digest":"sha256:"+PIN,"expired":False,"created_at":when,
                  "workflow_run":{"id":run["id"],"head_sha":run["head_sha"],"repository_id":append.REPO_ID,"head_repository_id":append.REPO_ID}}
        logged=(when+" "+json.dumps({"review":PIN,"trust":PIN,"receipt":PIN})+"\n"+after+" Artifact scoped.zip successfully finalized. Artifact ID 25\n").encode()
        def verify(r,j,a,l,expect_workflow=action):
            def api(route,**options):
                if route.startswith("contents/"):return {"encoding":"base64","content":base64.b64encode(expect_workflow).decode()}
                if route.endswith("/logs"):return l
                if route.startswith("actions/artifacts/"):return a
                if route.startswith("actions/jobs/"):return j
                return r
            with patch.object(append,"gh",api):return append.authenticate(x,is_base=False)
        self.assertEqual(verify(run,job,artifact,logged)["receipt"],PIN)
        controls=[
            (dict(run,head_sha="9"*40),job,artifact,logged,action),
            (run,dict(job,run_id=9),artifact,logged,action),
            (run,dict(job,conclusion="failure"),artifact,logged,action),
            (run,job,dict(artifact,created_at="2000-01-01T00:00:00Z"),logged,action),
            (run,job,dict(artifact,digest="sha256:"+"f"*64),logged,action),
            (run,job,artifact,logged.replace(b" 25\n",b" 26\n"),action),
            (run,job,artifact,logged.replace(PIN.encode(),b"d"*64),action),
            (run,job,artifact,logged,b"another workflow")]
        for c in controls:
            with self.assertRaises(ValueError):verify(*c)

    def test_unsigned_wrong_subject_and_changed_receipt(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work);dossier=root/"dossier";dossier.mkdir();package=root/"package";package.mkdir()
            for group in ("receipts","objects"):(dossier/group).mkdir()
            append.put(dossier/"subject.json",{"producerKeys":[]})
            priv=root/"test-private"
            subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",priv],check=True)
            public=package/"reviewer.pub"
            subprocess.run(["openssl","pkey","-in",priv,"-pubout","-out",public],check=True)
            signer=key_identity(public);permission={"publicKey":public.read_text(),"criteria":["LIFE-05"]}
            trust=append.put(package/"trust.json",{"format":"sobol.release-trust/v1","reviewers":{signer:permission}})
            obs=append.put(package/"unit.json",{"test":True})
            body={"criterion":"LIFE-05","subject":SUBJECT,"signer":signer,"outcome":"pass","evidence":[obs]}
            content=append.canonical(body)
            msg=root/"test-message";msg.write_bytes(content)
            sig=subprocess.check_output(["openssl","pkeyutl","-sign","-inkey",priv,"-rawin","-in",msg])
            def attempt(signature,subject=SUBJECT,alter=None):
                rec=append.put(package/"LIFE-05.receipt.json",{"body":body,"signature":base64.b64encode(signature).decode()})
                review=append.put(package/"review.json",{"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"subject":SUBJECT,"source":SOURCE,
                    "reviewer":signer,"trust":{"path":"trust.json","sha256":trust},"receipts":{"LIFE-05.receipt.json":rec},"evidence":{"unit.json":obs}})
                spec=dict(issuer("LIFE-05"),review=review,trust=trust,receipt=alter or rec)
                authority={"format":"sobol.release-trust/v1","reviewers":{}}
                return append.add_package(type("Stock",(),{"openssl":staticmethod(openssl)}),collect_review,package,spec,subject,SOURCE,authority,dossier,root/"result")
            with self.assertRaises((ValueError,subprocess.CalledProcessError)):attempt(b"\0"*64)
            with self.assertRaises(ValueError):attempt(sig,subject="e"*64)
            with self.assertRaises(ValueError):attempt(sig,alter="f"*64)
            self.assertEqual(attempt(sig)["signer"],signer)

    def test_missing_earlier_package_is_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work);p=plan()
            previous={"format":"sobol.h2.review-addendum.v1","source":SOURCE,"subject":SUBJECT,"base":p["base"],
                      "issuers":p["reviews"],"additions":{"LIFE-05":{"receipt":"old"}}}
            file=root/"previous.json";p["previousIndexSha256"]=append.put(file,previous)
            p["reviews"]=[dict(issuer("E2E-01"),job=30,artifact=31),issuer("LIFE-05")]
            with self.assertRaises(ValueError):
                append.verify_previous(p,file,None,None,None,None,None,None,{"LIFE-05":{"receipt":"substitute"}},root)


if __name__=="__main__":
    unittest.main()
