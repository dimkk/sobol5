#!/usr/bin/env python3
"""Assess a pinned local release dossier. This read-only command performs no activation."""
import argparse
import contextlib
import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "acceptance"))
from freeze import canonical, sha
from verify import openssl

HASH = re.compile("[0-9a-f]{64}")
SUBJECT_FIELDS = {"candidateLock","buildInventory","buildInputsSBOM","t3Executable","openCodeExecutable",
                  "config","reducer","modelAndPermissions","sourceCheckpoint","migrationScope","runtimeClosure"}
REGISTRY = HERE / "registry.json"


def require(condition, message):
    if not condition:
        raise ValueError(message)


@contextlib.contextmanager
def regular(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), "expected a regular release file")
        yield stream


def bounded(path, ceiling):
    with regular(path) as stream:
        body = stream.read(ceiling + 1)
    require(len(body) <= ceiling, "oversized release input")
    return body


def read_pinned(path, expected, ceiling=4 << 20):
    require(isinstance(expected,str) and HASH.fullmatch(expected), "expected a SHA-256 anchor")
    raw = bounded(path, ceiling)
    require(sha(raw) == expected, "dossier digest mismatch")
    return raw


def object_record(path, expected):
    def unique(pairs):
        result={}
        for key,value in pairs:
            require(key not in result,"duplicate JSON key")
            result[key]=value
        return result
    return json.loads(read_pinned(path,expected),object_pairs_hook=unique)


def key_identity(key):
    raw = subprocess.run(["openssl","pkey","-pubin","-pubout","-outform","DER"],
                         input=bounded(key, 16 << 10), check=True, capture_output=True, timeout=10).stdout
    require(raw.startswith(bytes.fromhex("302a300506032b6570032100")) and len(raw)==44,"expected an Ed25519 verifier")
    return hashlib.sha256(raw).hexdigest()


CLOSURE_FILES = {
    "t3Executable":"components/t3/apps/server/dist/bin.mjs",
    "openCodeExecutable":"components/opencode/packages/cli/dist/cli-linux-x64/bin/opencode",
    "candidateLock":"components/evidence/candidate.lock.json",
    "buildInventory":"components/evidence/build-output.sha256",
    "buildInputsSBOM":"components/evidence/build-inputs.cdx.json",
}


def closure_files(files):
    paths = dict(CLOSURE_FILES)
    product = "components/opencode-native/cli-linux-x64/bin/opencode"
    if product in files:
        paths["openCodeExecutable"] = product
    return paths


def verify_subject_inputs(dossier, inputs):
    require(isinstance(inputs,dict) and set(inputs)==SUBJECT_FIELDS,"incomplete release subject")
    for digest in set(inputs.values()):
        verify_object(dossier,digest)
    path=dossier/"objects"/inputs["runtimeClosure"]
    closure=json.loads(read_pinned(path,inputs["runtimeClosure"],32<<20))
    require(isinstance(closure,dict) and closure.get("schema")=="sobol.offline-linux-runtime/v1","invalid runtime generation")
    files=closure["closure"]["files"]
    node=files.get("bin/node")
    require(isinstance(node,list) and len(node)==2 and isinstance(node[0],str) and HASH.fullmatch(node[0]) and
            node[1] is True,"missing executable Node in generation")
    for name,entry in closure_files(files).items():
        slot=files.get(entry)
        require(isinstance(slot,list) and len(slot)==2 and slot[0]==inputs[name],"release subject differs from installed generation")

def assess(dossier, anchor, trust_file, trust_anchor, expected_profile):
    require(dossier.is_dir() and not dossier.is_symlink(), "expected self-contained release directory")
    require(all((dossier/name).is_dir() and not (dossier/name).is_symlink() for name in ("receipts","objects")),
            "release directories must be self-contained")
    index=object_record(dossier/"manifest.json",anchor)
    require(index.get("format")=="sobol.release-dossier/v1","unsupported release dossier")
    require(set(index)=={"format","subject","receipts"},"unsupported manifest fields")
    trust=object_record(trust_file,trust_anchor)
    require(trust.get("format")=="sobol.release-trust/v1" and isinstance(trust.get("reviewers"),dict),"invalid release trust")
    subject=object_record(dossier/"subject.json",index["subject"])
    registry_bytes=REGISTRY.read_bytes()
    registry=json.loads(registry_bytes)
    require(subject.get("format")=="sobol.release-subject/v1" and subject.get("registry")==sha(registry_bytes),"registry mismatch")
    require(expected_profile in registry["profiles"] and subject.get("profile")==expected_profile,"release profile mismatch")
    require(set(subject.get("inputs",{}))==SUBJECT_FIELDS,"incomplete release subject")
    require(set(subject.get("producerKeys",[])) and all(isinstance(k,str) and HASH.fullmatch(k) for k in subject["producerKeys"]),
            "missing producer identities")
    verify_subject_inputs(dossier,subject["inputs"])
    required=set(registry["profiles"][subject["profile"]])
    require(isinstance(index["receipts"],list) and len(index["receipts"])==len(set(index["receipts"])), "duplicate receipt")
    seen={}
    with tempfile.TemporaryDirectory() as tmpdir:
        for ref in index["receipts"]:
            receipt=object_record(dossier/"receipts"/ref,ref)
            body=receipt["body"]
            ident=body["criterion"]
            require(body.get("format")=="sobol.release-verdict/v1" and body["subject"]==index["subject"], "receipt subject mismatch")
            require(ident in required and ident not in seen,"unknown or conflicting criterion")
            signer=body["signer"]
            require(signer not in subject["producerKeys"] and signer in trust["reviewers"],"producer or untrusted reviewer")
            authority=trust["reviewers"][signer]
            mandate=authority.get("criteria")
            all_ids={i for criteria in registry["profiles"].values() for i in criteria}
            require(isinstance(mandate,list) and all(isinstance(i,str) and i in all_ids for i in mandate)
                    and len(set(mandate))==len(mandate) and ident in mandate,"reviewer lacks valid criterion mandate")
            key=Path(tmpdir)/"current.pem"
            key.write_text(authority["publicKey"],encoding="ascii")
            require(key_identity(key)==signer,"reviewer key mismatch")
            openssl(canonical(body),key,base64.b64decode(receipt["signature"],validate=True))
            require(body["outcome"] in {"pass","fail","not_run"},"unsupported verdict")
            require(isinstance(body["evidence"],list) and body["evidence"],"missing criterion evidence")
            for digest in body["evidence"]:
                verify_object(dossier,digest)
            seen[ident]={"outcome":body["outcome"],"receipt":ref}
    missing=sorted(required-set(seen))
    blocked=sorted(k for k,v in seen.items() if v["outcome"]!="pass")
    return {"format":"sobol.release-assessment/v1","profile":subject["profile"],"subject":index["subject"],
            "manifest":anchor,"registry":sha(registry_bytes),"trust":trust_anchor,"required":len(required),
            "verified":seen,"missing":missing,"blocked":blocked,
            "decision":"hold" if missing or blocked else "qualified_for_scope","activated":False}


def verify_object(dossier,digest):
    require(isinstance(digest,str) and HASH.fullmatch(digest), "invalid evidence digest")
    path=dossier/"objects"/digest
    require(not path.is_symlink() and path.is_file(),"missing release evidence")
    h=hashlib.sha256()
    with regular(path) as stream:
        for block in iter(lambda:stream.read(1<<20), b""):
            h.update(block)
    require(h.hexdigest()==digest,"changed release evidence")


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier",type=Path)
    p.add_argument("--manifest-sha256",required=True)
    p.add_argument("--expect-profile",required=True,choices=sorted(json.loads(REGISTRY.read_bytes())["profiles"]))
    p.add_argument("--trust",required=True,type=Path)
    p.add_argument("--trust-sha256",required=True)
    args=p.parse_args()
    try:
        result=assess(args.dossier,args.manifest_sha256,args.trust,args.trust_sha256,args.expect_profile)
        print(json.dumps(result,sort_keys=True))
        sys.exit(0 if result["decision"]=="qualified_for_scope" else 1)
    except (ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError) as e:
        p.exit(2,f"Release assessment stopped: {e}\n")
