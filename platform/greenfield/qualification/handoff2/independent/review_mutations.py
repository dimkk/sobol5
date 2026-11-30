#!/usr/bin/env python3
"""Replay isolated mutation controls and sign their observed release criteria on a separate runner."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "ops/release"))
sys.path.insert(0, str(HERE.parents[2] / "ops/recovery"))
from assess import H2_PROFILE, bounded, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign
from recovery import digest, publish

MANDATE = tuple(f"MUT-{number:02d}" for number in range(1, 12))


def verify_tap(text, expected_name, assertion=None):
    lines = text.splitlines()
    failure = assertion is not None
    status = "not ok" if failure else "ok"
    outcomes = [line for line in lines if re.match(r"^(?:not )?ok \d+\b", line)]
    require(outcomes == [f"{status} 1 - {expected_name}"], "absent, skipped, or non-unique test outcome")
    for summary in ("1..1", "# tests 1", "# cancelled 0", "# skipped 0", "# todo 0",
                    f"# pass {int(not failure)}", f"# fail {int(failure)}"):
        require(lines.count(summary) == 1, "incomplete TAP summary")
    if failure:
        error = re.search(r"^  error: (.*?)^  code: 'ERR_ASSERTION'$", text, re.S | re.M)
        require(error is not None and assertion in error.group(1), "wrong failure or assertion")


def verify_report(report, source, version, directory):
    q = directory / "platform/greenfield/qualification/handoff2"
    native = directory / "product/apps/server/src/sobol"
    runner = q / "isolated_mutations.py"
    manifest = q / "business-mutations.json"
    catalog = q / "TEST_CASE_REGISTRY.json"
    require(report["commit"] == source and report["nodeVersion"] == version and
            report["schema"] == "sobol.business-source-mutations.v1", "wrong mutation source or Node")
    for field, path in (("registrySha256", catalog), ("runnerSha256", runner), ("manifestSha256", manifest)):
        require(report[field] == digest(path), "changed qualification inputs")
    issued = {r["id"] for r in json.loads(catalog.read_bytes())["testCases"] if r["id"].startswith("MUT-")}
    require(issued == set(MANDATE), "changed issued mutation mandate")
    cases = json.loads(manifest.read_bytes())
    ids = [c["id"] for c in cases]
    mandatory = (issued - {"MUT-05"}) | {"MUT-05/transaction", "MUT-05/revision"}
    require(mandatory <= set(ids) and {i.split("/")[0] for i in ids} == issued, "missing mutation family or variant")
    rows = report["results"]
    require(len(ids) == len(set(ids)) == len(rows) and set(ids) == {r["id"] for r in rows}, "missing or duplicate result")
    observations = {r["id"]: r for r in rows}
    require(report["baselineTestCount"] == len({(c["testFile"], c["testName"]) for c in cases}),
            "wrong positive baseline count")
    for c in cases:
        row = observations[c["id"]]
        test = (q if c["testFile"].startswith("independent/") else native) / c["testFile"]
        original = (native / c["source"]).read_bytes()
        match, replacement = c["match"].encode(), c["replacement"].encode()
        require(original.count(match) == 1 and match != replacement, "mutation site drift")
        require((row["source"], row["test"], row["expectedAssertion"]) == (c["source"], c["testName"], c["assertion"]),
                "unexpected source, test or assertion")
        require(row["sourceSha256"] == sha(original) and row["mutatedSourceSha256"] == sha(original.replace(match, replacement))
                and row["testSha256"] == digest(test), "mutant, test or source bytes differ")
        require(row["killed"] is True and row["baseline"] == "passed" and type(row["observedExitCode"]) is int
                and row["observedExitCode"] == 1, "control did not distinguish the unmodified source from its mutant")
        for field, assertion in (("baselineTap", None), ("mutantTap", c["assertion"])):
            tap = row[field]
            require(sha(tap.encode()) == row[field+"Sha256"], "changed TAP bytes")
            verify_tap(tap, c["testName"], assertion)
    return observations


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True).strip()


def delivered_node(archive, stage, expected_archive):
    require(digest(archive) == expected_archive, "different delivered runtime archive")
    node = stage / "node"
    with tarfile.open(archive, mode="r|gz") as kit:
        for member in kit:
            if member.name != "generation/bin/node":
                continue
            require(member.isreg() and not node.exists(), "invalid or repeated Node archive member")
            with kit.extractfile(member) as stream, node.open("xb") as output:
                shutil.copyfileobj(stream, output)
    require(node.exists(), "delivered Node missing")
    node.chmod(0o500)
    return node


def review(repo, frozen, producer_report, node, expected_subject, expected_manifest, destination, replayed, replay_anchor, runtime_archive=None):
    repo, frozen = repo.resolve(), frozen.resolve()
    require(not destination.exists(), "expected a fresh review directory")
    dossier = frozen / "dossier"
    manifest = object_record(dossier / "manifest.json", expected_manifest)
    require(manifest["subject"] == expected_subject, "unexpected frozen subject")
    subject = object_record(dossier / "subject.json", expected_subject)
    require(subject["profile"] == H2_PROFILE, "different release profile")
    inputs = subject["inputs"]
    runtime, worker = validate_h2_delivery(dossier, inputs)
    def obj(name):
        return object_record(dossier / "objects" / inputs[name], inputs[name])
    scope = obj("migrationScope")
    closure = json.loads(read_pinned(dossier / "objects" / inputs["runtimeClosure"], inputs["runtimeClosure"], 32 << 20))
    source = git(repo, "rev-parse", "HEAD")
    lock = repo / "platform/greenfield/candidate.lock.json"
    require(inputs["candidateLock"] == digest(lock) and obj("candidateLock")["sources"]["t3"]["patchedTree"] == scope["productTree"]
            and inputs["reducer"] == digest(repo / "product/apps/server/src/sobol/orgTime.ts"), "release product source mismatch")
    require(scope["source"] == source and scope["productTree"] == git(repo, "rev-parse", "HEAD:product"), "release/source mismatch")
    require(git(repo, "status", "--porcelain", "--untracked-files=all", "--", "product/apps/server/src/sobol",
                "product/packages/contracts", "product/packages/shared", "platform/greenfield/qualification/handoff2") == "",
            "uncommitted candidate sources or tests")
    version = "v"+closure["node"]
    producer_bytes = bounded(producer_report, 4 << 20)
    witness = json.loads(producer_bytes)
    producer = verify_report(witness, source, version, repo)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp)
        output = stage / "public"
        output.mkdir()
        producer_file = output / "producer-mutations.json"
        producer_file.write_bytes(producer_bytes)
        replay_file = output / "replayed-mutations.json"
        if replayed is None:
            node = delivered_node(runtime_archive,stage,runtime["tarSha256"]) if runtime_archive else node.resolve(strict=True)
            require(node.name == "node" and closure["closure"]["files"]["bin/node"] == [digest(node), True],
                    "different Node executable")
            require(subprocess.check_output([node,"--version"], text=True).strip() == version, "different Node version")
            runner = repo / "platform/greenfield/qualification/handoff2/isolated_mutations.py"
            environment = {"PATH":str(node.parent)+os.pathsep+os.defpath, "HOME":tmp, "LANG":"C.UTF-8"}
            subprocess.run([sys.executable,"-B",runner,"--product",repo/"product","--output",replay_file],
                           env=environment, stdout=sys.stderr, check=True, timeout=900)
            witnessed = json.loads(replay_file.read_bytes())
            verify_report(witnessed, source, version, repo)
            witnessed["reproduction"] = {"subject":expected_subject,"producerReportSha256":sha(producer_bytes)}
            replay_file.write_bytes(canonical(witnessed))
            replay_hash = digest(replay_file)
            publish(output, destination)
            require(not output.exists(), "replay destination already exists")
            return {"source":source,"subject":expected_subject,"replaySha256":replay_hash}
        # This branch runs on a fresh signer. It reads both runner reports without executing candidate code.
        replay_bytes = read_pinned(replayed,replay_anchor)
        replay_record = json.loads(replay_bytes)
        require(replay_record.get("reproduction") == {"subject":expected_subject,"producerReportSha256":sha(producer_bytes)},
                "wrong independent replay subject or original observation")
        replay = verify_report(replay_record, source, version, repo)
        require(set(replay) == set(producer), "independent result population differs")
        replay_file.write_bytes(replay_bytes)
        private = stage / "reviewer.key"
        public = output / "reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",private], check=True)
        subprocess.run(["openssl","pkey","-in",private,"-pubout","-out",public], check=True)
        signer = key_identity(public)
        require(signer not in subject["producerKeys"], "producer identity cannot qualify mutations")
        trust = output / "trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{
            signer:{"publicKey":public.read_text(),"criteria":list(MANDATE)}}}))
        trust_anchor = digest(trust)
        observations = {p.name:digest(p) for p in (producer_file, replay_file)}
        evidence, receipts = dict(observations), {}
        for criterion in MANDATE:
            ids = sorted(i for i in replay if i.split("/")[0] == criterion)
            invariant = "INV-" + criterion.split("-")[1]
            controls = [{"invariant":invariant,"dimension":"targeted-mutation","outcome":"observed",
                         "evidence":digest(replay_file),"pointer":f"/results/{offset}/mutantTap",
                         "check":row["expectedAssertion"]}
                        for offset,row in enumerate(replay_record["results"]) if row["id"] in ids]
            index = output / (criterion + ".index.json")
            index.write_bytes(canonical({
                "format":"sobol.h2-execution.v1","subject":expected_subject,"criterion":criterion,"installed":False,
                "runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],
                "source":source,"variants":ids,"nodeVersion":version,"invariantEvidence":controls,
                "counts":{"executed":2*len(ids),"assertions":2*len(ids),"failed":0,"skipped":0},
                "observations":sorted(set(observations.values()))}))
            evidence[index.name] = digest(index)
            receipt = output / (criterion + ".receipt.json")
            receipts[receipt.name] = sign(dossier, expected_subject, H2_PROFILE, trust, trust_anchor, signer,
                                          private, criterion, "pass", [index], receipt)
        report = output / "review.json"
        report.write_bytes(canonical({
            "format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"source":source,"subject":expected_subject,
            "reviewer":signer,"trust":{"path":trust.name,"sha256":trust_anchor},"receipts":receipts,"evidence":evidence}))
        anchor = digest(report)
        publish(output, destination)
        require(not output.exists(), "review destination already exists")
        return {"subject":expected_subject,"reviewSha256":anchor,"trustSha256":trust_anchor,"criteria":list(MANDATE)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("repo", "frozen", "report", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    for key in ("subject", "manifest"):
        parser.add_argument("--"+key, required=True)
    binary = parser.add_mutually_exclusive_group()
    binary.add_argument("--node", type=Path, help="pinned executable on the replay runner")
    binary.add_argument("--runtime-archive", type=Path, help="extract Node from this exact runtime delivery")

    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--replay-only", action="store_true")
    mode.add_argument("--replayed", type=Path, help="public TAP report from the independent runner")
    parser.add_argument("--replay-sha256", help="digest from the independent replay runner output")
    args = parser.parse_args()
    if (args.replay_only and not (args.node or args.runtime_archive)) or (args.replayed and not args.replay_sha256):
        parser.error("supply --node or --runtime-archive for replay, or --replay-sha256 for signing")
    print(json.dumps(review(args.repo, args.frozen, args.report, args.node, args.subject, args.manifest, args.out, args.replayed, args.replay_sha256, args.runtime_archive), sort_keys=True))
