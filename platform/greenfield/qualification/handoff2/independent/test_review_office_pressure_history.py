"""Negative controls use only the public original and in-memory copies."""
import copy
import json
import sys
import zipfile
from pathlib import Path

from review_office_pressure import inspect_profile, retained_history, validate_distinct_history


def rejected(action):
    try:
        action()
    except (ValueError, KeyError, TypeError):
        return
    raise AssertionError("an invalid observation was accepted")


def check(archive):
    with zipfile.ZipFile(archive) as source:
        report, progress, loaded = [json.loads(source.read(name)) for name in
            ("office-pressure.json", "office-history-progress.json", "office-load-progress.json")]
    done = retained_history(report, progress)
    validate_distinct_history(report, done)
    outcome, violations, phases = inspect_profile(report, loaded, progress)
    assert len(done) < len(report["history"]) and outcome == "fail" and violations
    for changes in ({"reason":"unknown"}, {"unknown":True}, {"committed":report["durableReceipts"] + 1},
                    {"reached":True}, {"target":report["durableReceipts"]}):
        other = copy.deepcopy(report)
        other["history"][-1].update(changes)
        rejected(lambda: retained_history(other, progress))
    other = copy.deepcopy(report)
    other["phaseCounts"]["history"] -= 1
    rejected(lambda: retained_history(other, progress))
    earlier = copy.deepcopy(progress)
    earlier["phaseCounts"]["five-clients"] -= 1
    rejected(lambda: retained_history(report, earlier))
    other = copy.deepcopy(report)
    if done:
        other["history"][0]["distinctPairs"][0]["left"]["commitSeq"] += 1
        rejected(lambda: validate_distinct_history(other, other["history"][:-1]))
    other = copy.deepcopy(report)
    del other["phases"][1]["maxAcksInTargetWindow"]
    rejected(lambda: inspect_profile(other, {**loaded, "phases":other["phases"]},
                                      {**progress, "phases":other["phases"]}))
    print("Validated the original native history prefix, two load windows and independent rejection controls.")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
