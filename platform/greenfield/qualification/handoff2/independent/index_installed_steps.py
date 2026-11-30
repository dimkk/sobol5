#!/usr/bin/env python3
"""Preserve the exact receiver bytes and locate labelled observations from the installed runs."""
import argparse
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]/"ops/release"))
from assess import canonical, object_record, require, sha, validate_h2_delivery
from scenario_evidence import DEFINITIONS


def entries(value, pointer=""):
    if isinstance(value, list):
        for index, item in enumerate(value):
            yield from entries(item, f"{pointer}/{index}")
    elif isinstance(value, dict):
        yield pointer, value
        for key, item in value.items():
            escaped = key.replace("~","~0").replace("/","~1")
            yield from entries(item, f"{pointer}/{escaped}")


def index_reports(subject, runtime, paths, definitions, destination):
    scenarios = {}
    for name, pin in DEFINITIONS.items():
        source, = definitions.glob(f"{name}-*.json")
        definition = object_record(source, pin)
        scenarios[name] = {"definition":pin, "seed":definition["seed"],
                           "steps":{step["id"]:[] for step in definition["steps"]}}
    reports = {}
    destination.mkdir(exist_ok=False)
    for path in paths:
        raw = path.read_bytes()
        record = json.loads(raw)
        require(record.get("runtimeSha256") == runtime["tarSha256"] and record.get("generation") == runtime["generation"],
                "receiver observation belongs to another installed runtime")
        pin = sha(raw)
        (destination / pin).write_bytes(raw)
        coordinate = {"source":path.parent.name,"file":path.name}
        if pin in reports:
            reports[pin]["sources"].append(coordinate)
            continue
        reports[pin] = {"schema":record["schema"], "phase":record.get("phase"), "reason":record.get("reason"),
                        "sources":[coordinate]}
        for pointer, observed in entries(record):
            scenario, step = observed.get("scenarioId"), observed.get("stepId")
            label = observed.get("phase")
            if not scenario and isinstance(label,str):
                match = re.fullmatch(r"(E2E-0[123])\.(S\d\d)",label)
                if match:
                    scenario, step = match.groups()
            if scenario is None and step is None:
                continue
            require(scenario in scenarios and step in scenarios[scenario]["steps"], "unknown installed step label")
            scenarios[scenario]["steps"][step].append({"report":pin, "pointer":pointer, "surface":observed.get("surface")})
    result = {"format":"sobol.installed-step-inventory.v1","subject":subject,"runtimeSha256":runtime["tarSha256"],
              "generation":runtime["generation"],"reports":reports,"scenarios":scenarios}
    (destination/"step-inventory.json").write_bytes(canonical(result))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dossier",type=Path)
    parser.add_argument("subject")
    parser.add_argument("destination",type=Path)
    parser.add_argument("reports",type=Path,nargs="*")
    args = parser.parse_args()
    record = object_record(args.dossier/"subject.json",args.subject)
    runtime, _ = validate_h2_delivery(args.dossier,record["inputs"])
    index_reports(args.subject,runtime,args.reports,HERE.parent/"fixtures/scenarios",args.destination)
