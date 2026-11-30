import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

parser = argparse.ArgumentParser()
for name in ("staged", "kit", "driver", "source_root", "chrome", "output"):
    parser.add_argument("--" + name.replace("_", "-"), dest=name, type=Path, required=True)
for name in ("generation", "source", "tree"):
    parser.add_argument("--" + name, required=True)
args = parser.parse_args()
sys.path.insert(0, str(args.staged))
from installed import launch

args.output.mkdir(exist_ok=True)
output = args.output / "measurements.json"
with launch(args.kit, args.generation, False) as service:
    origin, bootstrap, _, _, database = service[:5]
    def attempts():
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as db:
            return db.execute("SELECT count(*) FROM sobol_model_attempts").fetchone()[0]
    before = attempts()
    run = subprocess.run([args.kit / "generation/bin/node", Path(__file__).with_name("profile.mjs"),
                          args.source_root, args.driver, args.chrome, output, args.source, args.generation, args.tree],
                         input=json.dumps({"origin": origin, "bootstrap": bootstrap}), text=True, timeout=600)
    delta = attempts() - before
    summary = {"driverExit": run.returncode, "modelAttemptDelta": delta, "generation": args.generation,
               "runtimeSource": args.source, "productTree": args.tree, "completedPhases": 0}
    if output.exists():
        summary["completedPhases"] = len(json.loads(output.read_bytes())["phases"])
    (args.output / "summary.json").write_text(json.dumps(summary, sort_keys=True) + "\n")
    if run.returncode or delta or summary["completedPhases"] != (5 if os.environ.get("SOBOL_PROFILE_NATIVE_ONLY") == "1" else 7):
        raise SystemExit("controlled subscription measurements did not finish")
