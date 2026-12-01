"""Reconcile E2E-03's three hosted pairs and their original exchange publications."""
import argparse
import hashlib
import json
import signal
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[2] / "ops/release"))
from assess import canonical, object_record, regular, require, validate_h2_delivery
from handoff_host import checked_runner, distinct_runners, replay_effect_window
from rendezvous import validate_target
from scenario_evidence import DEFINITIONS, assertion_id, exchange, installation_world, sha256

SCENARIO = "E2E-03"
PIN = DEFINITIONS[SCENARIO]
WORLD = "sobol.h2.scenario-variant-world.v1"
OPERATION = "sobol.h2.scenario-variant-operation.v1"
DONOR = {"S01","S02","S03","S04","S05","S06","S07","S08","S09","S10","S19","S21"}
SIGNALS = ("target","source","activated","late-checked")
RECHECKED = {"S10":{"atomic_publication"},"S12":{"distinct_host"},
             "S16":{"no_effects","no_new_physical_requests"},"S22":{"same_receipt","count_equal"}}


def original(path):
    if not path.exists():
        return None, None
    with regular(path) as stream:
        raw = stream.read((64 << 20) + 1)
    require(len(raw) <= 64 << 20, "transfer original exceeds 64 MiB")
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def primary_rows(rows, world, steps, role):
    """Require the enclosing world's bytes, frozen operation, and source host for every primary row."""
    found = {}
    world_sha = assertion_id(world)
    for row in rows:
        if not isinstance(row, dict) or row.get("scenarioId") != SCENARIO:
            continue
        command = row.get("schema") == OPERATION
        if not command and row.get("phase") != "frozen-harness-step":
            continue
        ident = row["stepId"]
        expected = steps[ident]
        require(row.get("worldSha256") == world_sha and row.get("surface") == world["variant"]
                and role == ("donor" if ident in DONOR else "receiver") and row.get("operation") == expected["operation"]
                and command == (expected["surface"] == "variant"), "transfer step belongs to another operation, role or world")
        if command:
            require(isinstance(row.get("request"), dict) and isinstance(row.get("response"), dict)
                    and row.get("requestSha256") == assertion_id(row["request"])
                    and row.get("responseSha256") == assertion_id(row["response"]), "transfer operation bytes differ")
        else:
            require(row.get("role") == role and isinstance(row.get("evidence"), dict)
                    and row.get("evidenceSha256") == assertion_id(row["evidence"]), "transfer harness evidence differs")
        found.setdefault(ident, []).append(row)
    return found


def inspect(root, signals_root, subject, runtime, definition, repository, run, attempt):
    steps = {step["id"]:step for step in definition["steps"]}
    result = {"format":"sobol.h2.installed-transfer-pairs.v1","subject":subject,"fixtureSha256":PIN,
              "repository":repository,"run":run,"attempt":attempt,"pairs":{}}
    seen_installations, seen_jobs, seen_reservations = set(), set(), set()
    for variant in definition["surfaces"]:
        pair = result["pairs"][variant] = {"roles":{},"signals":{}}
        hosts, receipts, runners, observed = {}, {}, {}, {}
        for role in ("donor","receiver"):
            folder = root/f"h2-installed-{variant}-{role}-{attempt}"
            runner, identity_sha = original(folder/"runner-identity.json")
            receipt, receipt_sha = original(folder/"receipt.json")
            item = pair["roles"][role] = {"runnerSha256":identity_sha,"receiptSha256":receipt_sha,"state":"missing"}
            if runner is not None:
                checked_runner(runner, variant, role)
                require((runner["repository"],runner["runId"],runner["attempt"]) == (repository,run,attempt)
                        and runner["jobId"] not in seen_jobs, "runner belongs to another attempt or was used twice")
                seen_jobs.add(runner["jobId"])
                runners[role] = runner
                item["jobId"] = runner["jobId"]
            if receipt is None:
                continue
            require(isinstance(receipt,dict) and receipt.get("generation")==runtime["generation"]
                    and receipt.get("runtimeSha256")==runtime["tarSha256"], "transfer report belongs to another runtime")
            schema = receipt.get("schema")
            if schema == "sobol.h2.receiver-counterexample.v1":
                require(receipt.get("disposition") == "hold", "unexpected counterexample disposition")
                item["state"] = "counterexample"
                rows = receipt.get("completed", [])
            else:
                machine = installation_world(receipt,SCENARIO,variant,role,PIN,runtime["tarSha256"],runtime["generation"])
                require(machine["installationSha256"] not in seen_installations, "installation reused across transfer slots")
                seen_installations.add(machine["installationSha256"])
                hosts[role], receipts[role] = machine, receipt
                item["state"] = "completed"
                rows = receipt["verified"]
            worlds = [row for row in rows if isinstance(row,dict) and row.get("schema")==WORLD and row.get("scenarioId")==SCENARIO]
            if worlds:
                require(len(worlds)==1, "duplicate transfer world")
                world = worlds[0]
                require(world.get("role")==role and world.get("variant")==variant and world.get("fixtureSha256")==PIN
                        and world.get("runtimeSha256")==runtime["tarSha256"] and world.get("generation")==runtime["generation"]
                        and all(sha256(world.get(k)) for k in ("installationSha256","bootSha256")), "wrong partial transfer world")
                observed.update(primary_rows(rows,world,steps,role))
            else:
                require(not any(isinstance(x,dict) and x.get("scenarioId")==SCENARIO and x.get("stepId") for x in rows),
                        "transfer observation has no enclosing world")

        pair["assignedDistinctRunners"] = len(runners)==2
        if len(runners)==2:
            distinct_runners(runners["donor"],runners["receiver"],variant)
        signals = {}
        for name in SIGNALS:
            signal, pin = original(signals_root/f"h2-cutover-{variant}-{name}-{attempt}"/(name+".json"))
            pair["signals"][name] = pin
            if signal is not None:
                signals[name] = signal
        target = signals.get("target")
        if target is not None:
            validate_target(target["target"])
            reservation = target["target"]["reservation"]
            require(reservation not in seen_reservations, "target reservation reused across surfaces")
            seen_reservations.add(reservation)
        pair["exchangeVerified"] = False
        pair["recheckedAssertions"] = {}
        if len(receipts)==2:
            exchange(receipts["donor"],receipts["receiver"],hosts["donor"],hosts["receiver"])
            if len(signals)==len(SIGNALS) and len(runners)==2:
                verify_publications(signals, receipts, runners, observed, variant, runtime)
                pair["exchangeVerified"] = True
                recheck_assertions(observed,receipts,runners,signals,variant)
                pair["recheckedAssertions"] = {step:[assertion_id(a) for a in steps[step]["assertions"]
                                                      if a["predicate"] in supported]
                                               for step,supported in RECHECKED.items()}
        pair["primaryRows"] = {step:[assertion_id(row) for row in observed.get(step,[])] for step in steps}
        pair["missingSteps"] = [step for step in steps if not observed.get(step)]
    pairs = list(result["pairs"].values())
    result["counts"] = {"expectedSteps":len(steps)*len(pairs),
                        "expectedAssertions":sum(len(s["assertions"]) for s in steps.values())*len(pairs),
                        "stepsWithBoundOriginals":sum(len(steps)-len(p["missingSteps"]) for p in pairs),
                        "verifiedExchanges":sum(p["exchangeVerified"] for p in pairs),
                        "recheckedAssertions":sum(len(refs) for p in pairs for refs in p["recheckedAssertions"].values()),
                        "assertionsWithIndependentReplay":sum(len(v) for v in RECHECKED.values())*len(pairs)}
    return result


def verify_publications(signals, receipts, runners, observed, variant, runtime):
    source, activated, late = (signals[k] for k in ("source","activated","late-checked"))
    donor, receiver = receipts["donor"], receipts["receiver"]
    exported = donor["hostExport"]
    require(source.get("phase") == exported["phase"] and all(sha256(source.get(k)) and source[k] == exported.get(k)
            for k in ("bundleSha256","manifestSha256","signerSha256","semanticSha256")), "published donor pins differ")
    seal = source["sealDigest"]
    require(seal == exported.get("sealDigest") and isinstance(seal,str) and seal.startswith("sha256:") and sha256(seal[7:]),
            "published source seal differs")
    require(all(key in activated and activated[key] == receiver.get(key) for key in
                ("activated","competingTarget","competingReceiverRefusal","otherReceiverRefused","resumedWork","receiverReplay"))
            and activated["activated"]["sealDigest"] == seal
            and activated["activated"]["phase"] == "receiver-authorized"
            and activated["activated"]["authority"] == signals["target"]["target"]["authority"]
            and receiver["otherReceiverRefused"] is True and activated["competingReceiverRefusal"]["httpStatus"] == 403
            and activated["competingReceiverRefusal"]["response"]["error"] == "FORBIDDEN", "receiver activation does not match the reserved target and donor seal")
    require(late.get("schema") == "sobol.h2.retired-tool-refusal.v1" and late.get("variant") == variant
            and late.get("runtimeSha256") == runtime["tarSha256"] and late.get("generation") == runtime["generation"]
            and late.get("sealDigest") == seal and late.get("observationSha256") == assertion_id(late["observation"]),
            "retired peer observation differs")
    checked = [x for x in receiver["verified"] if x.get("phase")=="peer-retired-response-refusal"]
    require(len(checked)==1 and checked[0]=={"phase":"peer-retired-response-refusal",**late},
            "receiver did not consume the donor's late observation")
    donor_late = observed.get("S21",[])
    require(len(donor_late)==1 and donor_late[0]["evidence"]["lateOldGenerationResponse"] == late["observation"]
            and donor_late[0]["evidence"]["receiverFreshWorkspace"] == receiver["resumedWork"]
            and late["replayEffectWindow"]["receiverReplaySha256"] == assertion_id(activated["receiverReplay"]),
            "donor did not bind the same late response, native resume and replay")
    distinct = observed.get("S12",[])
    require(len(distinct)==1 and distinct[0]["evidence"]["actions"]==runners
            and distinct[0]["evidence"]["donor"]==receiver["producer"] and distinct[0]["evidence"]["receiver"]==receiver["receiver"],
            "cross-host step differs from the original hosted assignments")


def recheck_assertions(observed, receipts, runners, signals, variant):
    """S10 process crash, S12 distinct hosts, S16 replay and S22 idempotent restore."""
    donor, receiver = receipts["donor"], receipts["receiver"]
    def one_step(step):
        rows = observed.get(step,[])
        require(len(rows) == 1, "expected one bound primary observation for " + step)
        return rows[0]

    crash = one_step("S10")["evidence"]
    process = crash["process"]
    require(crash["signal"] == process["signal"] == signal.SIGKILL.name and process["exitCode"] == -signal.SIGKILL
            and process["readyPid"] != process["stoppedPid"] and crash["donorBefore"] == crash["donorAfter"] == receiver["producer"]
            and crash["checkpointBefore"] == one_step("S08")["response"] == crash["checkpoint"]
            and crash["exportBefore"] == one_step("S09")["response"] == crash["export"]
            and crash["manifestBeforeSha256"] == crash["manifestSha256"] == signals["source"]["bundleSha256"],
            "S10: pre-crash and post-crash receipts or published bytes differ")

    # verify_publications has already joined the actual S12 assignments and both machine coordinates.
    recorded = [x for x in donor["verified"] if x.get("phase") == "actual-external-effect-with-lost-reply"]
    require(len(recorded)==1, "S16: missing original donor witness")
    exported = donor["hostExport"]
    # Rebuild the input to the installed comparator from independently retained receipts.
    replay_inputs = {"externalEffect":recorded[0],"producerRunner":runners["donor"],"scenarioVariant":variant,
                     "bundleSha256":exported["bundleSha256"],"semanticSha256":exported["semanticSha256"],
                     "entityCount":exported["entityCount"],"nativeCutover":{"sealDigest":exported["sealDigest"]},
                     "producer":receiver["producer"]}
    replay = one_step("S16")["evidence"]
    require(replay == receiver["receiverReplay"], "S16: original receiver replay differs")
    window = replay_effect_window(replay_inputs,replay,exported["witnessAfterReceiverResume"])
    require(window == signals["late-checked"]["replayEffectWindow"], "S16: late donor witness differs")

    restore = one_step("S15")["response"]
    lookup = one_step("S22")
    same = [x for x in receiver["verified"] if x.get("phase") == "same-restore-once"]
    require(len(same)==1 and same[0]["receipt"] == restore == lookup["response"]["data"]["receipt"]
            and same[0]["requestId"] == restore["requestId"] == lookup["request"]["args"]["requestId"]
            and same[0]["restoredBranch"] == restore["resultRef"]["scope"]["branchId"]
            and type(same[0]["restoredOrganizationCount"]) is int and same[0]["restoredOrganizationCount"] == 1,
            "S22: retry did not recover the original restore and exactly one target")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("dossier","root","signals","output"):
        p.add_argument(name,type=Path)
    p.add_argument("--assessment",type=Path,required=True)
    p.add_argument("--subject",required=True)
    p.add_argument("--repository",required=True)
    p.add_argument("--run",type=int,required=True)
    p.add_argument("--attempt",type=int,required=True)
    a = p.parse_args()
    subject = object_record(a.dossier/"subject.json",a.subject)
    delivery, _ = validate_h2_delivery(a.dossier,subject["inputs"])
    definition = object_record(next((HERE.parent/"fixtures/scenarios").glob(f"{SCENARIO}-*.json")),PIN)
    report = inspect(a.root,a.signals,a.subject,delivery,definition,a.repository,a.run,a.attempt)
    # assess.validate_h2_observation runs trace_evidence on each signed positive scenario.
    # This independent exchange check does not issue a release receipt.
    assessment = json.loads(a.assessment.read_bytes())
    require(assessment["subject"] == a.subject, "different assembled assessment subject")
    verdict = assessment["verified"].get(SCENARIO)
    require(verdict is not None or SCENARIO in assessment["missing"], "assessment lacks the E2E-03 decision")
    report["signedOutcome"] = verdict["outcome"] if verdict is not None else "missing"
    report["signedReceipt"] = verdict["receipt"] if verdict is not None else None
    a.output.write_bytes(canonical(report))
