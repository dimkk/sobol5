"""Compare full independent installed repair worlds and cache verbatim public evidence, including on HOLD."""
import argparse
import ast
from contextlib import contextmanager, nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile

from repair_correspondence import semantic
from repair_seed import delegation, topology
from repair_worker_preview import normalize as normalize_worker
from repair_parity_bytes import HEX, Originals, canonical, grade, imported_advisor, parse, require, sha
from repair_parity_world import first_plan, identity, repair_allowance, review_commands, owner_operations, routes, single, terminal_view, worker_capture

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
VARIANTS = ("api", "mcp", "office")
GRADER_FILES = ("artifact.mjs", "input.json", "observed.json", "signed-body.json", "verdict.json", "tally.png", "tally-normalized.png")


def collect_public(store, available=None):
    root = store.root if available is None else available
    sources = ["receipt.json", "public/oci-image.json", "public/oci.json", "public/browser.txt",
               "public/installed-worker-store.json", "public/clean-install.json"]
    for slot in ("a", "b"):
        sources.extend("public/grading-" + slot + "/" + name for name in GRADER_FILES)
        sources.extend(["public/reviewer-" + slot + ".pub", "public/reviewer-" + slot + "-verdict.json"])
    for name in sources:
        if (root/name).is_file():
            store.read(name)
    # Only public product objects named in the original receipt can enter the cache.
    if (root/"receipt.json").is_file():
        raw = store.read("receipt.json")
        allowed = set(re.findall(rb'"(repair-artifacts/[0-9a-f]{64}\.(?:mjs|py|png|json))"', raw))
        for name in sorted(allowed):
            relative = "public/" + name.decode()
            if (root/relative).is_file():
                body = store.read(relative)
                require(sha(body) == Path(relative).stem, "named retained product object differs from bytes")


def git(*args):
    return subprocess.check_output(["git", "-C", REPO, *args])


def committed(revision, path):
    return git("show", revision + ":" + path.relative_to(REPO).as_posix())


def pinned(revision, path):
    raw = committed(revision, path)
    require(path.read_bytes() == raw, "untracked or stale " + path.name)
    return raw


def compiler(source, detached):
    verifier = git("rev-parse", "HEAD").decode().strip()
    require(re.fullmatch(r"[a-f0-9]{40}", source), "invalid source SHA")
    if detached:
        require(verifier == os.environ.get("GITHUB_SHA"), "verifier differs from dispatch")
        subprocess.run(["git", "-C", REPO, "merge-base", "--is-ancestor", source, verifier], check=True)
        require(git("rev-parse", source + ":product") == git("rev-parse", verifier + ":product"),
                "verifier and installed source have different product trees")
    else:
        require(source == verifier, "exact checkout and source differ")
    return verifier


def guarded_call(tree, operation):
    methods = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        method = call.func
        if (isinstance(method, ast.Attribute) and isinstance(method.value, ast.Name) and method.value.id == "actor"
                and call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == operation):
            if method.attr == "call_fresh":
                argument = "command" if operation == "workOrder.delegate" else "payload"
                require(len(call.args) == 2 and isinstance(call.args[1], ast.Name) and call.args[1].id == argument,
                        "unrecognized guarded command for " + operation)
                if operation == "scope.resume":
                    require(len(call.keywords) == 1 and call.keywords[0].arg == "guard_scope"
                            and isinstance(call.keywords[0].value, ast.Name) and call.keywords[0].value.id == "local",
                            "unrecognized returned-work guard scope")
                else:
                    require(not call.keywords, "unexpected guarded command options")
            methods.append(method.attr)
    require(len(methods) == 1 and methods[0] in ("call", "call_fresh"), "ambiguous source guard for " + operation)
    return methods[0] == "call_fresh"


def source_files(source, detached=False):
    verifier = compiler(source, detached)
    for name in ("compare_repair_worlds.py", "repair_correspondence.py", "repair_seed.py", "repair_parity_bytes.py",
                 "repair_parity_world.py", "repair_worker_preview.py", "replay_worker_preview.mjs"):
        pinned(verifier, HERE / name)
    if detached:
        ui = HERE.parents[1] / "owner-ui"
        effective_ui = Path(os.environ.get("SOBOL_PREVIEW_OWNER_UI", ui)).resolve()
        for name in ("package.json", "package-lock.json"):
            require((effective_ui / name).read_bytes() == committed(verifier, ui / name), "different replay browser dependency manifest")
    original = committed if detached else pinned
    for name in ("tally_grader.mjs", "tally_grading.py"):
        original(source, HERE.parent / name)
    fixture = original(source, HERE.parent / "fixtures/organization.fixture.v1.json")
    scenario = original(source, HERE.parent / "fixtures/scenarios/E2E-01-clean-install-repair.json")
    clean = original(source, REPO / "platform/greenfield/worker/fixtures/shared-canvas.mjs")
    signed = ast.parse(original(source, HERE.parent / "signed_scenario.py"))
    execution = ast.parse(original(source, HERE.parent / "execution_scenario.py"))
    guarded = {op: guarded_call(tree, op) for op, tree in (
        ("workOrder.delegate", execution), ("acceptance.request", signed), ("scope.resume", signed))}
    calls = [node.func for node in ast.walk(signed) if isinstance(node, ast.Call)]
    sealed = any(isinstance(f, ast.Attribute) and f.attr == "call_sealed_review"
                 and isinstance(f.value, ast.Name) and f.value.id == "actor" for f in calls)
    admission = any(isinstance(f, ast.Name) and f.id == "await_repair_admission" for f in calls)
    if sealed:
        original(source, HERE.parent / "sealed_review_call.py")
    if any(guarded.values()):
        original(source, HERE.parent / "scoped_office_call.py")
    if admission:
        original(source, HERE.parent / "repair_resume_witness.py")
    return parse(fixture), scenario, clean, sealed, guarded, admission


def upstream_binding(path, source):
    data = path.read_bytes()
    binding = parse(data)
    require(binding["format"] == "sobol.h2.repair-regrade-input.v1" and set(binding["worlds"]) == set(VARIANTS),
            "different upstream repair binding")
    origin = binding["upstream"]
    require(origin["format"] == "sobol.h2.lifecycle-origin.v1" and origin["source"] == source
            and origin["repository"] == os.environ["GITHUB_REPOSITORY"] and origin["workflow"] == ".github/workflows/candidate.yml"
            and origin["productTree"] == git("rev-parse", source + ":product").decode().strip(), "different original workflow or product")
    run, attempt = origin["originRun"], origin["originAttempt"]
    require(all(type(i) is int and i > 0 for i in (run, attempt)), "invalid original run or attempt")
    current = (os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"])
    require(all(re.fullmatch(r"[1-9][0-9]*", i) for i in current) and current[0] != str(run), "invalid detached verifier run")
    records = {**binding["worlds"], "parity": binding["previousParity"]}
    for variant, artifact in records.items():
        job = "installed-repair-parity / parity" if variant == "parity" else f"installed-repair-variants / repair ({variant})"
        require(artifact["jobName"] == job and artifact["name"] == f"h2-installed-repair-{variant}-{attempt}" and type(artifact["id"]) is int
                and artifact["id"] > 0 and type(artifact["jobId"]) is int and artifact["jobId"] > 0
                and type(artifact["zipBytes"]) is int and artifact["zipBytes"] > 0 and HEX.fullmatch(artifact["zipSha256"]),
                "invalid original artifact identity")
    require(all(len({r[k] for r in records.values()}) == len(records) for k in ("id", "jobId", "zipSha256")),
            "reused original artifact or job")
    return binding, {"upstreamBindingSha256": sha(data), "verifierSource": compiler(source, True),
                     "sourceRun": run, "sourceAttempt": attempt}


class ArchivedOriginals(Originals):
    def __init__(self, variant, root, cache, archive):
        super().__init__(variant, root, cache)
        self.archive = archive

    def read(self, name):
        member = self.archive.getinfo(name)
        if member.file_size > 32 << 20 or member.is_dir():
            raise ValueError("invalid original member " + name)
        path = self.root / name
        if (not path.resolve().is_relative_to(self.root.resolve()) or path.is_symlink() or not path.is_file()
                or path.stat().st_size != member.file_size):
            raise RuntimeError("missing or reassigned extracted member: " + name)
        body = self.archive.read(member)
        if path.read_bytes() != body:
            raise RuntimeError("extracted upstream member differs from original ZIP: " + name)
        self.entries[name] = {"sha256": self.cache(body), "bytes": len(body)}
        return body


@contextmanager
def original_zip(path, record):
    require(path.is_file() and not path.is_symlink(), "missing original ZIP")
    with path.open("rb") as stream:
        require(os.fstat(stream.fileno()).st_size == record["zipBytes"]
                and hashlib.file_digest(stream, "sha256").hexdigest() == record["zipSha256"], "different original ZIP bytes")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            names = archive.namelist()
            require(len(names) == len(set(names)), "ambiguous original ZIP members")
            yield archive


def per_world(store, runtime, generation, worker, fixture, scenario, clean, requires_sealed, guarded, admission):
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
    delegation(phases["S08"], seeded["scope"], o["aliases"], phases["S07"]["criteriaRef"], o["physicalRoutes"],
               guarded=guarded["workOrder.delegate"])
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
    review_commands(o, phases, requires_sealed, guarded=guarded["acceptance.request"])
    first_plan(o, phases["S11"], before["producer"])
    repair_allowance(o, phases["S15"], phases["S16"], before, after, guarded=guarded["scope.resume"],
                     progress=single(rows, "phase", "installed-signed-repair-resume") if admission else None)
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
    p.add_argument("--upstream-binding", type=Path)
    p.add_argument("--original-zips", type=Path)
    args = p.parse_args()
    require(bool(args.upstream_binding) == bool(args.original_zips), "detached comparison requires binding and upstream ZIPs")
    require(all(HEX.fullmatch(x) for x in (args.generation,args.runtime,args.worker)), "invalid subject digests")
    detached = args.upstream_binding is not None
    fixture, scenario, clean, requires_sealed, guarded, admission = source_files(args.source, detached)
    binding, provenance = upstream_binding(args.upstream_binding, args.source) if detached else (None, {})
    args.output.mkdir(parents=True, exist_ok=True)
    worlds, originals, reasons = {}, {}, {}
    for variant in VARIANTS:
        source_zip = original_zip(args.original_zips / (variant + ".zip"), binding["worlds"][variant]) if detached else nullcontext()
        with source_zip as archive:
            store = (ArchivedOriginals(variant, args.input / variant, args.output, archive) if detached
                     else Originals(variant, args.input / variant, args.output))
            try:
                collect_public(store, zipfile.Path(archive) if detached else None)
                worlds[variant] = per_world(store,args.runtime,args.generation,args.worker,fixture,scenario,clean,requires_sealed,
                                            guarded,admission)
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
    report.update(provenance)
    save(args.output/"parity.json", report)
    print(json.dumps({"disposition":report["disposition"],"reasons":reasons},ensure_ascii=False))


if __name__ == "__main__":
    main()
