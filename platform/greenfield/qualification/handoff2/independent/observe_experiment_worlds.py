"""Preserve original per-step coordinates and physical sources for all installed E2E-02 variants."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
from subprocess import SubprocessError

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from compare_experiment_worlds import VARIANTS, WORLD_SCHEMA, compare, digest, one
from repair_parity_bytes import browser_outcome, canonical, normalized_screenshot, parse, require, sha, verify_ed25519

FIXTURE = HERE.parent / "fixtures/scenarios/E2E-02-history-fork-experiment.json"
FIXTURE_SHA = "6457b72e566020b640bcc9c7f60c422e0b3dfeed5b8d8b1878ffed2d4b2ec9b6"
ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, SubprocessError)
COUNTS = {"branches", "grants", "commits", "nativeOrders", "activations", "charges", "modelAttempts", "providerRequests"}


def gallery(folder, report, read):
    names = []
    for shot in report["shots"]:
        file = shot["file"]
        require(re.fullmatch(r"[a-zA-Z0-9-]+\.png", file) and file not in names, "invalid or repeated screenshot name")
        names.append(file)
        raw = read(folder + "/" + file)
        require(raw.startswith(b"\x89PNG\r\n\x1a\n") and sha(raw) == shot["sha256"], "physical screenshot bytes differ")
    return set(names)


def branch_grade(slot, award, read, clean):
    prefix = "public/grading-" + slot + "/"
    artifact = read(prefix + "artifact.mjs")
    observed = parse(read(prefix + "observed.json"))
    png = read(prefix + "tally.png")
    browser_outcome(observed, png, artifact, clean, "accepted")
    normalized_screenshot(observed["evidence"], read(prefix + "tally-normalized.png"))
    verdict = read(prefix + "verdict.json")
    signed = parse(verdict)
    body = signed["body"]
    signed_body = read(prefix + "signed-body.json")
    require(verdict == canonical(signed) == read("public/reviewer-" + slot + "-verdict.json")
            and signed_body == canonical(body) and body["format"] == "sobol.verdict.v1"
            and body["decision"] == "accepted", "signed branch verdict differs")
    reviewer = verify_ed25519(read("public/reviewer-" + slot + ".pub"), signed_body, signed["signature"])
    evidence = {**observed["evidence"], "producer":award["producer"], "reviewer":award["reviewer"]}
    require(reviewer == award["verifierSha256"] and body["evidence"] == evidence
            and body["binding"] == award["binding"] and award["binding"]["artifact"] == sha(artifact)
            and award["binding"]["workOrderId"] == award["producer"]["workOrderId"]
            and award["binding"]["generation"] == award["producer"]["generation"]
            and award["artifactRef"]["digest"] == "sha256:" + sha(artifact)
            and award["criteriaRef"]["digest"] == "sha256:" + award["binding"]["criteria"]
            and award["evidenceRef"]["digest"] == "sha256:" + sha(verdict)
            and award["reviewed"]["evidenceRef"] == award["evidenceRef"]
            and award["reviewed"]["producerWorkOrderId"] == award["binding"]["workOrderId"]
            and award["reviewed"]["reviewWorkOrderId"] == award["reviewer"]["workOrderId"]
            and award["reviewed"]["artifactRef"] == award["artifactRef"] and award["reviewed"]["criteriaRef"] == award["criteriaRef"]
            and award["reviewed"]["decision"] == "accepted" and award["reviewed"]["validForReadPoint"] is True
            and award["reviewed"]["id"] == award["receipt"]["resultRef"]["id"] and award["receipt"]["status"] == "succeeded"
            and award["receipt"]["resultRef"]["commitSeq"] == award["receipt"]["commitSeq"]
            and award["receipt"]["resultRef"]["branchRevision"] == award["receipt"]["branchRevision"]
            and award["reviewed"]["mode"] == "independent" and award["reviewed"]["independence"] == "verified"
            and award["pngSha256"] == sha(png), "native decision, signed tuple or physical grade differs")


def observe(path, variant, steps, result, runtime, generation):
    def read(name):
        target = path.parent / name
        require(target.resolve().is_relative_to(path.parent.resolve()) and not target.is_symlink(),
                "unexpected original file location")
        raw = target.read_bytes()
        result["files"][name] = {"sha256":sha(raw), "bytes":len(raw)}
        return raw

    receipt = parse(read(path.name))
    key = "verified" if "verified" in receipt else "completed"
    rows = receipt[key]
    result["installed"] = {k:receipt[k] for k in ("schema","phase","file","line","errorType") if k in receipt}
    world = one([r for r in rows if r.get("scenarioId") == "E2E-02"], "schema", WORLD_SCHEMA)
    require(world["role"] == "experiment" and world["variant"] == variant and world["fixtureSha256"] == FIXTURE_SHA
            and world["runtimeSha256"] == receipt["runtimeSha256"] == runtime
            and world["generation"] == receipt["generation"] == generation, "unbound installed experiment")
    result["world"] = {"pointer":"/" + key + "/" + str(rows.index(world)), "sha256":digest(world),
                       "installationSha256":world["installationSha256"], "bootSha256":world["bootSha256"]}
    for index, row in enumerate(rows):
        if row.get("scenarioId") != "E2E-02" or "stepId" not in row:
            continue
        step = row["stepId"]
        require(step in steps and step != "S21", "unexpected producer step")
        result["steps"][step]["observations"].append({"pointer":f"/{key}/{index}", "sha256":digest(row),
            "phase":row["phase"], "surface":row["surface"], "coverage":row["coverage"]})
    fresh = parse(read("public/clean-install.json"))
    require(fresh["format"] == "sobol.h2.clean-install.v1" and fresh["databaseAbsentBeforeInstall"] is True
            and fresh["initialCounts"].keys() == COUNTS and all(type(n) is int and n == 0 for n in fresh["initialCounts"].values())
            and all(re.fullmatch(r"[0-9a-f]{64}", world[k]) and fresh[k] == world[k] for k in ("bootSha256","installationSha256"))
            and fresh["generationSha256"] == generation and fresh["runtimeSha256"] == runtime,
            "original clean installation differs from its world")
    def step_row(step, phase):
        return one([r for r in rows if r.get("stepId") == step and r.get("scenarioId") == "E2E-02"], "phase", phase)
    history = "public/historical-replay"
    replay_name = history + "/office-historical-replay.json"
    if result["steps"]["S04"]["observations"] or (path.parent/replay_name).exists():
        report = parse(read(replay_name))
        names = gallery(history, report, read)
        result["replay"] = {"completed":report.get("completed") is True, "activeCheck":report.get("activeCheck"),
                            "screenshots":len(names), "repetitions":len(report["repetitions"]),
                            "speeds":[s["speed"] for s in report["speeds"]]}
        if result["steps"]["S04"]["observations"]:
            selection = step_row("S04", "physical-fixed-research-selection")
            checkpoint = step_row("S02", "research-portable-checkpoint")
            owner = step_row("S02", "frozen-owner-surface")
            require(report["scope"] == owner["request"]["scope"] and report["at"] == checkpoint["readPoint"]["commitSeq"]
                    and selection["readPoint"] == checkpoint["readPoint"] and selection["level"] == report["spatial"][0]
                    and selection["screenshot"] == report["spatial"][0]["shot"] and selection["screenshot"] in report["shots"]
                    and selection["screenshot"]["file"] == "replay-L1-3d.png", "S04 references a different displayed cut")
        if result["steps"]["S05"]["observations"]:
            replay = step_row("S05", "physical-fixed-research-replay")
            required = {"replay-" + repeat + level + "-" + view + ".png" for repeat in ("","r2-")
                        for level in ("L1","L2","L3") for view in ("3d","graph","table")}
            require(report == replay["report"] and result["replay"]["completed"] and result["replay"]["speeds"] == [1,4,10]
                    and names == required | {"replay-speed-" + str(s) + ".png" for s in (1,4,10)},
                    "S05 completed replay differs from its original browser report or required screenshots")
    if result["steps"]["S18"]["observations"]:
        awards = step_row("S18", "both-independent-branch-decisions")
        clean = (HERE.parents[2] / "worker/fixtures/shared-canvas.mjs").read_bytes()
        for side, slot in (("left","a"),("right","b")):
            branch_grade(slot, awards[side], read, clean)
        require(awards["left"]["verifierSha256"] != awards["right"]["verifierSha256"]
                and all(awards["left"][role]["nativeSessionId"] != awards["right"][role]["nativeSessionId"]
                        for role in ("producer","reviewer")), "branch result reused a signer or native session")
    if key == "verified":
        final = one(rows, "phase", "physical-scoped-advisor-experiment")
        accepted = final["acceptedBranchResults"]
        fault = final["forkResponseFault"]
        require(fault.get("transportResponseLost") is True and fault.get("fault") == "F-07"
                and fault in [r for r in rows if r.get("scenarioId") == "E2E-02" and r.get("stepId") == "S07"],
                "successful installed experiment lacks the original transparent fork response loss")
        awards = step_row("S18", "both-independent-branch-decisions")
        require(all(accepted[k] == awards[k] for k in ("left","right")), "terminal contains different branch decisions")
        visual = "public/signed-transfer-views"
        report = parse(read(visual + "/office-visual-decision.json"))
        require(report == accepted["ownerView"] and gallery(visual, report, read) ==
                {n + ".png" for n in ("compare-provenance","compare-cost-split","independent-review","staged-transfer")},
                "terminal owner decision differs from its physical original")
        require(all(result["steps"][s]["observations"] for s in steps if s != "S21"), "terminal omits a fixture operation")
    result["originalsChecked"] = True


def review(paths, fixture, runtime, generation):
    require(sha(fixture.read_bytes()) == FIXTURE_SHA, "different frozen E2E-02 fixture")
    steps = {s["id"]:s for s in parse(fixture.read_bytes())["steps"]}
    try:
        parity = compare(paths, fixture, runtime_sha256=runtime, generation=generation)
    except ERRORS as error:
        parity = {"schema":"sobol.h2.e2e02.surface-parity.v1", "scenarioId":"E2E-02",
                  "stepId":"S21", "disposition":"hold", "reason":str(error)}
    worlds = {}
    for variant, path in paths.items():
        result = worlds[variant] = {"files":{}, "steps":{}, "originalsChecked":False}
        for key, step in steps.items():
            result["steps"][key] = {"operation":step["operation"], "surface":variant if step["surface"] == "variant" else step["surface"],
                "requiredAssertions":[digest(a) for a in step["assertions"]], "observations":[]}
        try:
            observe(path, variant, steps, result, runtime, generation)
        except ERRORS as error:
            result["error"] = str(error)
        if os.getenv("GITHUB_RUN_ATTEMPT"):
            suffix = "" if variant == "api" else "-" + variant
            result["artifact"] = "h2-installed-experiment" + suffix + "-" + os.environ["GITHUB_RUN_ATTEMPT"]
    parity["fixtureSha256"] = FIXTURE_SHA
    parity["stepInventory"] = {"worlds":worlds, "sourceRun":os.getenv("GITHUB_RUN_ID"),
                               "scope":"original observations; release verdict requires independent signed fixture assertions"}
    if not all(w["originalsChecked"] for w in worlds.values()):
        if parity["disposition"] != "hold" or not parity.get("reason"):
            parity.update(disposition="hold", reason="one or more original installed or physical records failed validation")
    if parity["disposition"] == "pass":
        for world in worlds.values():
            world["steps"]["S21"]["observations"].append({"pointer":"/normalized", "sha256":parity["normalizedSha256"],
                                                          "phase":"independent-surface-parity", "surface":"harness",
                                                          "coverage":"S21 only"})
    return parity


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for variant in VARIANTS:
        parser.add_argument("--" + variant, type=Path, required=True)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--runtime-sha256", required=True)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = review({v:getattr(args,v) for v in VARIANTS}, args.fixture, args.runtime_sha256, args.generation)
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2, sort_keys=True)
        stream.write("\n")
    raise SystemExit(0 if result["disposition"] == "pass" else 1)
