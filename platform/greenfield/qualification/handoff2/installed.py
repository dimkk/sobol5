#!/usr/bin/env python3
"""Run public-protocol probes against the owner kit on a clean receiving host."""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import traceback
import subprocess
import sys
import tempfile
import urllib.request

from native_mcp import Mcp


def digest(path):
    with path.open("rb") as source:
        h = hashlib.sha256()
        while chunk := source.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


@contextlib.contextmanager
def launch(kit, generation):
    operators = kit / "platform/greenfield/ops/recovery"
    runtime = kit / "generation"
    subprocess.run([sys.executable, "-I", operators / "verify_toolkit.py", runtime,
                    "--expect", generation], check=True, stdout=sys.stderr)
    subprocess.run([sys.executable, "-B", operators / "runtime_generation.py", "check", runtime,
                    "--expect", generation], check=True, stdout=sys.stderr)
    # Only the delivered operators locate and launch the installed binaries.
    sys.path.insert(0, str(operators))
    import runtime_health as runner
    with tempfile.TemporaryDirectory(prefix="h2-receiver-") as temporary, contextlib.ExitStack() as stack:
        state = Path(temporary)
        home, project, env = runner.config(runtime, state)
        port = runner.port()
        origin = f"http://127.0.0.1:{port}"
        secret = secrets.token_hex(32)
        fd = stack.enter_context(tempfile.TemporaryFile())
        fd.write(json.dumps({"mode": "desktop", "host": "127.0.0.1", "port": port,
                 "t3Home": str(home), "noBrowser": True, "tailscaleServeEnabled": False,
                 "tailscaleServePort": 443, "shellEnvironmentPrepared": True,
                 "desktopBootstrapToken": secret}).encode())
        fd.seek(0)
        log = stack.enter_context(tempfile.TemporaryFile())
        argv = runner.t3_args(runtime, home, project, port)
        argv[-1:-1] = ["--bootstrap-fd", str(fd.fileno())]
        proc = subprocess.Popen(argv, cwd=project, env=env, stdout=log, stderr=log,
                                pass_fds=(fd.fileno(),), start_new_session=True)
        stack.callback(runner.stop, proc)
        runner.read_when_ready(proc, urllib.request.Request(origin + "/api/auth/session"), log)
        issued = subprocess.run([*argv[:2], "auth", "session", "issue", "--subject", "mcp-client",
                                 "--scope", "orchestration:read", "--scope", "orchestration:operate",
                                 "--json", "--base-dir", home], cwd=project, env=env,
                                stdout=subprocess.PIPE, check=True, text=True, timeout=60)
        session = json.loads(issued.stdout)
        if session["subject"] != "mcp-client" or not session["token"] or not session["sessionId"]:
            raise RuntimeError("native CLI did not issue an identified MCP client credential")
        yield origin, secret, session["sessionId"], Mcp(origin, session["token"]), home / "userdata/statev2.sqlite"


def run(args):
    if digest(args.archive) != args.runtime_sha256:
        raise ValueError("runtime tar differs from the producing job's digest")
    with launch(args.kit.resolve(strict=True), args.generation) as (origin, secret, session_id, mcp, database):
        def attempts():
            with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                return db.execute("SELECT COUNT(*) FROM sobol_model_attempts").fetchone()[0]
        before = attempts()
        mcp.initialize()
        catalog = mcp.catalog()
        if "t3_thread_list" not in catalog:
            raise AssertionError("native T3 MCP catalog is missing")
        # These tools are required from the first and the last Handoff 2 scenarios.
        markers = {"sobol_capabilities_get", "sobol_organization_create"}
        missing = markers - catalog.keys()
        if args.historical_control:
            if missing != markers:
                raise AssertionError("pre-Handoff generation unexpectedly exposes the new control contract")
            observation = {"scope": "pre-handoff-negative-control",
                           "observedMissing": sorted(missing), "t3NativeCatalogRead": True}
        else:
            if missing:
                raise AssertionError("installed catalog is missing " + ", ".join(sorted(missing)))
            if not all((args.chromium, args.playwright_root, args.catalog)):
                raise ValueError("positive mode requires --chromium, --playwright-root and --catalog")
            from office_mcp_scenario import qualify
            specs = json.loads(args.catalog.read_bytes())
            observation = qualify(args, origin, secret, session_id, mcp, catalog,
                                  specs if isinstance(specs, list) else specs["operations"])
        after = attempts()
        if not before == after == 0:
            raise AssertionError("Control-plane observations issued unexpected inference")
        observation["physicalModelAttempts"] = after
    return {"schema": "sobol.h2.installed-probe.v1", "runtimeSha256": args.runtime_sha256,
            "generation": args.generation, "nativeToolCount": len(catalog), **observation}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--runtime-sha256", required=True)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--historical-control", action="store_true")
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--playwright-root", type=Path)
    parser.add_argument("--catalog", type=Path, help="independent frozen Handoff 2 operation catalog")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = run(args)
    except Exception as exc:
        # Keep tokens, server logs, process arguments and payloads off the retained receipt.
        stack = traceback.extract_tb(exc.__traceback__)
        location = stack[-1]
        phase = next((frame.name for frame in reversed(stack)
                      if Path(frame.filename).name in {"installed.py", "office_mcp_scenario.py", "native_mcp.py"}), "launch")
        finding = {"schema": "sobol.h2.receiver-counterexample.v1", "disposition": "hold",
                   "runtimeSha256": args.runtime_sha256, "generation": args.generation,
                   "phase": phase, "errorType": type(exc).__name__, "file": Path(location.filename).name,
                   "line": location.lineno, "check": (location.line or "")[:240]}
        if isinstance(exc, (AssertionError, TimeoutError, ValueError)):
            finding["reason"] = str(exc)[:240]
        with args.output.open("x") as destination:
            json.dump(finding, destination, sort_keys=True, indent=2)
            destination.write("\n")
        raise
    with args.output.open("x") as destination:
        json.dump(result, destination, sort_keys=True, indent=2)
        destination.write("\n")


if __name__ == "__main__":
    main()
