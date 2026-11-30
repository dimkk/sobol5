"""Exercise individual business-logic source mutations on disposable copies of the native writer."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def run_test(source_dir, case):
    pattern = "^" + re.escape(case["testName"]) + "$"
    proc = subprocess.run(
        ["node", "--test", "--test-reporter=tap", "--test-name-pattern", pattern,
         str(source_dir / case["testFile"])],
        capture_output=True, text=True, timeout=90, check=False)
    return proc.returncode, proc.stdout + proc.stderr


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--product", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    source = args.product.resolve() / "apps/server/src/sobol"
    cases = json.loads(Path(__file__).with_name("business-mutations.json").read_text())
    baselines = {}
    results = []
    for case in cases:
        target = (case["testFile"], case["testName"])
        if target not in baselines:
            exit_code, tap = run_test(source, case)
            if exit_code or not re.search(r"^ok \d+ - " + re.escape(target[1]) + r"$", tap, re.M):
                raise RuntimeError("Unmodified baseline failed or skipped: " + target[1] + "\n" + tap[-5000:])
            baselines[target] = True
        with tempfile.TemporaryDirectory(prefix=".sobol-qualification-", dir=source.parent) as slot:
            # The sibling directory retains the product module resolution and T3 workspace imports.
            mirror = Path(slot)
            shutil.copytree(source, mirror, dirs_exist_ok=True)
            file = mirror / case["source"]
            original = file.read_text()
            if original.count(case["match"]) != 1:
                raise RuntimeError("Mutation no longer identifies one source expression: " + case["id"])
            file.write_text(original.replace(case["match"], case["replacement"]))
            exit_code, tap = run_test(mirror, case)
            exact_test = bool(re.search(r"^not ok \d+ - " + re.escape(case["testName"]) + r"$", tap, re.M))
            killed = (exit_code == 1 and exact_test and "ERR_ASSERTION" in tap and case["assertion"] in tap)
            results.append({"id":case["id"],"source":case["source"],"test":case["testName"],
                            "baseline":"passed","observedExitCode":exit_code,"killed":killed,
                            "expectedAssertion":case["assertion"]})
            print(case["id"], "killed" if killed else "unqualified", flush=True)
            if not killed:
                print(tap[-5500:], flush=True)
    report = {"schema":"sobol.business-source-mutations.v1","commit":os.getenv("GITHUB_SHA"),
              "baselineTestCount":len(baselines),"results":results}
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    return 0 if all(row["killed"] for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
