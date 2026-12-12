"""Compare full independent installed repair worlds and cache verbatim public evidence, including on HOLD."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from repair_correspondence import semantic
from repair_seed import delegation, topology
from repair_worker_preview import normalize as normalize_worker
from repair_parity_bytes import HEX, Originals, canonical, grade, imported_advisor, parse, require, sha
from repair_parity_world import first_plan, identity, repair_allowance, review_commands, owner_operations, routes, single, terminal_view, worker_capture

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
VARIANTS = ("api", "mcp", "office")
GRADER_FILES = ("artifact.mjs", "input.json", "observed.json", "signed-body.json", "verdict.json", "tally.png", "tally-normalized.png")


def collect_public(store):
    sources = ["receipt.json", "public/oci-image.json", "public/oci.json", "public/browser.txt",
               "public/installed-worker-store.json", "public/clean-install.json"]
    for slot in ("a", "b"):
        sources.extend("public/grading-" + slot + "/" + name for name in GRADER_FILES)
        sources.extend(["public/reviewer-" + slot + ".pub", "public/reviewer-" + slot + "-verdict.json"])
    for name in sources:
        if (store.root/name).is_file():
            store.read(name)
    # Only public product objects named in the original receipt can enter the cache.
    if (store.root/"receipt.json").is_file():
        raw = store.read("receipt.json")
        allowed = set(re.findall(rb'"(repair-artifacts/[0-9a-f]{64}\.(?:mjs|py|png|json))"', raw))
        for name in sorted(allowed):
            relative = "public/" + name.decode()
            if (store.root/relative).is_file():
                body = store.read(relative)
                require(sha(body) == Path(relative).stem, "named retained product object differs from bytes")


def source_files(source):
    require(re.fullmatch(r"[a-f0-9]{40}", source), "invalid source SHA")
    actual = subprocess.check_output(["git","-C",REPO,"rev-parse","HEAD"], text=True).strip()
    require(actual == source, "exact checkout and source differ")
    def pinned(path):
        rel = path.relative_to(REPO)
        raw = path.read_bytes()
        require(raw == subprocess.check_output(["git","-C",REPO,"show",source+":"+str(rel)]), "untracked or stale " + rel.name)
        return raw
    for path in [Path(__file__), HERE/"repair_correspondence.py", HERE/"repair_seed.py", HERE/"repair_parity_bytes.py",
                 HERE/"repair_parity_world.py", HERE/"repair_worker_preview.py", HERE/"replay_worker_preview.mjs",
                 HERE.parent/"tally_grader.mjs", HERE.parent/"tally_grading.py"]:
        pinned(path)
    fixture = pinned(HERE.parent/"fixtures/organization.fixture.v1.json")
    scenario = pinned(HERE.parent/"fixtures/scenarios/E2E-01-clean-install-repair.json")
    clean = pinned(REPO/"platform/greenfield/worker/fixtures/shared-canvas.mjs")
    for name in ("execution_scenario.py", "advisor_scenario.py", "scoped_office_call.py", "repair_resume_witness.py"):
        pinned(HERE.parent/name)
    signed_scenario = pinned(HERE.parent/"signed_scenario.py")
    requires_sealed = b"actor.call_sealed_review(" in signed_scenario
    if requires_sealed:
        pinned(HERE.parent/"sealed_review_call.py")
    return parse(fixture), scenario, clean, requires_sealed


def per_world(store, runtime, generation, worker, fixture, scenario, clean, requires_sealed):
    receipt = store.json("receipt.json")
    require(receipt.get("schema") == "sobol.h2.installed-repair.v1", "terminal installed repair is absent: " +
            str(receipt.get("phase") or receipt.get("check") or receipt.get("schema") or "partial")[:140])
    require(receipt["variant"] == store.variant and receipt["generation"] == generation and receipt["runtimeSha256"] == runtime,
            "different receiving subject")
    rows = receipt["verified"]
    world = identity(store, rows, runtime, generation, worker, sha(scenario))
    report = receipt["terminal"]
    require(report["schema"] == "sobol.h2.repair-world.v1" and report["scenarioId"] == "E2E-01" and
            report["variant"] == store.variant and report["worldSha256"] == sha(canonical(world)), "reassigned terminal world")
    terminal, comparison = report["terminal"], report["comparison"]
    point, o = terminal["data"], comparison["observation"]
    require(terminal["step"] == "S20" and terminal["sha256"] == sha(canonical(point)) and comparison["step"] == "S21"
            and comparison["sha256"] == sha(canonical(o)) and o["organization"] == point and
            single(rows, "phase", "repair-world-comparison-input") == {"phase":"repair-world-comparison-input",
            "sha256":comparison["sha256"], "observation":o}, "terminal comparison bytes differ from primary rows")
    phases = {s:single(rows, "phase", "E2E-01." + s) for s in ("S01","S02","S03","S04","S05","S06","S07","S08",
              "S09","S11","S12","S13","S14","S15","S16","S17","S18","S19","S20")}
    require(phases["S20"] == point and phases["S03"]["profiles"] == o["providers"] and
            phases["S04"]["assets"] == o["assets"] and phases["S04"]["graphBefore"] == phases["S04"]["graphAfter"]
            and all(type(n) is int and n == 0 for n in phases["S04"]["graphBefore"].values()),
            "fresh launch, registered providers or native import changed")
    require(set(o["assets"]["retained"]) == {x["path"] for x in o["assets"]["inputs"]} and "app.mjs" in o["assets"]["retained"],
            "incomplete pre-organization asset tree")
    for entry in o["assets"]["inputs"]:
        saved = o["assets"]["retained"][entry["path"]]
        body = store.retained(saved)
        require(entry["oid"] == saved["gitOid"] and entry["size"] == len(body) and entry["digest"] == "sha256:"+sha(body),
                "published asset differs from native input")
    ops = owner_operations(rows, o, world, parse(scenario)["steps"])
    require(single(ops,"stepId","S05")["response"] == phases["S05"]["receipt"] and
            single(ops,"stepId","S07")["response"] == phases["S07"]["ownerReceipt"], "detached owner operation reassigned")
    advisor = imported_advisor(store, o["assets"], phases["S05"], single(ops, "stepId", "S05"), point, fixture)
    seeded = phases["S06"]
    topology(fixture, seeded["scope"], seeded["aliases"], seeded["fixture"])
    require(seeded["scope"] == phases["S05"]["receipt"]["resultRef"]["scope"]
            and all(o["aliases"].get(k) == v for k,v in seeded["aliases"].items())
            and seeded["fixture"]["commitSeq"] == max(r["commitSeq"] for r in ops if r["stepId"] == "S06")
            and seeded["fixture"]["nativeMutations"] == sum(r["stepId"] == "S06" for r in ops),
            "fixed seed topology differs from its selected-surface publications")
    delegation(phases["S08"], seeded["scope"], o["aliases"], phases["S07"]["criteriaRef"], o["physicalRoutes"])
    grades = {}
    for slot, name, step in (("a","rejection","S13"), ("b","acceptance","S18")):
        grades[name] = grade(store, slot, o["awards"][name], phases[step], clean)
    before, after = grades["rejection"], grades["acceptance"]
    require(before["key"] != after["key"] and before["commit"] < after["commit"] and
            before["producer"]["workOrderId"] == after["producer"]["workOrderId"] and
            before["producer"]["attemptId"] != after["producer"]["attemptId"] and
            all(before["reviewer"][k] != after["reviewer"][k] for k in ("workOrderId","runId","attemptId","threadId","nativeSessionId")),
            "signed repair did not get a fresh producer attempt and independent reviewer")
    graph = terminal_view(point, single(ops,"stepId","S20"), after)
    native = routes(o, o["providers"], fixture)
    review_commands(o, phases, requires_sealed)
    first_plan(o, phases["S11"], before["producer"])
    repair_allowance(o, phases["S15"], phases["S16"], before, after,
                     single(rows, "phase", "installed-signed-repair-resume"))
    effect = worker_capture(store, rows, o, before, after)
    normalized, bijection = semantic(o, point, phases, ops, graph, grades, native)
    normalized["advisorDefinition"] = advisor
    screenshot = store.retained(o["worker"]["capture"]["retainedPng"])
    portable, effect["previewReplay"] = normalize_worker(store, screenshot, clean, store.read("public/grading-a/artifact.mjs"))
    normalized["worker"] = {"denied":effect["denied"],"markerPresent":effect["markerPresent"],
                            "externalDeliveries":effect["externalDeliveries"],"preview":portable}
    return {"world":world,"receiptSha256":store.entries["receipt.json"]["sha256"], "normalized":normalized,
            "bijection":bijection, "graders":grades, "worker":effect,
            "surfaceAudit":[{"step":r["stepId"],"operation":r["operation"],"actor":r.get("actorRef"),
                             "channel":r.get("auditChannel"),"responseSha256":r["responseSha256"]} for r in ops]}


def first_difference(a, b, path=""):
    if type(a) != type(b):
        return path or "/"
    if isinstance(a, dict):
        for k in sorted(a.keys() | b.keys()):
            child = path + "/" + k.replace("~","~0").replace("/","~1")
            if k not in a or k not in b:
                return child
            found = first_difference(a[k], b[k], child)
            if found is not None:
                return found
    elif isinstance(a, list):
        if len(a) != len(b):
            return path
        for i, (x,y) in enumerate(zip(a,b)):
            found = first_difference(x,y,path+"/"+str(i))
            if found is not None:
                return found
    elif a != b:
        return path or "/"
    return None


def compare(worlds):
    require(set(worlds) == set(VARIANTS), "all three independently completed installations are required")
    require(len({v["world"]["installationSha256"] for v in worlds.values()}) == 3,
            "the same installation was reused for independent owner surfaces")
    require(len({v["receiptSha256"] for v in worlds.values()}) == 3, "the same original receiving bytes were reused")
    require(len({g["key"] for w in worlds.values() for g in w["graders"].values()}) == 6,
            "separate receiving installations reused external grader identities")
    for variant in VARIANTS[1:]:
        mismatch = first_difference(worlds["api"]["normalized"], worlds[variant]["normalized"])
        require(mismatch is None, variant + " differs from api at " + str(mismatch))


def save(path, value):
    raw = canonical(value) + b"\n"
    path.write_bytes(raw)
    return sha(raw)


def main():
    p = argparse.ArgumentParser()
    for arg in ("source","generation","runtime","worker"):
        p.add_argument("--"+arg, required=True)
    for arg in ("input","output"):
        p.add_argument("--"+arg, required=True,type=Path)
    args = p.parse_args()
    require(all(HEX.fullmatch(x) for x in (args.generation,args.runtime,args.worker)), "invalid subject digests")
    fixture, scenario, clean, requires_sealed = source_files(args.source)
    args.output.mkdir(parents=True, exist_ok=True)
    worlds, originals, reasons = {}, {}, {}
    for variant in VARIANTS:
        store = Originals(variant,args.input/variant,args.output)
        try:
            collect_public(store)
            worlds[variant] = per_world(store,args.runtime,args.generation,args.worker,fixture,scenario,clean,requires_sealed)
        except (ValueError,KeyError,TypeError,OSError,IndexError,ImportError,subprocess.SubprocessError) as exc:
            reasons[variant] = type(exc).__name__ + ": " + str(exc)[:280]
        originals[variant] = store.entries
    if not reasons:
        try:
            compare(worlds)
        except (ValueError,KeyError) as exc:
            reasons["parity"] = str(exc)
    origins = {"format":"sobol.h2.repair-originals.v1","variants":originals}
    origins_hash = save(args.output/"origins.json",origins)
    details = {k:save(args.output/(k+".json"),v) for k,v in worlds.items()}
    report = {"format":"sobol.h2.installed-repair-parity.v1","scenarioId":"E2E-01","step":"S21",
              "disposition":"hold" if reasons else "pass","reasons":reasons,"source":args.source,
              "runtimeSha256":args.runtime,"generation":args.generation,"workerSha256":args.worker,
              "fixtureSha256":sha(scenario),"originsSha256":origins_hash,"worldAudits":details,
              "originalReceiptSha256":{k:v["receipt.json"]["sha256"] for k,v in originals.items() if "receipt.json" in v},
              "observedBoots":{k:v["world"]["bootSha256"] for k,v in worlds.items()},
              "run":os.environ.get("GITHUB_RUN_ID"),"attempt":os.environ.get("GITHUB_RUN_ATTEMPT")}
    save(args.output/"parity.json", report)
    print(json.dumps({"disposition":report["disposition"],"reasons":reasons},ensure_ascii=False))


if __name__ == "__main__":
    main()
