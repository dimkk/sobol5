"""Exercise the actual installed Office on an isolated loopback receiver."""
import argparse
import contextlib
import json
from pathlib import Path
import sqlite3
import subprocess
import time

from installed import digest, launch


def main():
    parser = argparse.ArgumentParser()
    for field in ("archive", "kit", "playwright-root", "chromium", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    for field in ("runtime-sha256", "generation"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--mode", choices=("visual", "pressure"), default="visual")
    parser.add_argument("--nodes", type=int, default=500)
    parser.add_argument("--soak-minutes", type=int, choices=(0, 120), default=120)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    evidence = {"schemaVersion": "sobol.office-browser-installed.v1", "runtimeSha256": args.runtime_sha256,
                "generation": args.generation, "mode": args.mode, "qualified": False}
    if args.mode == "visual":
        evidence["requestedVisualProfile"] = {"nodes": args.nodes, "soakMinutes": args.soak_minutes}
    start = time.monotonic()
    try:
        assert digest(args.archive) == args.runtime_sha256, "installed archive differs from upstream build receipt"
        with launch(args.kit.resolve(strict=True), args.generation, True) as service:
            origin, bootstrap, _, mcp, database, _, _, physical_count = service[:8]
            def attempts():
                with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                    return db.execute("SELECT COUNT(*) FROM sobol_model_attempts").fetchone()[0]
            mcp.initialize()
            tools = mcp.catalog()
            assert {"sobol_organization_create", "sobol_organization_get", "sobol_structure_change"} <= set(tools)
            before, physical_before = attempts(), physical_count()
            try:
                subprocess.run([args.kit / "generation/bin/node", str(Path(__file__).with_name("office_profile_cli.mjs")),
                                str(args.playwright_root), str(args.chromium), str(args.output),
                                str(args.nodes), str(args.soak_minutes), args.mode], text=True, check=True,
                               input=json.dumps({"origin": origin, "bootstrap": bootstrap}), timeout=60 * (105 if args.mode == "pressure" else args.soak_minutes + 28))
            finally:
                evidence["modelAttemptDelta"] = attempts() - before
                evidence["physicalProviderRequests"] = physical_count() - physical_before
            assert evidence["modelAttemptDelta"] == evidence["physicalProviderRequests"] == 0
        evidence["qualified"] = True
    finally:
        profile = args.output / ("office-profile.json" if args.mode == "visual" else "office-pressure.json")
        if profile.is_file():
            evidence["reportSha256"] = digest(profile)
        evidence["elapsedSeconds"] = time.monotonic() - start
        (args.output / "office-installed-receipt.json").write_text(json.dumps(evidence, indent=2) + "\n")


if __name__ == "__main__":
    main()
