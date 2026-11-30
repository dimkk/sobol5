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
                           "worlds":{variant:[] for variant in definition["surfaces"]},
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
        nodes = list(entries(record))
        worlds = {}
        for pointer, world in nodes:
            if world.get("schema") != "sobol.h2.scenario-variant-world.v1":
                continue
            scenario, variant = world.get("scenarioId"), world.get("variant")
            require(scenario in scenarios and variant in scenarios[scenario]["worlds"]
                    and world.get("fixtureSha256") == DEFINITIONS[scenario]
                    and world.get("runtimeSha256") == runtime["tarSha256"]
                    and world.get("generation") == runtime["generation"]
                    and world.get("role") in ("donor", "receiver", "experiment", "standalone")
                    and all(re.fullmatch(r"[a-f0-9]{64}", str(world.get(key)))
                            for key in ("bootSha256", "installationSha256")), "invalid installed world identity")
            digest = sha(canonical(world))
            worlds[digest] = (scenario, variant)
            scenarios[scenario]["worlds"][variant].append({"report":pin,"pointer":pointer,"sha256":digest})
        for pointer, observed in nodes:
            if observed.get("schema") == "sobol.h2.scenario-variant-world.v1":
                continue
            if observed.get("schema") == "sobol.h2.repair-world.v1":
                require(observed.get("scenarioId") == "E2E-01" and
                        worlds.get(observed.get("worldSha256")) == ("E2E-01", observed.get("variant")),
                        "repair terminal belongs to another installation")
                for key, step, data in (("terminal", "S20", "data"), ("comparison", "S21", "observation")):
                    part = observed.get(key, {})
                    require(part.get("step") == step and isinstance(part.get(data), dict)
                            and part.get("sha256") == sha(canonical(part[data])), "invalid repair terminal content")
                continue
            scenario, step = observed.get("scenarioId"), observed.get("stepId")
            label = observed.get("phase")
            if not scenario and isinstance(label,str):
                match = re.fullmatch(r"(E2E-0[123])\.(S\d\d)",label)
                if match:
                    scenario, step = match.groups()
            if scenario is None and step is None:
                continue
            require(scenario in scenarios and step in scenarios[scenario]["steps"], "unknown installed step label")
            if observed.get("schema") == "sobol.h2.scenario-variant-operation.v1":
                require(worlds.get(observed.get("worldSha256")) == (scenario, observed.get("surface")),
                        "installed operation belongs to another world")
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
