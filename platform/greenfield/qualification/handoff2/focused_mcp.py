#!/usr/bin/env python3
"""Replay an installed scoped-resource or stock-provider probe on an isolated receiver."""
import argparse
import contextlib
import json
import sqlite3
from pathlib import Path
import traceback
from uuid import uuid4

from installed import digest, launch
from resource_scenario import exercise_seeded_resources
from provider_mcp_scenario import exercise_bound_provider
from rendezvous import public_rpc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--runtime-sha256", required=True)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--chromium", type=Path, required=True)
    parser.add_argument("--playwright-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--provider", action="store_true")
    args = parser.parse_args()
    proof = {"schema": "sobol.h2.installed-mcp-probe.v1", "generation": args.generation,
             "runtimeSha256": args.runtime_sha256, "verified": []}
    try:
        if digest(args.archive) != args.runtime_sha256:
            raise ValueError("archive digest differs from the independent producer receipt")
        # Keep the actual registered deterministic endpoint active even for a read-only probe.
        with launch(args.kit, args.generation, True) as session:
            origin, bootstrap, session_id, mcp, db, _, standard_turn, count, witness = session
            mcp.initialize()
            def attempts():
                with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro",uri=True)) as reader:
                    return reader.execute("SELECT (SELECT COUNT(*) FROM sobol_model_attempts),"
                                          "(SELECT COUNT(*) FROM orchestration_v2_projection_run_attempts)").fetchone()
            observed, initial_attempts = count(), attempts()
            scope, resources = exercise_seeded_resources(args, origin, bootstrap, session_id, mcp)
            if count() != observed or attempts() != initial_attempts:
                raise AssertionError("the resource control plane created a model request or native attempt")
            proof["verified"].append({**resources, "extraModelRequests": 0, "extraNativeAttempts": 0})
            if args.provider:
                ordinary = standard_turn()
                proof["verified"].append({"phase": "ordinary-native-T3-provider", **ordinary})
                selection = {"instanceId": "opencode", "model": witness.selection}
                projection = public_rpc(args, origin, bootstrap, "projects.mutate", {"type": "project.update",
                             "commandId": str(uuid4()), "projectId": ordinary["nativeProject"],
                             "defaultModelSelection": selection})
                if projection["id"] != ordinary["nativeProject"] or projection["defaultModelSelection"] != selection:
                    raise AssertionError("registered native project did not retain the verified model")
                proof["verified"].append(exercise_bound_provider(args, origin, bootstrap, db, witness, scope))
        proof["disposition"] = "verified-requested-subset"
    except Exception as exc:
        position = traceback.extract_tb(exc.__traceback__)[-1]
        proof.update({"disposition": "hold", "location": Path(position.filename).name, "line": position.lineno,
                      "errorType": type(exc).__name__})
        if isinstance(exc, (AssertionError, TimeoutError, ValueError)):
            proof["reason"] = str(exc)[:220]
        raise
    finally:
        with args.output.open("x") as out:
            json.dump(proof, out, sort_keys=True, indent=2)
            out.write("\n")


if __name__ == "__main__":
    main()
