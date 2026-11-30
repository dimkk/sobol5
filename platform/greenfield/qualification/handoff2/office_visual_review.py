"""Build an inspectable Office visual dossier and grade independently observed usability tasks."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys

VISUALS = {
    "VIS-01": ("L1-desktop", "L2-module", "L3-desktop"),
    "VIS-02": ("mobile-reduced-2D", "L1-table"),
    "VIS-03": ("historical-time", "historical-replay", "historical-checkpoint", "staged-fork", "refused-fork", "staged-transfer"),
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
    files, identities = {}, []
    for directory in directories:
        directory = directory.resolve(strict=True)
        for name in ("office-profile.json", "office-visual-decision.json"):
            file = directory / name
            if not file.exists():
                continue
            report = read(file)
            for shot in report["shots"]:
                png = resolve_file(directory, shot["file"])
                if png.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n" or sha(png) != shot["sha256"]:
                    raise ValueError("Wrong screenshot bytes: " + shot["name"])
                item = {"file": png.name, "sha256": sha(png), "sourceReportSha256": sha(file)}
                if shot["name"] in files and files[shot["name"]] != item:
                    raise ValueError("Conflicting screenshot identities")
                files[shot["name"]] = item
        runtime = directory / "office-installed-receipt.json"
        if runtime.exists():
            bound = read(runtime)
            identities.append({"runtimeSha256": bound["runtimeSha256"], "generation": bound["generation"],
                               "evidenceSha256": sha(runtime)})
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
    decisions = {}
    for code, names in VISUALS.items():
        report = human["visuals"][code]
        check(report.get("outcome") in ("accepted", "rejected") and bool(report.get("observations")), "Missing actual visual judgment")
        check(set(report["examined"]) == set(names), "Missing visual evidence")
        for name in names:
            check(report["examined"][name] == bundle["screenshots"][name]["sha256"], "Wrong reviewed PNG")
        if code == "VIS-01":
            baseline = resolve_file(judgments.parent, report["baselineFile"])
            check(sha(baseline) == report["baselineSha256"], "Reviewed reference layout bytes differ")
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
    participants, covered = set(), set()
    correct, total, overview_ms = 0, 0, []
    for session in entries["sessions"]:
        person = session["participant"]
        check(bool(person) and person not in participants and session["independent"] is True,
              "Expected independent, uniquely identified sessions")
        participants.add(person)
        answers = session["tasks"]
        check(bool(answers) and set(answers) <= set(TASKS), "Unexpected or empty independent task session")
        covered.update(answers)
        for key, item in answers.items():
            check(type(item["elapsedMs"]) in (int, float) and item["elapsedMs"] > 0, "Invalid real elapsed time")
            total += 1
            correct += item["answer"] == expected[key]
            if oracle["tasks"][key]["overview"]:
                overview_ms.append(item["elapsedMs"])
    check(len(participants) >= 2 and overview_ms, "Independent participants and overview observations are required")
    check(covered == set(TASKS), "The participants did not complete all ten canonical tasks")
    median = statistics.median(overview_ms)
    return {"schema": "sobol.office-independent-judgment.v1", "dossierSha256": sha(dossier), "observer": human["reviewer"],
            "visual": decisions, "participants": len(participants), "tasksObserved": total, "correct": correct,
            "fractionCorrect": correct / total, "medianOverviewMs": median,
            "metMeasuredThresholds": all(v == "accepted" for v in decisions.values()) and correct / total >= .90 and median <= 10000}


def main():
    argv = argparse.ArgumentParser()
    modes = argv.add_subparsers(dest="mode", required=True)
    prepare = modes.add_parser("prepare")
    prepare.add_argument("directories", nargs="+", type=Path)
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
