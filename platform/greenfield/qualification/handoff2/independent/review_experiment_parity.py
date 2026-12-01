"""Issue a scoped E2E-02 verdict only when the independent installed originals support that outcome."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[2] / "ops/release")]
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign
from compare_experiment_worlds import VARIANTS, WORLD_SCHEMA, digest, one
from experiment_predicates import evaluate
from observe_experiment_worlds import FIXTURE, FIXTURE_SHA, review as observe
from repair_parity_bytes import parse

CASE = "E2E-02"


def worker_files(root, runtime, generation, worker):
    originals = {}
    def read(name):
        raw = (root / "public" / name).read_bytes()
        originals["public/" + name] = sha(raw)
        return raw
    image = parse(read("oci-image.json"))
    actual = parse(read("oci.json"))
    pinned = parse(read("installed-worker-store.json"))
    require(pinned == {**actual, "runtimeSha256":runtime, "generation":generation}
            and image["archiveSha256"] == worker and actual["scope"] == "receiving-account-rootless-store"
            and all(actual[k] == v for k,v in image.items()) and actual["networkInterfaces"] == ["lo"]
            and actual["receiverUid"] > 0 and all(actual[k] is True for k in
                ("workerStarted","workerRetired","accountDefaultStoreVerified","independentRootlessChromiumDom"))
            and read("browser.txt").decode().strip() == actual["workerNode"], "experiment worker differs from frozen OCI")
    return originals


def witnessed_operations(raw, rows, audit, required_speeds):
    failures, gaps = [], []
    replay = audit.get("replay", {})
    reason = raw.get("reason", "")
    if (raw.get("schema") == "sobol.h2.receiver-counterexample.v1" and raw.get("phase") == "receive"
            and raw.get("file") == "office_mcp_scenario.py" and raw.get("errorType") == "AssertionError"
            and reason == "Installed Office phase historical-research-replay failed (TimeoutError)"
            and re.fullmatch(r"playback\.(?:sample|[0-9]+(?:\.[a-z-]+)?)", str(replay.get("activeCheck","")))
            and replay.get("completed") is False and replay.get("screenshots",0) >= 18 and replay.get("repetitions") == 2
            and audit["steps"]["S04"]["observations"] and not audit["steps"]["S05"]["observations"]):
        phase = replay["activeCheck"]
        match = re.fullmatch(r"playback\.([0-9]+)(?:\.(first-render|second-render))?", phase)
        evidence = [audit["files"]["public/historical-replay/office-historical-replay.json"]["sha256"]]
        if match and int(match[1]) in required_speeds and int(match[1]) not in replay.get("speeds",[]):
            failures.append({"step":"S05", "finding":"required historical replay timed out at " + phase, "evidence":evidence})
        else:
            gaps.append({"step":"S05", "finding":"observer stopped without completing the frozen replay evidence at " + phase,
                         "evidence":evidence})
    for r in rows:
        if r.get("scenarioId") != CASE or r.get("stepId") != "S07" or r.get("phase") != "fork-response-already-delivered-to-model":
            continue
        model = r.get("modelToolCall", {})
        delivery = model.get("forkModelDelivery")
        recovery = [v for v in rows if v.get("phase") == "advisor-recovers-committed-fork"]
        if not delivery or not recovery:
            continue
        require(len(recovery) == 1 and r["transportResponseLost"] is False and r["actualBoundary"] == "model"
                and model["discardedAtModel"] is True and model["operation"] == "branch.fork"
                and re.fullmatch("[a-f0-9]{64}", model["physicalRequestSha256"]), "ambiguous fork loss observation")
        issuer, result = delivery["issuer"], delivery["result"]
        content = result["content"]
        receipt = parse(content.encode())
        require(issuer["role"] == "assistant" and issuer["toolName"] == "execute"
                and result["role"] == "tool" and issuer["toolCallId"] == result["toolCallId"] == model["toolCallId"]
                and sha(content.encode()) == result["contentSha256"] and receipt == recovery[0]["queried"] == recovery[0]["retried"]
                and receipt["requestId"] == r["requestId"] == recovery[0]["request"]["requestId"]
                and receipt["audit"]["operation"] == "branch.fork" and receipt["audit"]["channel"] == "mcp"
                and receipt["audit"]["actorRef"].startswith("native:") and receipt["status"] == "succeeded"
                and receipt["commitSeq"] > 0, "paid fork delivery differs from the original durable operation and identical retry")
        gaps.append({"step":"S07", "finding":"transport loss was not exercised; the original committed fork response reached the model",
                         "evidence":[digest(r),digest(recovery[0]),model["physicalRequestSha256"]]})
    return failures, gaps


def adjudicate(paths, runtime, generation, worker):
    scenario = parse(FIXTURE.read_bytes())
    original = observe(paths, FIXTURE, runtime, generation)
    worlds = original["stepInventory"]["worlds"]
    require(set(worlds) == set(original.get("worlds",{})) == set(VARIANTS) and all(w["originalsChecked"] for w in worlds.values())
            and len({w["world"]["installationSha256"] for w in worlds.values()}) == len(VARIANTS),
            "require three distinct, independently bound original installations")
    steps = {s["id"]:s for s in scenario["steps"]}
    results = {}
    for variant, path in paths.items():
        raw = parse(path.read_bytes())
        terminal = raw["schema"] == "sobol.h2.installed-experiment.v1"
        require(terminal or (raw["schema"] == "sobol.h2.receiver-counterexample.v1" and raw["disposition"] == "hold"),
                "unexpected original experiment completion schema")
        rows = raw["verified" if terminal else "completed"]
        world = one([r for r in rows if r.get("scenarioId") == CASE], "schema", WORLD_SCHEMA)
        audit = worlds[variant]
        checks = evaluate(rows, world, steps)
        failures, gaps = witnessed_operations(raw, rows, audit, steps["S05"]["input"]["speeds"])
        checked = [c for entries in checks.values() for c in entries]
        failed = any(c["passed"] is False for c in checked)
        results[variant] = {"installation":audit["world"], "artifact":audit.get("artifact"), "originalReceipt":sha(path.read_bytes()), "originalFiles":audit["files"],
            "workerSources":worker_files(path.parent,runtime,generation,worker), "steps":audit["steps"], "fixtureChecks":checks,
            "operationFailures":failures, "unexercisedConditions":gaps, "installed":audit["installed"], "terminal":terminal,
            "counts":{"reportedOperations":sum(bool(s["observations"]) for s in audit["steps"].values()),
                      "replayedPredicates":len(checked), "failedPredicates":sum(not c["passed"] for c in checked),
                      "failedOperations":len(failures)},
            "outcome":"fail" if failures or failed else ("complete_needs_full_review" if terminal else "not_run")}
    outcomes = {r["outcome"] for r in results.values()}
    outcome = "fail" if "fail" in outcomes else ("not_run" if "not_run" in outcomes else None)
    if outcome is None:
        raise ValueError("all worlds completed; a positive verdict requires all 63 operations, 24 native bindings and 72 independent predicates")
    return {"criterion":CASE, "outcome":outcome,"scenario":FIXTURE_SHA,"worlds":results,
            "required":{"operations":len(steps)*len(VARIANTS),"assertions":len(VARIANTS)*sum(len(s["assertions"]) for s in steps.values())},
            "runtimeSha256":runtime,"generation":generation,"workerSha256":worker}, original


def review(frozen, parity, installed, destination, subject_sha, manifest_sha, parity_sha, run, attempt):
    require(all(re.fullmatch(r"[1-9][0-9]*", v) for v in (run,attempt)) and
            os.environ.get("GITHUB_RUN_ID") == run and os.environ.get("GITHUB_RUN_ATTEMPT") == attempt,
            "release run and installed experiment coordinates differ")
    dossier = frozen / "dossier"
    require(object_record(dossier/"manifest.json",manifest_sha) ==
            {"format":"sobol.release-dossier/v1","subject":subject_sha,"receipts":[]}, "different frozen release")
    subject = object_record(dossier/"subject.json",subject_sha)
    require(subject["profile"] == H2_PROFILE, "wrong release profile")
    runtime, worker = validate_h2_delivery(dossier,subject["inputs"])
    scope = subject["inputs"]["migrationScope"]
    source = object_record(dossier/"objects"/scope,scope)["source"]
    repo = HERE.parents[4]
    require(subprocess.check_output(["git","-C",repo,"rev-parse","HEAD"],text=True).strip() == source, "different source")
    for path in (Path(__file__).resolve(), HERE/"experiment_predicates.py", HERE/"observe_experiment_worlds.py",
                 HERE.parent/"compare_experiment_worlds.py", HERE/"repair_parity_bytes.py", HERE.parent/"advisor_scenario.py",
                 HERE.parent/"experiment_scenario.py", HERE.parent/"experiment_results.py", HERE.parent/"branch_barrier.py", HERE.parent/"native_mcp.py",
                 HERE.parent/"scenario_office.mjs", HERE.parent/"scenario_office_experiment.mjs", FIXTURE):
        require(path.read_bytes() == subprocess.check_output(["git","-C",repo,"show",source+":"+str(path.relative_to(repo))]),
                "untracked independent source")
    paths = {v:installed/("h2-installed-experiment"+("" if v == "api" else "-"+v)+"-"+attempt)/"receipt.json" for v in VARIANTS}
    result, replay = adjudicate(paths, runtime["tarSha256"], runtime["generation"], worker["archiveSha256"])
    require(replay == object_record(parity/"parity.json",parity_sha,32<<20), "parity differs from same-run independently re-read originals")
    for variant, path in paths.items():
        read_pinned(parity/"originals"/variant/"receipt.json", result["worlds"][variant]["originalReceipt"], 32<<20)
        read_pinned(path,result["worlds"][variant]["originalReceipt"],32<<20)
    result.update(format="sobol.h2.e2e02-independent-observations.v1",source=source,subject=subject_sha,
                  run=run,attempt=attempt,parity=parity_sha)
    destination.mkdir(exist_ok=False)
    observation = destination/"experiment-observations.json"
    observation.write_bytes(canonical(result))
    files = {observation.name:sha(observation.read_bytes())}
    with tempfile.TemporaryDirectory() as temp:
        private = Path(temp)/"review.key"
        public = destination/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",private],check=True)
        subprocess.run(["openssl","pkey","-in",private,"-pubout","-out",public],check=True)
        signer = key_identity(public)
        require(signer not in subject["producerKeys"], "producer cannot sign the independent experiment")
        trust = destination/"trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{signer:{"publicKey":public.read_text(),"criteria":[CASE]}}}))
        trust_sha = sha(trust.read_bytes())
        receipt = destination/(CASE+".receipt.json")
        receipt_sha = sign(dossier,subject_sha,H2_PROFILE,trust,trust_sha,signer,private,CASE,result["outcome"],[observation],receipt)
    package = destination/"review.json"
    package.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"source":source,
        "subject":subject_sha,"reviewer":signer,"trust":{"path":"trust.json","sha256":trust_sha},
        "evidence":files,"receipts":{receipt.name:receipt_sha}}))
    return {"outcome":result["outcome"],"review":sha(package.read_bytes()),"trust":trust_sha}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen","parity","installed","destination"):
        parser.add_argument(name, type=Path)
    for name in ("subject","manifest","parity-sha","run","attempt"):
        parser.add_argument("--"+name,required=True)
    a = parser.parse_args()
    print(json.dumps(review(a.frozen,a.parity,a.installed,a.destination,a.subject,a.manifest,a.parity_sha,a.run,a.attempt)))
