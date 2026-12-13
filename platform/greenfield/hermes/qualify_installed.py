"""Install a disposable Linux kit and exercise both real harnesses under one Office budget."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parent / "ops" / "recovery"))
from native_inference import deterministic_provider, PRIMARY_MODEL, PRIMARY_PROVIDER


def endpoint(witness):
    return witness.config["providers"][PRIMARY_PROVIDER]["settings"]["baseURL"] + "/chat/completions"


@contextmanager
def installed_server(root):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    token = secrets.token_hex(32)
    bootstrap = {"mode": "desktop", "host": "127.0.0.1", "port": port, "t3Home": str(root / "state/t3"),
                 "noBrowser": True, "tailscaleServeEnabled": False, "tailscaleServePort": 443,
                 "shellEnvironmentPrepared": True, "desktopBootstrapToken": token}
    with tempfile.TemporaryFile() as auth:
        auth.write(json.dumps(bootstrap).encode())
        auth.seek(0)
        child = subprocess.Popen([root / "sobol", "--port", str(port), "--bootstrap-fd", str(auth.fileno())],
                                 pass_fds=(auth.fileno(),), start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 90
            client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            while child.poll() is None and time.monotonic() < deadline:
                try:
                    with client.open(origin + "/api/auth/session", timeout=2) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.15)
            else:
                raise RuntimeError("The installed T3 server did not start")
            yield {"origin": origin, "bootstrap": token, "workspaceRoot": str(root / "state/workspace")}
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(20)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()


def verify(root, hermes, opencode, efforts, calls):
    assert len(hermes.received) == len(hermes.request_digests) == len(efforts)
    assert len(opencode.received) == len(opencode.request_digests) == 1
    assert set(calls) == set(range(1, len(efforts) + 1))
    by_effort = {calls[index]: digest for index, digest in enumerate(hermes.request_digests, 1)}
    assert sorted(by_effort) == sorted(efforts.values())
    witnesses = {instance: (hermes, by_effort[effort]) for instance, effort in efforts.items()}
    witnesses["opencode"] = (opencode, opencode.request_digests[0])
    dbpath, = (root / "state/t3").rglob("statev2.sqlite")
    db = sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True)
    try:
        rows = db.execute("""
            SELECT j.instance,j.settled,j.usage_problem,j.sealed_tree IS NOT NULL,j.native_session=p.session_id,
                a.generation+1=p.generation,p.model,p.endpoint,p.body_digest,c.settlement,
                t.status,json_extract(t.payload_json,'$.turnTokenUsage'),j.native_session
            FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
            LEFT JOIN sobol_control_native_physical p ON j.attempt=p.turn_attempt AND j.order_id=p.work_order_id
            LEFT JOIN sobol_control_charges c ON c.attempt=p.attempt
            LEFT JOIN orchestration_v2_projection_provider_turns t ON t.run_attempt_id=j.attempt
        """).fetchall()
        assert len({r[-1] for r in rows}) == len(rows) == len(witnesses) and {row[0] for row in rows} == set(witnesses)
        for instance, settled, problem, sealed, session, generation, model, url, digest, used, status, raw, _ in rows:
            receiver, expected_digest = witnesses[instance]
            assert digest == expected_digest
            assert url == endpoint(receiver)
            assert model == (PRIMARY_MODEL if instance in efforts else receiver.selection)
            assert settled == sealed == session == generation == 1 and problem is None
            assert json.loads(used) == [17, 5] and status == "completed"
            usage = json.loads(raw)
            assert usage["usageStatus"] == "complete" and usage["inputTokens"] == 17 and usage["outputTokens"] == 5
        assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
    finally:
        db.close()


def check_hermes(request, ordinal, calls):
    assert ordinal not in calls
    calls[ordinal] = request["reasoning_effort"]
    assert b"Bearer " not in json.dumps(request).encode()
    names = {tool["function"]["name"] for tool in request["tools"]}
    assert len(names) == 36 and all(name.startswith("sobol_") for name in names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path, help="directory with the extracted kit installer")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--hermes-source", type=Path, help="optional checkout of the pinned Hermes release")
    source.add_argument("--offline", type=Path, help="matching offline supplement for the extracted kit")
    parser.add_argument("--multiple-hermes", action="store_true",
                        help="also dispatch a third member at high effort on the same local Hermes model")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run qualification with assertions enabled")
    os.umask(0o077)
    calls = {}
    efforts = {"sobol-hermes": "low"}
    with tempfile.TemporaryDirectory(prefix="sobol-dual-") as directory, \
            deterministic_provider(secrets.token_hex(16), reply_to_request=lambda r, n: check_hermes(r, n, calls)) as hermes, \
            deterministic_provider(secrets.token_hex(16)) as opencode:
        root = Path(directory).resolve() / "installed"
        command = [sys.executable, "-B", args.kit.resolve() / "install.py", root, "--endpoint", endpoint(hermes),
                   "--model", PRIMARY_MODEL, "--effort", "low"]
        if args.multiple_hermes:
            command.extend(["--hermes-profile", PRIMARY_MODEL, "high"])
        if args.hermes_source:
            command.extend(["--hermes-source", args.hermes_source.resolve()])
        if args.offline:
            command.extend(["--offline", args.offline.resolve()])
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        secondary = None
        if args.multiple_hermes:
            base = hashlib.sha256((root / "state/hermes/profile.json").read_bytes()).hexdigest()
            pin = json.dumps([base, PRIMARY_MODEL, "high"], separators=(",", ":")).encode()
            secondary = "sobol-hermes-" + hashlib.sha256(pin).hexdigest()[:16]
            efforts[secondary] = "high"
        config = root / "state/.config/opencode/opencode.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        with config.open("x") as handle:
            json.dump(opencode.config, handle)
        with installed_server(root) as auth:
            payload = {**auth, "secondary": secondary, "model": PRIMARY_MODEL, "selection": opencode.selection,
                       "hermesPrompt": hermes.prompt, "opencodePrompt": opencode.prompt}
            subprocess.run([root / "runtime/bin/node", HERE / "qualify_installed.mjs"],
                           input=json.dumps(payload).encode(), timeout=240, check=True)
        verify(root, hermes, opencode, efforts, calls)
        if secondary:
            print("PASS separate low/high Hermes sessions and exact body digests on one route")
        print("PASS both POST digests, pinned models, native sessions, generation, measured usage, Git seals and SQL integrity")


if __name__ == "__main__":
    main()
