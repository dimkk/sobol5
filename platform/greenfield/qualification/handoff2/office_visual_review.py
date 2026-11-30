"""Build an inspectable Office visual dossier and grade independently observed usability tasks."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import statistics
import sys

VISUALS = {
    "VIS-01": ("L1-desktop", "L2-module", "L3-desktop"),
    "VIS-02": ("mobile-reduced-2D", "L1-table"),
    "VIS-03": ("historical-time", "historical-checkpoint", "staged-transfer"),
    "VIS-04": ("compare-provenance", "compare-cost-split", "independent-review"),
}
TASKS = {
    "blocker-owner": "Найдите блокирующее условие и кто отвечает за его устранение.",
    "active-worker": "Найдите активного исполнителя в указанном модуле.",
    "active-task": "Какое поручение выполняет этот исполнитель?",
    "waiting-decision": "Какое решение ожидает действия владельца?",
    "accepted-evidence": "Найдите свидетельство независимой приёмки указанного результата.",
    "unknown-cost": "У какого сравниваемого результата стоимость неизвестна?",
    "historical-reorg": "Что изменилось в составе модуля на указанном историческом срезе?",
    "fork-source": "Определите исходную ветвь и срез указанной копии.",
    "paused-experiment": "Найдите приостановленную экспериментальную ветвь.",
    "transfer-result": "Покажите опубликованный результат и ветвь его происхождения.",
}


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_file(directory, name):
    source = directory.resolve()
    path = (source / name).resolve(strict=True)
    if not path.is_relative_to(source) or not path.is_file():
        raise ValueError("Unexpected evidence file")
    return path


def build(directories):
    directories = [directory.resolve(strict=True) for directory in directories]
    files, identities, profiles, decisions = {}, [], {}, []
    for directory in directories:
        for filename in ("office-installed-receipt.json", "receipt.json"):
            if not (directory / filename).is_file():
                continue
            path = resolve_file(directory, filename)
            receipt = read(path)
            profile = receipt.get("schemaVersion") == "sobol.office-browser-installed.v1"
            if not profile and receipt.get("schema") != "sobol.h2.installed-probe.v1":
                continue
            runtime, generation = receipt.get("runtimeSha256"), receipt.get("generation")
            if not all(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
                       for value in (runtime, generation)):
                raise ValueError("Invalid installed generation identity")
            if identities and (runtime, generation) != (identities[0]["runtimeSha256"], identities[0]["generation"]):
                raise ValueError("Office evidence comes from different installed generations")
            receipt_sha = sha(path)
            identities.append({"runtimeSha256": runtime, "generation": generation, "evidenceSha256": receipt_sha})
            if profile:
                if receipt.get("qualified") is True and receipt.get("mode") == "visual":
                    profiles[receipt.get("reportSha256")] = receipt_sha
            else:
                signed = receipt.get("fundedNativeWorkOrder", {}).get("signedRepair") or {}
                view = signed.get("crossBranchTransfer", {}).get("independentViews")
                if view is not None:
                    decisions.append((view, receipt_sha))
    for directory in directories:
        for name in ("office-profile.json", "office-visual-decision.json",
                     "public/signed-transfer-views/office-visual-decision.json"):
            file = directory / name
            if not file.exists():
                continue
            file = resolve_file(directory, name)
            report = read(file)
            report_sha = sha(file)
            if name == "office-profile.json":
                evidence_sha = profiles.get(report_sha)
            else:
                evidence_sha = next((digest for view, digest in decisions if view == report), None)
            for shot in report["shots"]:
                png = resolve_file(file.parent, shot["file"])
                if png.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n" or sha(png) != shot["sha256"]:
                    raise ValueError("Wrong screenshot bytes: " + shot["name"])
                item = {"file": png.name, "sha256": sha(png), "sourceReportSha256": report_sha,
                        "installedReceiptSha256": evidence_sha}
                if shot["name"] in files and files[shot["name"]] != item:
                    raise ValueError("Conflicting screenshot identities")
                files[shot["name"]] = item
    descriptor = {
        "schema": "sobol.office-visual-dossier.v1", "visuals": {}, "screenshots": files,
        "installedGenerations": identities, "tasks": TASKS,
        "visualStatus": "awaiting-independent-visual-review", "usabilityStatus": "awaiting-independent-operators",
    }
    for code, shots in VISUALS.items():
        descriptor["visuals"][code] = {"screenshots": list(shots), "missing": [s for s in shots if s not in files]}
    return descriptor


def pointer(value, selector):
    if not isinstance(selector, str) or not selector.startswith("/"):
        raise ValueError("An answer must select a canonical response field")
    for key in selector[1:].split("/"):
        key = key.replace("~1", "/").replace("~0", "~")
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def grade(dossier, judgments, fixture, observations):
    def check(condition, reason):
        if not condition:
            raise ValueError(reason)
    human = read(judgments)
    check(human["dossierSha256"] == sha(dossier), "Visual decision is for another dossier")
    check(bool(human.get("reviewer")) and human.get("independent") is True, "Missing independent visual reviewer")
    bundle = read(dossier)
    check(bool(bundle["installedGenerations"]), "Missing installed generation identity")
    identities = {(entry["runtimeSha256"], entry["generation"]) for entry in bundle["installedGenerations"]}
    check(len(identities) == 1, "Visual judgment requires exactly one runtime and generation")
    receipts = {entry["evidenceSha256"] for entry in bundle["installedGenerations"]}
    decisions = {}
    for code, names in VISUALS.items():
        report = human["visuals"][code]
        check(report.get("outcome") in ("accepted", "rejected") and bool(report.get("observations")), "Missing actual visual judgment")
        check(set(report["examined"]) == set(names), "Missing visual evidence")
        for name in names:
            shot = bundle["screenshots"][name]
            check(shot.get("installedReceiptSha256") in receipts, "Screenshot lacks its successful installed receipt: " + name)
            check(report["examined"][name] == shot["sha256"], "Wrong reviewed PNG")
        if code == "VIS-01":
            check(len(report.get("baselineSha256", "")) == 64, "Missing reviewed reference layout")
        decisions[code] = report["outcome"]
    oracle = read(fixture)
    check(oracle["dossierSha256"] == sha(dossier), "Canonical answer set belongs to another candidate")
    expected = {}
    for key in TASKS:
        ref = oracle["tasks"][key]
        source = resolve_file(fixture.parent, ref["file"])
        check(sha(source) == ref["sha256"], "Canonical source digest changed")
        value = read(source)
        selections = ref["pointers"]
        check(isinstance(selections, list) and bool(selections), "Missing immutable answer reference")
        expected[key] = [pointer(value, s) for s in selections]
    entries = read(observations)
    check(entries["fixtureSha256"] == sha(fixture), "Responses used a different oracle")
    participants = set()
    correct, total, overview_ms = 0, 0, []
    for session in entries["sessions"]:
        person = session["participant"]
        check(bool(person) and person not in participants and session["independent"] is True,
              "Expected independent, uniquely identified sessions")
        participants.add(person)
        answers = session["tasks"]
        check(set(answers) == set(TASKS), "Each independent participant performs all ten tasks")
        for key in TASKS:
            item = answers[key]
            check(type(item["elapsedMs"]) in (int, float) and item["elapsedMs"] > 0, "Invalid real elapsed time")
            total += 1
            correct += item["answer"] == expected[key]
            if oracle["tasks"][key]["overview"]:
                overview_ms.append(item["elapsedMs"])
    check(len(participants) >= 2 and overview_ms, "Independent participants and overview observations are required")
    median = statistics.median(overview_ms)
    return {"schema": "sobol.office-independent-judgment.v1", "dossierSha256": sha(dossier), "observer": human["reviewer"],
            "visual": decisions, "participants": len(participants), "tasksObserved": total, "correct": correct,
            "fractionCorrect": correct / total, "medianOverviewMs": median,
            "metMeasuredThresholds": all(v == "accepted" for v in decisions.values()) and correct / total >= .90 and median <= 10000}


def main():
    argv = argparse.ArgumentParser()
    modes = argv.add_subparsers(dest="mode", required=True)
    prepare = modes.add_parser("prepare")
    prepare.add_argument("directories", nargs="+", type=Path,
                         help="Unpacked installed-office-browser-visual and h2-installed cutover artifact roots")
    decision = modes.add_parser("grade")
    for name in ("dossier", "judgments", "fixture", "observations"):
        decision.add_argument(name, type=Path)
    args = argv.parse_args()
    report = build(args.directories) if args.mode == "prepare" else grade(args.dossier, args.judgments, args.fixture, args.observations)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.mode == "grade" and not report["metMeasuredThresholds"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
