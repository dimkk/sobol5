"""Recognize one terminal S15 counterexample on three distinct installed repair worlds."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import uuid

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "ops/release"))
from assess import H2_PROFILE, key_identity, object_record, read_pinned, require, validate_h2_delivery
from attest import sign
from repair_parity_bytes import HEX, canonical, parse, sha, verify_ed25519
from repair_parity_world import identity, single
from scenario_evidence import DEFINITIONS

CASE = "E2E-01"
VARIANTS = ("api", "mcp", "office")
DEFINITION = DEFINITIONS[CASE]


def frozen_inputs(frozen, subject_sha, manifest_sha):
    dossier = frozen / "dossier"
    require(object_record(dossier/"manifest.json", manifest_sha) ==
            {"format":"sobol.release-dossier/v1","subject":subject_sha,"receipts":[]}, "expected original frozen manifest")
    subject = object_record(dossier/"subject.json", subject_sha)
    require(subject["profile"] == H2_PROFILE, "unrelated release profile")
    runtime, worker = validate_h2_delivery(dossier, subject["inputs"])
    pin = subject["inputs"]["migrationScope"]
    source = object_record(dossier/"objects"/pin, pin)["source"]
    return subject, source, runtime["tarSha256"], runtime["generation"], worker["archiveSha256"]


def check_world(variant, read, runtime, generation, worker):
    """The terminal store observations establish failed admission independently of exception text."""
    store = SimpleNamespace(variant=variant, read=read, json=lambda n:parse(read(n)))
    raw = read("receipt.json")
    record = parse(raw)
    require(record["schema"] == "sobol.h2.receiver-counterexample.v1" and record["disposition"] == "hold"
            and record["phase"] == "run" and record["runtimeSha256"] == runtime and record["generation"] == generation,
            "different or non-counterexample installed receipt")
    rows = record["completed"]
    require([r["phase"] for r in rows if r.get("phase","").startswith(CASE+".S")] ==
            [f"{CASE}.S{n:02}" for n in range(1,15)], "different last completed native step")
    world = identity(store, rows, runtime, generation, worker, DEFINITION)
    produced, verdict, returned = (single(rows,"phase",CASE+"."+s) for s in ("S11","S13","S14"))
    resume = single(rows,"phase","installed-signed-repair-resume")
    require(rows[-1] == resume, "repair continued after reported failure")

    signed = store.json("public/grading-a/verdict.json")
    body = signed["body"]
    signed_raw = read("public/grading-a/signed-body.json")
    require(signed == verdict["frozenDecision"] == store.json("public/reviewer-a-verdict.json")
            and signed_raw == canonical(body) and body["format"] == "sobol.verdict.v1" and body["decision"] == "repair",
            "different original signed negative grade")
    grader = verify_ed25519(read("public/reviewer-a.pub"), signed_raw, signed["signature"])
    require(grader == verdict["signerSha256"] and verdict["slot"] == "a", "different original grader")
    args = returned["command"]["args"]
    receipt = returned["receipt"]
    prior = resume["priorProducer"]
    order = resume["producerWorkOrderId"]
    require(prior == body["evidence"]["producer"] and prior["threadId"] != body["evidence"]["reviewer"]["threadId"]
            and body["binding"]["workOrderId"] == prior["workOrderId"] == order == produced["orderId"] == args["producerWorkOrderId"]
            and produced["settlement"]["thread"] == prior["threadId"] and produced["settlement"]["attempt"] == prior["attemptId"]
            and produced["settlement"]["run"] == prior["runId"] and produced["settlement"]["native_session"] == prior["nativeSessionId"],
            "different signed original producer or sealed work order")
    require(args["verdict"] == "rejected" and args["signedEvidenceRef"] == verdict["signedEvidenceRef"] == returned["signedEvidenceRef"]
            and args["artifactRef"]["digest"] == "sha256:"+body["binding"]["artifact"] == produced["artifact"]["digest"]
            and args["criteriaRef"]["digest"] == "sha256:"+body["binding"]["criteria"]
            and receipt["status"] == "succeeded" and receipt["error"] is None and receipt["audit"]["operation"] == "acceptance.record"
            and receipt["audit"]["channel"] == "mcp" and receipt["audit"]["actorRef"] == "native:"+returned["binding"]["threadId"]
            and receipt["requestId"] == returned["command"]["requestId"] and receipt["resultRef"]["kind"] == "acceptance"
            and resume["signedReturnId"] == receipt["resultRef"]["id"], "repair activation is not bound to native return and signed feedback")
    keeper = resume["keeperBinding"]
    allowance = resume["allowanceBefore"]
    operation = resume["acceptedOperationId"]
    require(str(uuid.UUID(operation)) == operation and keeper["originId"] == resume["keeperWorkOrderId"]
            and all(keeper[k] for k in ("threadId","runId","attemptId","nativeSessionId"))
            and allowance["state"] == "active" and allowance["admissible"] is True and allowance["available"] > 0,
            "no issued keeper or remaining repair allowance")
    require(resume["providerReservations"] == [], "continued repair had admitted physical work")
    origins = []
    for field in ("whileKeeperLive", "lastOwnerObservation"):
        state = resume[field]
        activation = state["activation"]
        require(activation["status"] == "failed" and activation["error_code"] == "GENERATION_CHANGED"
                and activation["extent"] == "self" and activation["principal"] == "native:"+keeper["threadId"]
                and activation["root"] == allowance["order"] and activation["branch"] == allowance["branch"]
                and activation["org"] == returned["command"]["scope"]["organizationId"]
                and activation["branch"] == returned["command"]["scope"]["branchId"]
                and type(activation["generation"]) is int and activation["generation"] > prior["generation"],
                "different activation, issuer or nonterminal status")
        require(len(state["jobs"]) == 1 and state["producerPhysical"] == [] and state["keeperContinuation"] == [],
                "ambiguous or already active continuation")
        job = state["jobs"][0]
        require(job["order_id"] == order and job["order_key"] == activation["root"]
                and job["previous_thread"] == prior["threadId"] and job["thread"] and job["thread"] != prior["threadId"]
                and job["repair_marker"] == resume["signedReturnId"] and job["tree_oid"] == job["prior_tree"]
                and isinstance(job["tree_oid"],str) and len(job["tree_oid"]) in (40,64)
                and all(c in "0123456789abcdef" for c in job["tree_oid"])
                and all(type(job[k]) is int and job[k] == 0 for k in ("submitted","settled"))
                and all(job[k] is None for k in ("run","attempt","native_session","attempt_status","run_status")),
                "failed job is not the pending original signed repair continuation")
        origins.append((activation["generation"], job["thread"], job["tree_oid"]))
    require(origins[0] == origins[1], "the two receiver observations concern different jobs")
    return {"variant":variant,"receiptSha256":sha(raw),"worldSha256":sha(canonical(world)),
            "bootSha256":world["bootSha256"],"installationSha256":world["installationSha256"],"grader":grader,
            "returnRowSha256":sha(canonical(returned)),"resumeRowSha256":sha(canonical(resume)),
            "operation":"scope.resume","step":"S15","terminalStatus":"failed","errorCode":"GENERATION_CHANGED",
            "continuedNativeRuns":0,"continuedProviderRequests":0}


def verify_worlds(readers, runtime, generation, worker):
    require(set(readers) == set(VARIANTS), "all three separately acquired originals required")
    evidence = {v:check_world(v, readers[v], runtime, generation, worker) for v in VARIANTS}
    for key in ("receiptSha256","worldSha256","bootSha256","installationSha256","grader"):
        require(len({e[key] for e in evidence.values()}) == len(VARIANTS), "reused "+key)
    return evidence


def emit(frozen, destination, subject_sha, manifest_sha, readers, provenance):
    subject, source, runtime, generation, worker = frozen_inputs(frozen, subject_sha, manifest_sha)
    scenario = object_record(HERE.parent/"fixtures/scenarios/E2E-01-clean-install-repair.json", DEFINITION)
    steps = scenario["steps"]
    failed_step = next(i for i,s in enumerate(steps) if s["id"] == "S15")
    require(steps[failed_step]["operation"] == "scope.resume" and steps[failed_step]["surface"] == "mcp_native"
            and steps[failed_step]["input"]["nativeContinuation"], "missing mandatory installed continuation")
    worlds = verify_worlds(readers, runtime, generation, worker)
    require(set(provenance["variants"]) == set(VARIANTS) and
            all(provenance["variants"][v]["receiptSha256"] == worlds[v]["receiptSha256"] for v in VARIANTS),
            "acquisition metadata points to different receiver receipts")
    destination.mkdir(exist_ok=False)
    files = {}
    def retain(value):
        raw = canonical(value)
        pin = sha(raw)
        (destination / pin).write_bytes(raw)
        files[pin] = pin
        return pin
    observations = [retain({**worlds[v],"original":provenance["variants"][v]}) for v in VARIANTS]
    index_sha = retain({"format":"sobol.h2-execution.v1","criterion":CASE,"subject":subject_sha,"source":source,
            "runtimeSha256":runtime,"generation":generation,"workerSha256":worker,"installed":True,"scenario":DEFINITION,
            "counts":{"executed":3,"assertions":3,"failed":3,"skipped":(len(steps)-failed_step-1)*3},"channels":{v:1 for v in VARIANTS},
            "observations":observations,"failedOperation":{"step":"S15","operation":"scope.resume","required":"nativeContinuation"},
            "unreachedStepsPerWorld":[s["id"] for s in steps[failed_step+1:]],
            "provenance":{k:v for k,v in provenance.items() if k != "variants"}})
    with tempfile.TemporaryDirectory() as work:
        private = Path(work)/"review.key"
        public = destination/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",private],check=True)
        subprocess.run(["openssl","pkey","-in",private,"-pubout","-out",public],check=True)
        reviewer = key_identity(public)
        require(reviewer not in subject["producerKeys"], "producer cannot sign")
        trust = destination/"trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{reviewer:{"publicKey":public.read_text(),"criteria":[CASE]}}}))
        trust_sha = sha(trust.read_bytes())
        name = CASE+".receipt.json"
        signed = sign(frozen/"dossier",subject_sha,H2_PROFILE,trust,trust_sha,reviewer,private,CASE,"fail",
                      [destination/index_sha],destination/name)
    package = destination/"review.json"
    package.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"source":source,
        "subject":subject_sha,"reviewer":reviewer,"trust":{"path":"trust.json","sha256":trust_sha},
        "evidence":files,"receipts":{name:signed}}))
    return {"review":sha(package.read_bytes()),"trust":trust_sha}


def review(frozen, parity, destination, subject_sha, manifest_sha, parity_sha, run, attempt):
    _, source, runtime, generation, worker = frozen_inputs(frozen, subject_sha, manifest_sha)
    require(subprocess.check_output(["git","-C",HERE,"rev-parse","HEAD"],text=True).strip() == source, "different checkout")
    report = object_record(parity/"parity.json", parity_sha)
    require(report.get("format") == "sobol.h2.installed-repair-parity.v1" and report["scenarioId"] == CASE
            and report["step"] == "S21" and report["disposition"] == "hold" and report["source"] == source
            and report["fixtureSha256"] == DEFINITION and report["generation"] == generation and report["runtimeSha256"] == runtime
            and report["workerSha256"] == worker and (report["run"],report["attempt"]) == (run,attempt), "different report or release")
    origins = object_record(parity/"origins.json",report["originsSha256"])
    require(origins["format"] == "sobol.h2.repair-originals.v1" and set(origins["variants"]) == set(VARIANTS)
            and set(report["originalReceiptSha256"]) == set(VARIANTS), "missing original repair installations")
    def reader(variant):
        def read(name):
            entry = origins["variants"][variant][name]
            pin = entry["sha256"]
            require(HEX.fullmatch(pin), "invalid observation digest")
            data = read_pinned(parity/"blobs"/pin,pin,32<<20)
            require(len(data) == entry["bytes"], "different original size")
            return data
        return read
    lineage = {"run":run,"attempt":attempt,"paritySha256":parity_sha,"originsSha256":report["originsSha256"],"variants":{}}
    for v in VARIANTS:
        original = origins["variants"][v]["receipt.json"]["sha256"]
        require(original == report["originalReceiptSha256"][v], "missing original receipt linkage")
        lineage["variants"][v] = {"receiptSha256":original,"artifactName":f"h2-installed-repair-{v}-{attempt}"}
    return emit(frozen,destination,subject_sha,manifest_sha,{v:reader(v) for v in VARIANTS},lineage)


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("frozen","parity","destination"):
        p.add_argument(key,type=Path)
    for key in ("subject","manifest","parity-sha","run","attempt"):
        p.add_argument("--"+key,required=True)
    opt=p.parse_args()
    print(json.dumps(review(opt.frozen,opt.parity,opt.destination,opt.subject,opt.manifest,opt.parity_sha,opt.run,opt.attempt)))
