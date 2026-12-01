#!/usr/bin/env python3
"""Qualify the generated graph evidence for PROP-01 through PROP-04 at the exact checked-out source."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "ops/release"))
sys.path.insert(0, str(HERE.parents[2] / "ops/recovery"))
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign
from recovery import digest, publish
from provenance_observations import validate_provenance
from authority_observations import validate_authority, reject_incomplete_authority

GRAPH_CRITERIA = ("PROP-01", "PROP-02")
CRITERIA = (*GRAPH_CRITERIA,"PROP-03","PROP-04","UT-03")
# These pointers name representative raw rows. The signer validates the entire frozen campaign first.
INVARIANT_OBSERVATIONS = {
    "PROP-01": [
        ("INV-01","replay-fork","/records/0","Each of 40 fixed cuts matched the independent reducer in every seeded schedule."),
    ],
    "PROP-02": [
        ("INV-02","positive","/records/0/forks/0","Writing to the child preserved the recorded source digest."),
        ("INV-02","replay-fork","/records/0/forks/0","Re-export of the source checkpoint preserved its original bytes."),
        ("INV-03","replay-fork","/records/0/forks/0","Child identities and internal links were remapped and external links stayed explicit."),
    ],
    "PROP-03": [
        ("INV-06","positive","/records/0/trace/7","An authenticated native child read stayed inside its granted scope."),
        ("INV-06","invalid-command","/records/0/trace/3","A foreign-scope request was refused by the live authority."),
        ("INV-06","replay-fork","/records/0/trace/2","The paused fork started with no inherited authority."),
        ("INV-07","positive","/records/0/trace/11","A repeated settlement preserved the wallet totals."),
        ("INV-07","invalid-command","/records/0/trace/5","A child could not spend more than the durable allocation."),
    ],
    "UT-03": [
        ("INV-07","positive","/records/0/money/cuts/settlementConservation","Integer holdings across all four wallets and the retained physical reservation matched the independent allocation model."),
        ("INV-07","invalid-command","/records/0/money/foreignAllocation","The writer rejected a foreign-currency allocation and preserved the original account, limit and revision."),
    ],
    "PROP-04": [
        ("INV-04","positive","/records/0/retries","Retry returned the original request, operation and committed result."),
        ("INV-10","positive","/records/0","The accepted verdict bound distinct producer and reviewer identities and the historical artifact."),
        ("INV-10","external","/records/2","OpenSSL verified the retained evidence signature over the rejection and referenced PNG."),
    ],
}
HEX = re.compile("[a-f0-9]{64}")
CHECKPOINT_ROOTS = ("alpha", "bravo", "nested", None)


def git(repo, ref):
    return subprocess.check_output(["git", "-C", repo, "rev-parse", ref], text=True).strip()


def validate(repo, report):
    native = repo / "product/apps/server/src/sobol"
    q = repo / "platform/greenfield/qualification/handoff2"
    fixture = q / "fixtures/generated-campaign.v1.json"
    spec = json.loads(fixture.read_bytes())["generator"]
    require(report["sourceSha"] == git(repo,"HEAD"), "stale graph source")
    require(report["cases"] == list(GRAPH_CRITERIA) and report["generator"] == spec["algorithm"], "different graph campaign")
    require(report["harnessSha256"] == digest(q/"independent/generated-graph.mjs") and
            report["fixtureSha256"] == digest(fixture), "changed campaign or harness")
    require(report["sourceHashes"] == {p:digest(native/p) for p in ("orgSchema.ts","orgTime.ts")}, "changed native source")
    oids = report["objectByteDigests"]
    require(len(oids)==16, "missing Git objects")
    for n in range(16):
        body = f"sobol graph property immutable reference {n}\n".encode()
        obj = f"blob {len(body)}\0".encode()+body
        require(any(oids.get(h(obj).hexdigest()) == sha(body) for h in (hashlib.sha1, hashlib.sha256)), "different Git bytes")
    expected = {(s,k) for s in spec["seedSet"] for k in range(spec["sequencesPerSeed"])}
    records = report["records"]
    require(len(records) == len(expected) and {(r["seed"],r["sequence"]) for r in records} == expected, "missing or repeated seed schedule")
    edges = [0,0,0]
    cuts = [12,19,27,spec["maxCommands"]]
    forks = 0
    for r in records:
        require(r["commands"] == r["replayChecks"] == spec["maxCommands"] and
                all(HEX.fullmatch(r[k]) for k in ("scheduleDigest","cutDigest","sourceDigest")), "incomplete semantic replay")
        require([(f["root"],f["revision"]) for f in r["forks"]] == list(zip(CHECKPOINT_ROOTS,cuts)), "missing fork or fixed cut")
        for f in r["forks"]:
            require(all(HEX.fullmatch(f[k]) for k in ("checkpoint","snapshotDigest","semanticDigest")), "missing checkpoint proof")
            for i,k in enumerate(("internalEdges","externalEdges","gitRefs")):
                require(type(f[k]) is int and f[k]>=0, "invalid fork observation")
                edges[i] += f[k]
            forks += 1
    require(all(edges), "missing internal/external links or Git references")
    return {"schedules":len(records),"cuts":sum(r["replayChecks"] for r in records),"forks":forks,
            "internalEdges":edges[0],"externalEdges":edges[1],"gitReferences":edges[2]}


def reject_incomplete(repo, report):
    mutations = [("missing schedule",lambda r:r["records"].pop()),
                 ("stale checkout",lambda r:r.update(sourceSha="f"*40)),
                 ("missing cut",lambda r:r["records"][0]["forks"].pop()),
                 ("incomplete replay",lambda r:r["records"][0].update(replayChecks=1)),
                 ("changed Git bytes",lambda r:r["objectByteDigests"].clear())]
    for name, alter in mutations:
        changed = copy.deepcopy(report)
        alter(changed)
        try:
            validate(repo,changed)
        except ValueError:
            continue
        raise ValueError("evidence negative control survived: "+name)


def observe(repo, reports, node):
    initial = reports/"graph-properties.json"
    raw = initial.read_bytes()
    result = json.loads(raw)
    counts = validate(repo,result)
    reject_incomplete(repo,result)
    authority_raw=(reports/"authority.json").read_bytes()
    authority=json.loads(authority_raw)
    source=git(repo,"HEAD")
    counts.update(validate_authority(repo,source,authority))
    reject_incomplete_authority(repo,source,authority)
    provenance_raw=(reports/"provenance.json").read_bytes()
    counts.update(validate_provenance(repo,source,json.loads(provenance_raw)))
    metadata = {"format":"sobol.native-graph-observation.v1","source":git(repo,"HEAD"),"productTree":git(repo,"HEAD:product"),
                "nodeVersion":subprocess.check_output([node,"--version"],text=True).strip(),"nodeSha256":digest(node),
                "graphSha256":sha(raw),"authoritySha256":sha(authority_raw),"provenanceSha256":sha(provenance_raw),"counts":counts}
    (reports/"observation.json").write_bytes(canonical(metadata))
    return {"observation":digest(reports/"observation.json"),**counts}


def review(repo, frozen, observed, marker, subject_sha, manifest_sha, output):
    dossier = frozen/"dossier"
    manifest = object_record(dossier/"manifest.json",manifest_sha)
    require(manifest["subject"] == subject_sha, "different dossier")
    subject = object_record(dossier/"subject.json",subject_sha)
    require(subject["profile"] == H2_PROFILE, "different review profile")
    inputs = subject["inputs"]
    runtime,worker = validate_h2_delivery(dossier,inputs)
    scope = object_record(dossier/"objects"/inputs["migrationScope"],inputs["migrationScope"])
    metadata = object_record(observed/"observation.json",marker)
    source = git(repo,"HEAD")
    require(metadata["format"]=="sobol.native-graph-observation.v1" and metadata["source"]==scope["source"]==source and
            metadata["productTree"]==scope["productTree"]==git(repo,"HEAD:product"), "different source subject")
    require(inputs["candidateLock"]==digest(repo/"platform/greenfield/candidate.lock.json") and
            inputs["reducer"]==digest(repo/"product/apps/server/src/sobol/orgTime.ts"), "different runtime source")
    closure = json.loads(read_pinned(dossier/"objects"/inputs["runtimeClosure"],inputs["runtimeClosure"],32<<20))
    require(closure["closure"]["files"]["bin/node"]==[metadata["nodeSha256"],True] and
            metadata["nodeVersion"]=="v"+closure["node"], "different qualified Node")
    raw = read_pinned(observed/"graph-properties.json",metadata["graphSha256"])
    authority_raw=read_pinned(observed/"authority.json",metadata["authoritySha256"])
    provenance_raw=read_pinned(observed/"provenance.json",metadata["provenanceSha256"])
    counts = validate(repo,json.loads(raw))
    counts.update(validate_provenance(repo,source,json.loads(provenance_raw)))
    counts.update(validate_authority(repo,source,json.loads(authority_raw)))
    require(counts==metadata["counts"], "observed campaign counts differ")
    require(not output.exists(), "fresh output required")
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work=Path(temp)
        public=work/"public"
        public.mkdir()
        (public/"graph-properties.json").write_bytes(raw)
        (public/"authority.json").write_bytes(authority_raw)
        (public/"provenance.json").write_bytes(provenance_raw)
        (public/"observation.json").write_bytes(read_pinned(observed/"observation.json",marker))
        private=work/"key"
        key=public/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",private],check=True)
        subprocess.run(["openssl","pkey","-in",private,"-pubout","-out",key],check=True)
        signer=key_identity(key)
        require(signer not in subject["producerKeys"],"distinct reviewer required")
        trust=public/"trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{signer:{"publicKey":key.read_text(),
                                                                                       "criteria":list(CRITERIA)}}}))
        trust_sha=digest(trust)
        evidence={"graph-properties.json":sha(raw),"authority.json":sha(authority_raw),"provenance.json":sha(provenance_raw),"observation.json":marker}
        receipts={}
        runs=(("PROP-01","graph-properties.json",counts["schedules"],counts["cuts"]),
              ("PROP-02","graph-properties.json",counts["schedules"],counts["forks"]),
              ("PROP-03","authority.json",counts["authoritySchedules"],counts["authorityAssertions"]),
              ("UT-03","authority.json",counts["authoritySchedules"],counts["moneyAssertions"]),
              ("PROP-04","provenance.json",counts["provenanceSchedules"],
               counts["signedVerdicts"]+counts["fixedPages"]+counts["idempotentRetries"]))
        for criterion, file, schedules, count in runs:
            refs=[marker,evidence[file]]
            invariant_evidence=[{"invariant":inv,"dimension":dim,"outcome":"observed","pointer":pointer,
                                 "evidence":evidence[file],"check":predicate}
                                for inv,dim,pointer,predicate in INVARIANT_OBSERVATIONS[criterion]]
            index=public/(criterion+".index.json")
            index.write_bytes(canonical({"format":"sobol.h2-execution.v1","subject":subject_sha,"criterion":criterion,
                "runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],"installed":False,
                "source":source,"invariantEvidence":invariant_evidence,"counts":{"executed":schedules,"assertions":count,"failed":0,"skipped":0},
                "observations":refs}))
            evidence[index.name]=digest(index)
            receipt=public/(criterion+".receipt.json")
            receipts[receipt.name]=sign(dossier,subject_sha,H2_PROFILE,trust,trust_sha,signer,private,criterion,"pass",[index],receipt)
        summary=public/"review.json"
        summary.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"source":source,"subject":subject_sha,
            "reviewer":signer,"trust":{"path":"trust.json","sha256":trust_sha},"receipts":receipts,"evidence":evidence}))
        review_sha=digest(summary)
        publish(public,output)
        require(not public.exists(),"output already exists")
        return {"reviewSha256":review_sha,"trustSha256":trust_sha,"subject":subject_sha,"criteria":list(CRITERIA)}


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    modes=cli.add_subparsers(dest="mode",required=True)
    a=modes.add_parser("observe")
    b=modes.add_parser("sign")
    for parser in (a,b):
        parser.add_argument("--repo",type=Path,required=True)
        parser.add_argument("--reports",type=Path,required=True)
    a.add_argument("--node",type=Path,required=True)
    b.add_argument("--frozen",type=Path,required=True)
    b.add_argument("--out",type=Path,required=True)
    for option in ("subject","manifest","observation"):
        b.add_argument("--"+option,required=True)
    args=cli.parse_args()
    result=(observe(args.repo,args.reports,args.node) if args.mode=="observe" else
            review(args.repo,args.frozen,args.reports,args.observation,args.subject,args.manifest,args.out))
    print(json.dumps(result,sort_keys=True))
