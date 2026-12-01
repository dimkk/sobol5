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
from scenario_evidence import trace_evidence
from invariant_evidence import coverage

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


def object_record(path, expected, ceiling=4 << 20):
    def unique(pairs):
        result={}
        for key,value in pairs:
            require(key not in result,"duplicate JSON key")
            result[key]=value
        return result
    return json.loads(read_pinned(path,expected,ceiling),object_pairs_hook=unique)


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


H2_PROFILE = "handoff2-linux-x64"
H2_NATIVE_CONTRACT_VECTORS = 231
H2_REGISTRY = HERE / "h2-registry.json"


def registry_for(profile):
    return H2_REGISTRY if profile == H2_PROFILE else REGISTRY


def subject_fields(profile):
    if profile == H2_PROFILE:
        return SUBJECT_FIELDS | {"runtimeDelivery", "workerDelivery"}
    return SUBJECT_FIELDS


def validate_h2_delivery(dossier, inputs):
    runtime = object_record(dossier/"objects"/inputs["runtimeDelivery"], inputs["runtimeDelivery"])
    worker = object_record(dossier/"objects"/inputs["workerDelivery"], inputs["workerDelivery"])
    require(runtime.get("format") == "sobol.offline-delivery.v1"
            and runtime.get("generation") == inputs["runtimeClosure"]
            and type(runtime.get("tarBytes")) is int and runtime["tarBytes"] > 0
            and all(isinstance(runtime.get(k), str) and HASH.fullmatch(runtime[k])
                    for k in ("tarSha256", "extractorSha256")), "unexpected H2 runtime delivery")
    oci = worker.get("restore", {})
    require(worker.get("verdict") == "pass" and worker.get("runtime", {}).get("chromiumDom") is True
            and isinstance(oci.get("archiveSha256"), str) and HASH.fullmatch(oci["archiveSha256"])
            and oci.get("architecture") == "amd64", "unexpected H2 worker OCI delivery")
    return runtime, oci


def validate_h2_observation(dossier, ref, subject, criterion, inputs):
    record = object_record(dossier/"objects"/ref, ref)
    runtime, worker = validate_h2_delivery(dossier, inputs)
    require(record.get("format") == "sobol.h2-execution.v1"
            and record.get("subject") == subject and record.get("criterion") == criterion
            and record.get("runtimeSha256") == runtime["tarSha256"]
            and record.get("workerSha256") == worker["archiveSha256"], "H2 evidence subject mismatch")
    counts = record.get("counts", {})
    require(all(type(counts.get(k)) is int for k in ("executed","assertions","failed","skipped"))
            and counts["executed"] > 0 and counts["assertions"] > 0
            and counts["failed"] == counts["skipped"] == 0, "H2 required checks failed, skipped or empty")
    require(record.get("selection", "all") == "all" and
            all(record.get(k, False) is False for k in ("only", "skip", "todo", "quarantined")) and
            all(type(counts.get(k, 0)) is int and counts.get(k, 0) == 0 for k in ("only", "todo", "quarantined")),
            "focused or incomplete H2 test selection")
    if criterion == "CON-01":
        require(counts["executed"] >= H2_NATIVE_CONTRACT_VECTORS
                and counts["assertions"] >= H2_NATIVE_CONTRACT_VECTORS, "incomplete native contract test inventory")
    if criterion.startswith(("E2E-", "OF-", "MC-", "LIFE-")):
        require(record.get("installed") is True, "installed artifact observation required")
    if criterion.startswith("E2E-"):
        channels = record.get("channels", {})
        require(set(channels) == {"api","mcp","office"}
                and all(type(n) is int and n > 0 for n in channels.values()), "E2E channel evidence incomplete")
    observations = record.get("observations")
    require(isinstance(observations,list) and observations and all(isinstance(x,str) for x in observations)
            and len(set(observations)) == len(observations), "missing H2 observed outputs")
    for observed in observations:
        verify_object(dossier, observed)
    if criterion.startswith("E2E-"):
        migration = object_record(dossier/"objects"/inputs["migrationScope"], inputs["migrationScope"])
        trace_evidence(record, lambda ref: object_record(dossier/"objects"/ref, ref),
                       lambda ref: verify_object(dossier, ref), source=migration["source"], generation=runtime["generation"],
                       load_receipt=lambda ref: object_record(dossier/"objects"/ref, ref, 64 << 20))
    return record


def verify_subject_inputs(dossier, inputs, profile=None):
    require(isinstance(inputs,dict) and set(inputs)==subject_fields(profile),"incomplete release subject")
    for digest in set(inputs.values()):
        verify_object(dossier,digest)
    if profile == H2_PROFILE:
        validate_h2_delivery(dossier, inputs)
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
    registry_bytes=registry_for(expected_profile).read_bytes()
    registry=json.loads(registry_bytes)
    require(subject.get("format")=="sobol.release-subject/v1" and subject.get("registry")==sha(registry_bytes),"registry mismatch")
    require(expected_profile in registry["profiles"] and subject.get("profile")==expected_profile,"release profile mismatch")
    require(set(subject.get("inputs",{}))==subject_fields(expected_profile),"incomplete release subject")
    require(set(subject.get("producerKeys",[])) and all(isinstance(k,str) and HASH.fullmatch(k) for k in subject["producerKeys"]),
            "missing producer identities")
    verify_subject_inputs(dossier,subject["inputs"],expected_profile)
    required=set(registry["profiles"][subject["profile"]])
    require(isinstance(index["receipts"],list) and len(index["receipts"])==len(set(index["receipts"])), "duplicate receipt")
    seen={}
    signed_indexes=[]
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
            if expected_profile == H2_PROFILE and body["outcome"] == "pass":
                require(len(body["evidence"]) == 1, "expected one H2 execution index per criterion")
                observed=validate_h2_observation(dossier,body["evidence"][0],index["subject"],ident,subject["inputs"])
                signed_indexes.append((ident,signer,ref,observed))
            seen[ident]={"outcome":body["outcome"],"receipt":ref}
    missing=sorted(required-set(seen))
    blocked=sorted(k for k,v in seen.items() if v["outcome"]!="pass")
    invariants={}
    if expected_profile==H2_PROFILE:
        invariants["invariantCoverage"]=coverage(signed_indexes,lambda ref:object_record(dossier/"objects"/ref,ref),read_pinned)
    incomplete=bool(invariants and invariants["invariantCoverage"]["missing"])
    return {**invariants,"format":"sobol.release-assessment/v1","profile":subject["profile"],"subject":index["subject"],
            "manifest":anchor,"registry":sha(registry_bytes),"trust":trust_anchor,"required":len(required),
            "verified":seen,"missing":missing,"blocked":blocked,
            "decision":"hold" if missing or blocked or incomplete else "qualified_for_scope","activated":False}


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
    p.add_argument("--expect-profile",required=True,choices=sorted(set(json.loads(REGISTRY.read_bytes())["profiles"]) | {H2_PROFILE}))
    p.add_argument("--trust",required=True,type=Path)
    p.add_argument("--trust-sha256",required=True)
    args=p.parse_args()
    try:
        result=assess(args.dossier,args.manifest_sha256,args.trust,args.trust_sha256,args.expect_profile)
        print(json.dumps(result,sort_keys=True))
        sys.exit(0 if result["decision"]=="qualified_for_scope" else 1)
    except (ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError) as e:
        p.exit(2,f"Release assessment stopped: {e}\n")
