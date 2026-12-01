"""Approve only UT-01 from the original frozen component evidence."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from org_transition_evidence import audit, digest, require

SOURCE = "dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb"
OBSERVER = "b6403cdd444e211f95159967b701fd75698a1816"
SUBJECT = "23769b84692de34ec5749617a25ef475cb8ce17e902efb39f7bc4d85a0039e22"
MANIFEST = "917d0329fbf8c38b44cabf96905194e110b7bfd7254b578417ea68273c142380"
ZIP_SHA = "5f361b2ea30bd1519e9cfb7d98e5e4039460680edb117ad1ca0205e92068f083"
RAW_SHA = "9e99bbc23781bcef5cf45547c6ba87e1f3dfd96b1136a6027b3b8e2b3b7d9501"
CASE = "UT-01"
ORIGIN = "platform/greenfield/qualification/handoff2/independent/observe_org_transitions.mjs"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(repo, ref, path):
    return subprocess.check_output(["git","-C",repo,"show",ref+":"+path])


def read_original(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size==8624 and sha(path.read_bytes())==ZIP_SHA,
            "different original Actions archive")
    with ZipFile(path) as archive:
        require(archive.namelist()==["org-transitions.json"] and archive.infolist()[0].file_size==81642, "wrong archive member")
        raw=archive.read("org-transitions.json")
    require(sha(raw)==RAW_SHA,"different native observation")
    return raw


def refusal_controls(report):
    def replace_bound(doc, key, change):
        old=doc["objects"].pop(key)
        new=change(old)
        new_key=digest(new)
        doc["objects"][new_key]=new
        def rep(item):
            if isinstance(item,dict):
                return {k:rep(v) for k,v in item.items()}
            if isinstance(item,list):
                return [rep(v) for v in item]
            return new_key if item==key else item
        doc["cases"]=rep(doc["cases"])
    def paid_state_survives(doc):
        rows=doc["cases"]
        key=rows[0]["after"]
        def modified(snapshot):
            snapshot["approvals"].append({"digest":"0"*64,"body":"{}"})
            return snapshot
        replace_bound(doc,key,modified)
    def mutate_effect(doc):
        key=doc["cases"][19]["effectAfter"]
        replace_bound(doc,key,lambda node:{**node,"parent":"team"})
    def tamper_prefix(doc):
        prefix=doc["cases"][19]["prefixEvidence"][1]
        prefix["seen"]=doc["cases"][19]["prefixEvidence"][0]["seen"]
    controls={
        "hidden-protected-write":paid_state_survives,
        "foreign-effect-identity":mutate_effect,
        "lost-invalid-case":lambda d:d["cases"].pop(9),
        "invalid-proposed-write":lambda d:d["cases"][9].update(proposedWrites=1),
        "different-historical-cut":lambda d:d["cases"][5].update(fixed=d["cases"][5]["tail"]),
        "missing-final-prefix":lambda d:d["cases"][19]["prefixEvidence"].pop(),
        "wrong-second-write":tamper_prefix,
        "partial-commit-after-fault":lambda d:d["cases"][19]["prefixEvidence"][0].update(post=d["cases"][19]["whole"]),
        "wrong-accepted-receipt":lambda d:d["cases"][19].update(receipt=d["cases"][19]["command"]),
    }
    for name,change in controls.items():
        doc=copy.deepcopy(report)
        change(doc)
        try:
            audit(doc)
        except (ValueError,TypeError,KeyError):
            continue
        raise ValueError("checker accepted "+name)
    return list(controls)


def original_manifest(value):
    require(value == {"format":"sobol.release-dossier/v1","receipts":[],"subject":SUBJECT}, "different original release manifest")


def review(repo, frozen, archive, output, local_only):
    sys.path.insert(0,str(repo/"platform/greenfield/ops/release"))
    from assess import H2_PROFILE, assess, canonical, key_identity, object_record, validate_h2_delivery
    from attest import sign
    from review_package import collect_review
    dossier=frozen/"dossier"
    manifest_record=object_record(dossier/"manifest.json",MANIFEST)
    original_manifest(manifest_record)
    subject=object_record(dossier/"subject.json",SUBJECT)
    inputs=subject["inputs"]
    require(subject["profile"]==H2_PROFILE, "foreign release profile")
    runtime,worker=validate_h2_delivery(dossier,inputs)
    def obj(name):
        return object_record(dossier/"objects"/inputs[name],inputs[name],32<<20)
    raw=read_original(archive)
    doc=json.loads(raw)
    reviewer_source=subprocess.check_output(["git","-C",repo,"rev-parse","HEAD"],text=True).strip()
    require(doc["source"]==obj("migrationScope")["source"]==SOURCE and doc["verifier"]==OBSERVER
            and doc["productTree"]==obj("migrationScope")["productTree"]=="75465ade9c93f90d6b278cc838b7bfe0ff0be37c",
            "different observation or product source")
    for path, ref, pin in [
        ("platform/greenfield/candidate.lock.json",SOURCE,inputs["candidateLock"]),
        ("product/apps/server/src/sobol/orgTime.ts",SOURCE,inputs["reducer"]),
        ("product/apps/server/src/sobol/orgSchema.ts",SOURCE,doc["schemaSha256"]),
        (ORIGIN,OBSERVER,doc["observerSha256"])]:
        require(sha(git_blob(repo,ref,path))==pin,"different named source bytes")
    require(inputs["reducer"]==doc["reducerSha256"] and doc["node"]=="v"+obj("runtimeClosure")["node"] and
            obj("runtimeClosure")["closure"]["files"]["bin/node"]==[doc["nodeSha256"],True], "different frozen Node or reducer")
    check_count=audit(doc)
    controls=refusal_controls(doc)
    try:
        original_manifest({**manifest_record,"subject":"0"*64})
    except ValueError:
        controls.append("foreign-release-subject")
    else:
        raise ValueError("checker accepted another release subject")
    if local_only:
        return {"source":SOURCE,"raw":RAW_SHA,"executed":len(doc["cases"]),"assertions":check_count,"refused":controls}
    require(reviewer_source not in (SOURCE,OBSERVER) and not output.exists(), "separate reviewer and fresh output required")
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work=Path(temp)
        public=work/"public"; public.mkdir()
        (public/"org-transitions.json").write_bytes(raw)
        def record(name,value):
            content=canonical(value)
            (public/name).write_bytes(content)
            return sha(content)
        provenance=record("org-transition-review.json",{"format":"sobol.h2.org-transition-review.v1","source":SOURCE,"reviewerSource":reviewer_source,
            "observerSource":OBSERVER,"observerJob":142457927808,"observerRun":46593828555,"attempt":1,"artifactId":15460273096,
            "zipSha256":ZIP_SHA,"rawSha256":RAW_SHA,"fixture":doc["fixtureSha256"],"sequence":doc["sequenceSha256"],
            "reducer":inputs["reducer"],"schema":doc["schemaSha256"],"node":doc["nodeSha256"],"rollbackPrefixes":[1,2,3],
            "refused":controls,"checks":check_count})
        findings=[("INV-01","positive",2,"Three immutable creates reconstruct the declared rooted component graph."),
                  ("INV-01","invalid-command",20,"The historical fold rejected the damaged event ordinal without a write."),
                  ("INV-01","replay-fork",5,"Independent folds from genesis and a checkpoint retain identical canonical entities."),
                  ("INV-05","positive",17,"The complete component transaction publishes the reconciled version, event and matching receipt."),
                  ("INV-05","invalid-command",16,"An invalid evidence-free reconciliation left the protected database unchanged.")]
        index=record(CASE+".index.json",{"format":"sobol.h2-execution.v1","subject":SUBJECT,"criterion":CASE,"source":SOURCE,
            "runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],"installed":False,
            "counts":{"executed":len(doc["cases"]),"assertions":check_count,"failed":0,"skipped":0},"observations":[RAW_SHA,provenance],
            "invariantEvidence":[{"invariant":inv,"dimension":dimension,"outcome":"observed","pointer":"/cases/"+str(i),"evidence":RAW_SHA,"check":note}
                                 for inv,dimension,i,note in findings]})
        private=work/"key"; key=public/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",private],check=True)
        subprocess.run(["openssl","pkey","-in",private,"-pubout","-out",key],check=True)
        signer=key_identity(key)
        require(signer not in subject["producerKeys"],"reviewer overlaps a producer")
        trust=record("trust.json",{"format":"sobol.release-trust/v1","reviewers":{signer:{"publicKey":key.read_text(),"criteria":[CASE]}}})
        receipt=sign(dossier,SUBJECT,H2_PROFILE,public/"trust.json",trust,signer,private,CASE,"pass",[public/(CASE+".index.json")],public/(CASE+".receipt.json"))
        package=record("review.json",{"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"subject":SUBJECT,"source":SOURCE,"reviewer":signer,
            "trust":{"path":"trust.json","sha256":trust},"receipts":{CASE+".receipt.json":receipt},
            "evidence":{"org-transitions.json":RAW_SHA,"org-transition-review.json":provenance,CASE+".index.json":index}})
        # Reassess a separate copy of the exact frozen dossier before releasing the public package.
        clone=work/"dossier"
        shutil.copytree(dossier,clone)
        files={"receipts":[],"evidence":[]}
        collect_review(public,package,trust,SUBJECT,SOURCE,{CASE},{"reviewers":{}},files,required_outcome="pass")
        for group,folder in (("receipts","receipts"),("evidence","objects")):
            for filename in files[group]:
                path=Path(filename)
                shutil.copyfile(path,clone/folder/sha(path.read_bytes()))
        manifest=canonical({"format":"sobol.release-dossier/v1","subject":SUBJECT,"receipts":[receipt]})
        (clone/"manifest.json").write_bytes(manifest)
        result=assess(clone,sha(manifest),public/"trust.json",trust,H2_PROFILE)
        require(result["verified"]=={CASE:{"outcome":"pass","receipt":receipt}} and result["decision"]=="hold"
                and result["activated"] is False, "stock release assessment did not verify only UT-01")
        public.rename(output)
    return {"criterion":CASE,"outcome":"pass","review":package,"trust":trust,"receipt":receipt}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for arg in ("repo","frozen","archive","output"):
        p.add_argument("--"+arg,type=Path,required=True)
    p.add_argument("--check-only",action="store_true")
    args=p.parse_args()
    print(json.dumps(review(args.repo.resolve(),args.frozen.resolve(),args.archive.resolve(),args.output.resolve(),args.check_only),sort_keys=True))
