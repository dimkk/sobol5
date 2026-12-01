"""Issue a detached PERF-03 counterexample for the installed five-tab campaign."""
import argparse
import io
import json
import math
import re
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "ops/release"))
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign

CASE = "PERF-03"
BASE = "platform/greenfield/qualification/handoff2/"
# These versions perform the actual installed RPC, pace it, and record the renderer projections.
AUDITED = {
    "office_pressure.mjs": "f8d5ddbeb6d42ddf50774ffff14343b7319e2b6638c41b4249ed97c1a95bc091",
    "office_profile_host.py": "3fb38701a4efa0e630ed77020fc8eab1c484827f836b5ebcb48a969cceceb719",
    "office_profile_cli.mjs": "b61876908c7936046d145f950fdfa8147cd7ca4cd824b213da8bc3710780d6a7",
    "qualify_office_profile.sh": "a0afd6a568babe6a632882ccb24dce7153011381938ee668b84b295e611dc30f",
    "OFFICE_ACCEPTANCE.md": "1d5a90ed63995f4ce10603c16c6f52abeb0283fe48148dc19d28714fa05bd290",
    "TEST_CASE_REGISTRY.json": "a41cd2314c94d8bde6792406a649898db99858f294f75170dd2ba200404dad21",
}
DISTINCT_HISTORY = "015ec85d8b61f95b57a7ac1c9eed0d23cf68e50c502181f403ce622d2e80e418"
MEMBERS = {"office-installed-receipt.json", "office-pressure.json", "office-load-progress.json",
           "office-history-progress.json"}
LIMITS = {"steady": 50, "burst": 500, "burstSeconds": 10, "clients": 5, "frameBytes": 65536,
          "localMs": 1000, "scoped10kMs": 2000, "overheadPct": 5}


def git(*args):
    return subprocess.check_output(["git", "-C", HERE, *args])


def require_uint(n):
    require(type(n) is int and n >= 0, "invalid observation count")
    return n


def provenance(meta, source):
    run, job, artifact = (meta[k] for k in ("run", "job", "artifact"))
    origin = artifact["workflow_run"]
    steps = {s["name"]: s["conclusion"] for s in job["steps"]}
    workflow_head = run["head_sha"]
    if run["event"] == "pull_request":
        checkout_heads = {p["head"]["sha"] for p in run["pull_requests"]
                          if p["head"]["repo"]["id"] == run["repository"]["id"]}
    else:
        checkout_heads = {workflow_head}
    require(run["repository"]["full_name"] == "dimkk/sobol5" and
            run["repository"]["id"] == origin["repository_id"] == origin["head_repository_id"] and
            run["id"] == job["run_id"] == origin["id"] and job["run_attempt"] == run["run_attempt"] and
            run["event"] in ("push","pull_request","workflow_dispatch") and run["head_branch"] == origin["head_branch"] and
            run["path"] == ".github/workflows/candidate.yml" and workflow_head == job["head_sha"] == origin["head_sha"]
            and source in checkout_heads and
            job["name"] in ("installed-office-browser-profile / packaged-office (pressure)",
                            "installed-office-pressure / packaged-office (pressure)") and
            job["status"] == "completed" and job["conclusion"] in ("success", "failure") and
            steps.get("Measure installed Office on a dedicated Linux receiver") == job["conclusion"] and
            steps.get("Retain Chromium measurements, stable screenshots and installed generation identity") == "success"
            and artifact["name"] == "installed-office-browser-pressure" and artifact["expired"] is False and
            job["started_at"] <= artifact["created_at"] <= job["completed_at"]
            and re.fullmatch("sha256:[0-9a-f]{64}", artifact["digest"]), "other receiver job, source, attempt or archive")
    return run, job, artifact


def retained_history(report, progress):
    goals = (10_000, 100_000, 1_000_000)
    rows = report["history"]
    total = require_uint(report["durableReceipts"])
    counts = report["phaseCounts"]
    base = require_uint(report["fixture"]["commitSeq"])
    require(type(rows) is list and 0 < len(rows) <= len(goals) and
            set(counts) == {"initial-pause", "confirm-paused", "headless-before", "five-clients", "headless-after",
                            "steady", "burst", "history"} and total == sum(require_uint(n) for n in counts.values()) and
            report["completedAtCommitSeq"] == base + total and
            re.fullmatch(r"[a-f0-9]{64}", report["receiptSequenceSha256"]), "inconsistent native receipt corpus")
    completed = []
    for position, row in enumerate(rows):
        goal = goals[position]
        require(require_uint(row["target"]) == goal, "out-of-order history target")
        if "reached" in row:
            require(set(row) == {"target", "reached", "committed", "reason"} and row["reached"] is False
                    and row["reason"] == "receiver time budget exhausted" and position == len(rows) - 1
                    and require_uint(row["committed"]) == total and (goals[position-1] if position else 0) <= total < goal,
                    "invalid terminal partial history")
            break
        require(require_uint(row["successfullyCommittedNativeCommands"]) == goal
                and row["eventsReadMs"]["samples"] == 20 and row["compareMs"]["samples"] == 5,
                "incomplete historical measurements")
        completed.append(row)
    require(progress["history"] == completed and progress["baselines"] == report["baselines"],
            "different historical samples or baselines")
    if len(completed) == len(rows):
        require(len(completed) == len(goals) and total == goals[-1] and progress["phaseCounts"] == counts,
                "missing completed native history")
    else:
        # The receiver persists a verified prefix at each milestone, then every 10,016 writes.
        # Only the final report contains the terminal timeout marker and the last batch count.
        prefix = progress["phaseCounts"]
        require(set(prefix) == set(counts) and "history" in counts and
                all(prefix[k] == counts[k] for k in counts if k != "history"),
                "unrelated counters changed in history prefix")
        prefix_total = sum(require_uint(n) for n in prefix.values())
        require(0 <= total - prefix_total < 10_048 and prefix["history"] <= counts["history"]
                and (completed[-1]["target"] if completed else 0) <= prefix_total,
                "history progress is not a bounded prefix")
        if "committed" in progress or "lastSeq" in progress:
            require(require_uint(progress["committed"]) == prefix_total and progress["lastSeq"] == base + prefix_total
                    and prefix_total % 10_016 < 32, "inconsistent history progress watermark")
        else:
            require(completed and prefix_total == completed[-1]["target"], "history prefix has no persisted watermark")
    return completed


def validate_distinct_history(report, completed):
    fixture_head, branch = report["fixture"]["commitSeq"], report["scope"]["branchId"]
    for row in completed:
        count = row["successfullyCommittedNativeCommands"]
        cuts = [fixture_head + count * n // 100 for n in (10, 40, 80, 95)]
        require(row["cuts"] == cuts and row["beforeReads"] == row["afterReads"] and
                row["beforeReads"]["commitSeq"] == fixture_head + count and row["beforeReads"]["branchId"] == branch,
                "changed live journal or historical sampling points")
        samples = row["distinctPairs"]
        expected = [(cuts[a], cuts[b]) for a,b in ((0,1),(0,2),(0,3),(3,0),(1,3))]
        require([(p["left"]["commitSeq"],p["right"]["commitSeq"]) for p in samples] == expected
                and all(p["left"]["branchId"] == p["right"]["branchId"] == branch and
                        type(p["responseBytes"]) is int and p["responseBytes"] > 0 and
                        re.fullmatch(r"[a-f0-9]{64}",p["responseSha256"]) for p in samples)
                and len({p["responseSha256"] for p in samples}) == 5, "distinct fixed-cut response identities")
        elapsed = sorted(p["elapsedMs"] for p in samples)
        require(all(type(n) in (float,int) and math.isfinite(n) and n > 0 for n in elapsed)
                and row["distinctCompareMs"] == {"samples":5,"p50":elapsed[2],"p95":elapsed[-1],
                                                  "p99":elapsed[-1],"max":elapsed[-1]}, "distinct compare latency")


def inspect_profile(report, loaded, history):
    require(report["schemaVersion"] == "sobol.office-pressure.v1" and report["thresholds"] == LIMITS
            and report["seed"] == 4387, "unsupported campaign and thresholds")
    for earlier in (loaded, history):
        for key in ("scope", "fixture", "phases", "thresholds", "hardware", "seed"):
            require(canonical(earlier[key]) == canonical(report[key]), "different pressure checkpoint: " + key)
    counts = report["phaseCounts"]
    tabs = report["browserRpcProfile"]["clients"]
    require(all(type(t["slowed"]) is bool and type(t["client"]) is int for t in tabs) and
            [t["client"] for t in tabs] == list(range(1, 6)) and
            [t["slowed"] for t in tabs] == [False]*4 + [True], "five distinct tabs and one slow tab required")
    for tab in tabs:
        phases = {p["phase"]: p["procedures"] for p in tab["phases"]}
        require({"startup", "steady", "burst"} <= phases.keys() and
                any(p["procedure"] == "sobol.officeObserve" and p["sent"] >= 1 for p in phases["startup"]),
                "missing authenticated browser stream")
    failed = []
    summaries = []
    require(len(report["phases"]) == 2 and
            [counts[k] for k in ("initial-pause", "confirm-paused", "headless-before", "five-clients", "headless-after")] ==
            [1, 1, 80, 80, 80], "wrong pressure phase inventory")
    last_cut = require_uint(report["fixture"]["commitSeq"]) + 1 + 1 + 80 + 80
    for p, label, rate, seconds in zip(report["phases"], ("steady", "burst"), (50, 500), (30, 10)):
        target = rate * seconds
        success, skipped, window = [require_uint(p[k]) for k in ("successful", "skipped", "maxAcksInTargetWindow")]
        require((p["name"], p["targetRate"], p["seconds"], p["scheduled"]) == (label, rate, seconds, target)
                and counts[label] == success and success > 0 and success + skipped == target and 0 < window <= success and
                p["ackMs"]["samples"] == success and 0 < p["outstandingPeak"] <= 64,
                "substituted scheduling or incomplete writer accounting")
        require(p["committedThrough"] == last_cut + success, "acknowledgements differ from native commit interval")
        start_cut, last_cut = last_cut, p["committedThrough"]
        clients = p["clients"]
        require(all(type(c["slowed"]) is bool for c in clients) and [c["slowed"] for c in clients] == [False]*4 + [True] and
                all(c["streamSubscriptions"] > 0 and 0 < c["maxFrameBytes"] and
                    0 <= require_uint(c["observedEligible"]) <= success and
                    (c["observedEligible"] < success or c["renderedThrough"] >= last_cut) and
                    c["submitToVisibleMs"]["samples"] == c["observedEligible"] for c in clients),
                "incomplete renderer accounting")
        # A failed target window is independently sufficient. Submit-to-render includes admission time.
        if window < target:
            failed.append({"phase":label, "targetAcksInWindow":target, "observedMaxAcksInWindow":window})
        summaries.append({"phase":label, "fromExclusive":start_cut, "throughInclusive":last_cut, "offered":target, "successful":success, "writerNotSubmitted":skipped,
                          "maxAcksInWindow":window, "seconds":seconds, "domEligible":[c["observedEligible"] for c in clients]})
    # This producer version did not retain queue bytes/refs, drops and recovery, or a calibrated commit clock.
    return ("fail" if failed else "not_run"), failed, summaries


def replay(a):
    dossier = a.frozen / "dossier"
    freeze = object_record(dossier/"manifest.json", a.manifest)
    subject = object_record(dossier/"subject.json", a.subject)
    require(freeze == {"format":"sobol.release-dossier/v1","subject":a.subject,"receipts":[]}
            and subject["profile"] == H2_PROFILE, "wrong frozen release")
    inputs = subject["inputs"]
    migration = object_record(dossier/"objects"/inputs["migrationScope"], inputs["migrationScope"])
    source = migration["source"]
    require(source == a.source and re.fullmatch("[0-9a-f]{40}", source), "different subject source")
    actual_inputs = {name:sha(git("show",source+":"+BASE+name)) for name in AUDITED}
    for name, anchor in AUDITED.items():
        allowed = {anchor,DISTINCT_HISTORY} if name == "office_pressure.mjs" else {anchor}
        require(actual_inputs[name] in allowed, "unaudited pressure observer or contract: " + name)
    runtime, worker = validate_h2_delivery(dossier, inputs)
    run, job, artifact = provenance(object_record(a.provenance, a.provenance_sha), source)
    archive_sha = artifact["digest"].removeprefix("sha256:")
    raw = read_pinned(a.archive, archive_sha, 8 << 20)
    require(len(raw) == artifact["size_in_bytes"], "wrong pressure archive size")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries = z.infolist()
        require(len(entries) == len(MEMBERS) and {e.filename for e in entries} == MEMBERS
                and all(0 < e.file_size <= 4 << 20 for e in entries), "incomplete original pressure archive")
        members = {e.filename:z.read(e) for e in entries}
    receipt = json.loads(members["office-installed-receipt.json"])
    primary = members["office-pressure.json"]
    require(receipt["schemaVersion"] == "sobol.office-browser-installed.v1" and receipt["mode"] == "pressure" and
            receipt["generation"] == runtime["generation"] and receipt["runtimeSha256"] == runtime["tarSha256"] and
            receipt["reportSha256"] == sha(primary) and receipt["qualified"] is (job["conclusion"] == "success")
            and require_uint(receipt["modelAttemptDelta"]) == require_uint(receipt["physicalProviderRequests"]) == 0,
            "different installed kit, pressure report or job conclusion")
    report = json.loads(primary)
    history = json.loads(members["office-history-progress.json"])
    completed = retained_history(report, history)
    if actual_inputs["office_pressure.mjs"] == DISTINCT_HISTORY:
        validate_distinct_history(report, completed)
    outcome, failed, phases = inspect_profile(report, json.loads(members["office-load-progress.json"]), history)
    if len(completed) < len(report["history"]):
        require(outcome == "fail" and failed, "partial history without an independent failed load window")
    require(outcome != "fail" or receipt["qualified"] is False, "measured failure conflicts with completed receiver")
    verifier = git("rev-parse","HEAD").decode().strip()
    require(verifier == a.verifier and git("show",verifier+":"+BASE+"independent/"+Path(__file__).name) ==
            Path(__file__).read_bytes(), "uncommitted or different detached verifier")
    observed = {"format":"sobol.h2.pressure-review.v1", "source":source, "subject":a.subject, "verifier":verifier,
                "observerInputs":actual_inputs, "repo":run["repository"]["full_name"], "run":run["id"], "attempt":job["run_attempt"],
                "job":job["id"], "artifact":artifact["id"], "zipSha256":archive_sha, "archiveMembers":{k:sha(v) for k,v in members.items()},
                "installedRuntime":runtime["tarSha256"], "generation":runtime["generation"], "worker":worker["archiveSha256"],
                "durableReceipts":report["durableReceipts"], "receiptSequenceSha256":report["receiptSequenceSha256"],
                "tabs":5, "slowedTab":5, "phases":phases, "violated":failed, "verdict":outcome,
                "unmeasured":["per-client queue bytes and references","overflow, drops and explicit resnapshot","calibrated commit-to-visible latency"]}
    if len(completed) < len(report["history"]):
        observed["incompleteHistory"] = {"target":report["history"][-1]["target"], "retained":report["durableReceipts"],
                                         "completedTargets":[row["target"] for row in completed]}
    a.output.mkdir()
    witness = a.output/"pressure-review.json"
    witness.write_bytes(canonical(observed))
    index = a.output/(CASE+".index.json")
    index.write_bytes(canonical({"format":"sobol.h2-execution.v1","source":source,"subject":a.subject,"criterion":CASE,
         "runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],"installed":True,
         "counts":{"executed":2,"assertions":2,"failed":len(failed),"skipped":0},"observations":[sha(witness.read_bytes())]}))
    if not a.private_key:
        return {"outcome":outcome,"violated":failed,"index":sha(index.read_bytes())}
    authority = object_record(a.trust, a.trust_sha)
    require(authority["format"] == "sobol.release-trust/v1" and len(authority["reviewers"]) == 1, "invalid external mandate")
    signer, mandate = next(iter(authority["reviewers"].items()))
    public = a.output/"reviewer.pub"
    public.write_text(mandate["publicKey"])
    require(mandate["criteria"] == [CASE] and key_identity(public) == signer and signer not in subject["producerKeys"],
            "pressure mandate differs from assigned scope")
    (a.output/"trust.json").write_bytes(read_pinned(a.trust, a.trust_sha))
    signed = a.output/(CASE+".receipt.json")
    receipt_sha = sign(dossier,a.subject,H2_PROFILE,a.trust,a.trust_sha,signer,a.private_key,CASE,outcome,[index],signed)
    package = a.output/"review.json"
    package.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"source":source,
            "subject":a.subject,"reviewer":signer,"trust":{"path":"trust.json","sha256":a.trust_sha},
            "receipts":{signed.name:receipt_sha},"evidence":{p.name:sha(p.read_bytes()) for p in (witness,index)}}))
    return {"outcome":outcome, "review":sha(package.read_bytes()), "trust":a.trust_sha, "receipt":receipt_sha}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen", "archive", "provenance", "output"):
        cli.add_argument("--"+name, type=Path, required=True)
    for name in ("subject", "source", "manifest", "verifier", "provenance-sha"):
        cli.add_argument("--"+name, required=True)
    cli.add_argument("--private-key",type=Path)
    cli.add_argument("--trust",type=Path)
    cli.add_argument("--trust-sha")
    a = cli.parse_args()
    if any((a.private_key,a.trust,a.trust_sha)) and not all((a.private_key,a.trust,a.trust_sha)):
        cli.error("signing requires the external key and independently pinned single-criterion trust")
    print(json.dumps(replay(a), sort_keys=True))
