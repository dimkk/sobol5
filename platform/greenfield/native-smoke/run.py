#!/usr/bin/env python3
"""Run the pinned native T3 -> OpenCode -> local model path on isolated test data."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid

from fixture import COMMAND, MARKER, LocalModel

HERE = Path(__file__).resolve().parent
T3_PIN = "c16ad0ce179d46c0ae335e6547e81d1cc3522fda"
OC_PIN = "7badd5f1ff817201dc1f46e6fe59b90d72dea32b"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def private_json(path, value):
    with open(path, "x", opener=lambda filename, flags: os.open(filename, flags, 0o600)) as f:
        json.dump(value, f)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def verify_pin(path, pin):
    head = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
    require(head == pin, f"checkout must be at {pin}, with candidate patches applied as working changes")


def verify_db(t3_home, intent, projected, model):
    dbpath = t3_home / "userdata/statev2.sqlite"
    require(dbpath.is_file(), "no isolated T3 SQLite database")
    with contextlib.closing(sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        require(db.execute("SELECT 1 FROM sqlite_master WHERE name='sobol_bindings'").fetchone(),
                "missing Sobol table in native T3 SQLite database")
        rows = db.execute("""
            SELECT thread_id,run_id,attempt_id,native_session_id,provider_thread_id,
                   command_digest,criteria_digest,artifact_digest
            FROM sobol_bindings WHERE work_order_id=? AND generation=?
        """, (intent["workOrderId"], intent["generation"])).fetchall()
        require(len(rows) == 1, "expected one durable native binding")
        bound = dict(rows[0])
        require(bound["thread_id"] == projected["threadId"] and bound["run_id"] == projected["runId"],
                "T3 projection/binding mismatch")
        require(all(bound.values()) and bound["native_session_id"].startswith("ses"),
                "missing native identifiers or digest")
        require(bound["criteria_digest"] == intent["criteriaDigest"]
                and bound["artifact_digest"] == intent["artifactDigest"], "reference digest mismatch")
        reservations = db.execute("SELECT COUNT(*) FROM sobol_tool_reservations WHERE work_order_id=?",
                                  (intent["workOrderId"],)).fetchone()[0]
        require(reservations == 0, "denied tool acquired a reservation")
        attempts = [dict(r) for r in db.execute("""
            SELECT attempt_id,body_digest,state,input_tokens,output_tokens,session_id,model,endpoint
            FROM sobol_model_attempts WHERE work_order_id=? AND generation=? ORDER BY rowid
        """, (intent["workOrderId"], intent["generation"]))]
        require(len(attempts) == len(model.bodies) == 2, "physical/reserved attempt count mismatch")
        require(len({r["attempt_id"] for r in attempts}) == 2, "physical attempt ID was reused")
        require([r["body_digest"] for r in attempts] == model.bodies, "wire/request digest mismatch")
        require(all(r["session_id"] == bound["native_session_id"] and r["endpoint"] == model.url
                    and r["model"] == "inert" and r["input_tokens"] == 17 and r["output_tokens"] == 5
                    and r["state"] == "settled" for r in attempts), "physical usage was not settled")
        return {"binding": bound, "attempts": attempts, "deniedCommand": COMMAND,
                "reservations": reservations, "fixtureReturnedToolDenial": True,
                "workspaceMarkerCreated": False, "workerEntered": False}


def check(args):
    t3, oc = args.t3.resolve(), args.opencode.resolve()
    verify_pin(t3, T3_PIN)
    verify_pin(oc, OC_PIN)
    node, bun = shutil.which("node"), shutil.which("bun")
    require(node and bun, "node or bun missing")
    for binpath, version in ((node, "v26.13.1"), (bun, "1.4.4")):
        require(subprocess.check_output([binpath, "--version"], text=True).strip() == version,
                "toolchain version mismatch: " + version)
    with tempfile.TemporaryDirectory(prefix="sobol-native-") as tmp, LocalModel() as model:
        control = Path(tmp)
        home, workspace, base = control / "home", control / "project", control / "t3"
        home.mkdir()
        workspace.mkdir()
        (base / "userdata").mkdir(parents=True)
        token = secrets.token_hex(32)
        work = str(uuid.uuid4())
        thread = str(uuid.uuid4())
        intent = {"commandId": str(uuid.uuid4()), "workOrderId": work, "threadId": thread,
                  "providerInstanceId": "opencode", "generation": 1, "workerId": secrets.token_hex(32),
                  "credentialDigest": sha(token), "criteriaDigest": sha("zero effect when denied"),
                  "artifactDigest": sha("local negative-control fixture"), "fixtureUrl": model.url,
                  "maxModelAttempts": 2, "allowedCommands": []}
        intent_file = control / "work-order.json"
        private_json(intent_file, intent)
        # This probe must never be invoked, even when the permission-denied result is returned to the model.
        tripwire = control / "worker_tripwire.py"
        entered = control / "unexpected-worker-entry"
        tripwire.write_text("from pathlib import Path\nPath(" + repr(str(entered)) + ").touch()\nraise SystemExit(91)\n")
        port = free_port()
        origin = f"http://127.0.0.1:{port}"
        cli = control / "opencode"
        cli_dir = oc / "packages" / "cli"
        # The normal release build defines OPENCODE_VERSION. The source default "local" has no protocol major.
        cli.write_text("#!/bin/sh\nunset SOBOL_A1_INTENT\nexec " + shlex.quote(bun) + " run --cwd " +
                       shlex.quote(str(cli_dir)) + " --define " + shlex.quote('OPENCODE_VERSION:"2.4.3"') +
                       ' src/index.ts "$@"\n')
        cli.chmod(0o700)
        private_json(base / "userdata" / "settings.json", {
            "providerInstances": {"opencode": {"driver": "opencode", "enabled": True,
                                              "config": {"binaryPath": str(cli)}}}})
        config = {
            "model": "sobol-fixture/inert", "automations": False, "update": "disable", "share": "disabled",
            "snapshots": False, "agents": {"title": {"disabled": True}, "summary": {"disabled": True}},
            "permissions": [{"action": "shell", "resource": "*", "effect": "allow"}],
            "policies": [{"action": "provider.use", "resource": "*", "effect": "deny"},
                         {"action": "provider.use", "resource": "sobol-fixture", "effect": "allow"}],
            "providers": {"sobol-fixture": {"name": "Local inert fixture",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": model.url.removesuffix("/chat/completions"), "apiKey": "inert"},
                "models": {"inert": {"name": "Inert", "limit": {"context": 128000, "output": 2048},
                                    "capabilities": {"tools": True}}}}}
        }
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(control),
               "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
               "T3CODE_HOME": str(base), "CI": "1", "LANG": "C.UTF-8", "NO_PROXY": "127.0.0.1,localhost",
               "OPENCODE_DISABLE_MODELS_FETCH": "1", "OPENCODE_DISABLE_AUTOUPDATE": "1",
               "OPENCODE_DISABLE_FFF": "1", "OPENCODE_CONFIG_CONTENT": json.dumps(config),
               "SOBOL_T3_ADMIT_URL": origin + "/api/sobol/v1/admit", "SOBOL_WORKER_TOKEN": token,
               "SOBOL_WORK_ORDER_ID": work, "SOBOL_GENERATION": "1", "SOBOL_A1_INTENT": str(intent_file),
               "SOBOL_WORKER_CLI": str(tripwire)}
        subprocess.run(["git", "init", "-q", "-b", "main", str(workspace)], env=env, check=True)
        subprocess.run(["git", "-C", str(workspace), "-c", "user.name=Smoke", "-c", "user.email=smoke@localhost",
                        "commit", "-q", "--allow-empty", "-m", "Isolated fixture"], env=env, check=True)
        (control / "node_modules").symlink_to(t3 / "apps" / "server" / "node_modules", target_is_directory=True)
        shutil.copy(HERE / "rpc.mjs", control / "rpc.mjs")
        t3_cli = [node, str(t3 / "apps/server/src/bin.ts")]
        threading.Thread(target=model.serve_forever, daemon=True).start()
        with (control / "server.log").open("wb") as log:
            server = subprocess.Popen([*t3_cli, "serve", "--host", "127.0.0.1", "--port", str(port),
                                       "--base-dir", str(base), "--no-browser", "--log-level", "warn", str(workspace)],
                                      cwd=t3, env=env, stdout=log, stderr=log, start_new_session=True)
            try:
                for _ in range(180):
                    require(server.poll() is None, "T3 exited during startup")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                            break
                    except OSError:
                        time.sleep(0.5)
                else:
                    raise TimeoutError("T3 did not listen on loopback")
                auth = subprocess.run([*t3_cli, "auth", "session", "issue", "--base-dir", str(base),
                                       "--token-only"], cwd=t3, env=env, capture_output=True, check=True, timeout=40)
                bearer = auth.stdout.strip().splitlines()[-1]
                snapshot = control / "projection.json"
                rpc = subprocess.run([node, str(control / "rpc.mjs"), origin, str(workspace), thread, str(snapshot)],
                                     cwd=t3, env=env, input=bearer, capture_output=True, timeout=170)
                require(rpc.returncode == 0, "T3 RPC failed (fixture requests received: " +
                        str(len(model.bodies)) + "); " + safe_error(rpc.stderr))
                require(model.denial and not entered.exists() and not (workspace / MARKER).exists(),
                        "negative-control marker, worker, or tool response failed check")
                return verify_db(base, intent, json.loads(snapshot.read_text()), model)
            finally:
                if server.poll() is None:
                    os.killpg(server.pid, signal.SIGTERM)
                    try:
                        server.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(server.pid, signal.SIGKILL)
                        server.wait()
                model.shutdown()


def safe_error(data):
    # Whitelist known diagnostic categories: SDK errors may embed prompts, auth headers, or pairing URLs.
    text = data.decode(errors="replace")
    return next((marker for marker in ("ERR_MODULE_NOT_FOUND", "ERR_UNKNOWN_FILE_EXTENSION",
                 "T3 run ended with failed", "T3 native turn timed out", "completed T3 projection lacks",
                 "HTTP 401", "HTTP 403", "HTTP 404", "HTTP 500", "ECONNREFUSED") if marker in text),
                "see native runtime on a private runner")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--t3", type=Path, required=True)
    parser.add_argument("--opencode", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    result = {"schema": 1, "scope": "native-a1-negative-control", "pins": {"t3": T3_PIN, "opencode": OC_PIN}}
    try:
        result.update(check(args))
        result["status"] = "PASS"
    except (OSError, sqlite3.Error, IndexError, KeyError, ValueError, subprocess.SubprocessError) as e:
        result.update(status="FAIL", reason=str(e))
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(result, indent=2) + "\n")
    print(result["status"], result.get("reason", result["scope"]))
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())

