#!/usr/bin/env python3
"""Sign one observed acceptance criterion for an independently anchored release subject."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from assess import registry_for, subject_fields, canonical, key_identity, object_record, openssl, regular, require, sha, verify_subject_inputs
from freeze import publish_once


def sign(dossier, expected, profile, trust_file, trust_anchor, signer, private_key, criterion, outcome, evidence, output):
    registry = json.loads(registry_for(profile).read_bytes())
    require(profile in registry["profiles"] and criterion in registry["profiles"][profile], "criterion outside profile")
    require(outcome in ("pass", "fail", "not_run") and evidence, "explicit outcome and evidence required")
    subject = object_record(dossier/"subject.json", expected)
    require(subject.get("format") == "sobol.release-subject/v1" and subject.get("profile") == profile and
            subject.get("registry") == sha(registry_for(profile).read_bytes()) and set(subject.get("inputs",{})) == subject_fields(profile),
            "unexpected release subject")
    verify_subject_inputs(dossier, subject["inputs"], profile)
    trust = object_record(trust_file, trust_anchor)
    require(trust.get("format") == "sobol.release-trust/v1" and signer not in subject["producerKeys"], "invalid reviewer role")
    authority = trust["reviewers"].get(signer,{})
    require(isinstance(authority.get("criteria"),list) and criterion in authority["criteria"], "reviewer lacks mandate")
    hashes = set()
    for item in evidence:
        digest = hashlib.sha256()
        with regular(item) as stream:
            for block in iter(lambda:stream.read(1<<20),b""):
                digest.update(block)
        hashes.add(digest.hexdigest())
    body = {"format":"sobol.release-verdict/v1","subject":expected,"criterion":criterion,
            "signer":signer,"outcome":outcome,"evidence":sorted(hashes)}
    with tempfile.TemporaryDirectory() as scratch:
        pub = Path(scratch)/"reviewer.pub"
        pub.write_text(authority["publicKey"],encoding="ascii")
        require(key_identity(pub) == signer,"reviewer public key mismatch")
        # Copy from one bounded descriptor into a private directory for OpenSSL's two reads.
        with regular(private_key) as source:
            info=os.fstat(source.fileno())
            require(info.st_uid==os.getuid() and info.st_mode & 0o077 == 0,"expected a private reviewer key")
            raw=source.read((16<<10)+1)
        require(len(raw)<=16<<10,"invalid reviewer key size")
        key=Path(scratch)/"signing.pem"
        with key.open("xb") as dest:
            os.fchmod(dest.fileno(),0o600)
            dest.write(raw)
        signature=openssl(canonical(body),key)
        openssl(canonical(body),pub,signature)
    payload=canonical({"body":body,"signature":base64.b64encode(signature).decode("ascii")})
    publish_once(output,payload)
    return sha(payload)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("dossier",type=Path)
    p.add_argument("receipt",type=Path)
    p.add_argument("--subject",required=True)
    p.add_argument("--expect-profile",required=True)
    p.add_argument("--trust",type=Path,required=True)
    p.add_argument("--trust-sha256",required=True)
    p.add_argument("--signer",required=True)
    p.add_argument("--private-key",type=Path,required=True)
    p.add_argument("--criterion",required=True)
    p.add_argument("--outcome",choices=("pass","fail","not_run"),required=True)
    p.add_argument("--evidence",type=Path,action="append",required=True)
    a=p.parse_args()
    try:
        digest=sign(a.dossier,a.subject,a.expect_profile,a.trust,a.trust_sha256,a.signer,a.private_key,
                    a.criterion,a.outcome,a.evidence,a.receipt)
        print(json.dumps({"receipt":digest,"criterion":a.criterion,"outcome":a.outcome}))
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        p.exit(2,f"could not sign observation: {exc}\n")
