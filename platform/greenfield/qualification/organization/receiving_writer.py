"""Recover an exported synthetic branch through two consecutive compiled T3 owner processes."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

PACKAGE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PACKAGE / "ops/recovery"))
sys.path.insert(0, str(PACKAGE / "ops/organization"))
from runtime_health import port, read_when_ready, stop
import portable


@contextlib.contextmanager
def owner(entry, state, git_repo):
    home = state / "t3"
    project = state / "project"
    userdata = home / "userdata"
    userdata.mkdir(mode=0o700, parents=True, exist_ok=True)
    project.mkdir(mode=0o700, exist_ok=True)
    (userdata / "settings.json").write_text(json.dumps({
        "providerInstances": {"opencode": {"driver": "opencode", "enabled": False, "config": {}}}
    }))
    listen = port()
    origin = f"http://127.0.0.1:{listen}"
    secret = secrets.token_hex(32)
    env = {"HOME": str(state), "T3CODE_HOME": str(home), "PATH": os.environ["PATH"],
           "LANG": "C.UTF-8", "CI": "1", "NO_PROXY": "127.0.0.1", "SOBOL_ORG_GIT_DIR": str(git_repo),
           "OPENCODE_DISABLE_MODELS_FETCH": "1", "OPENCODE_DISABLE_AUTOUPDATE": "1"}
    node = shutil.which("node")
    with tempfile.TemporaryFile() as boot, tempfile.TemporaryFile() as log, tempfile.TemporaryFile() as token:
        boot.write(json.dumps({"mode":"desktop", "host":"127.0.0.1", "port":listen,
            "t3Home":str(home), "noBrowser":True, "tailscaleServeEnabled":False, "tailscaleServePort":443,
            "shellEnvironmentPrepared":True, "desktopBootstrapToken":secret}).encode() + b"\n")
        boot.seek(0)
        cmd = [node, str(entry), "serve", "--host", "127.0.0.1", "--port", str(listen),
               "--base-dir", str(home), "--bootstrap-fd", str(boot.fileno()), "--no-browser",
               "--log-level", "warn", str(project)]
        proc = subprocess.Popen(cmd, cwd=project, env=env, pass_fds=(boot.fileno(),),
                                stdout=log, stderr=log, start_new_session=True)
        try:
            fields = {"grant_type":"urn:ietf:params:oauth:grant-type:token-exchange",
                      "subject_token_type":"urn:t3:params:oauth:token-type:environment-bootstrap",
                      "requested_token_type":"urn:ietf:params:oauth:token-type:access_token", "subject_token":secret}
            req = urllib.request.Request(origin + "/oauth/token", data=urllib.parse.urlencode(fields).encode())
            credential = read_when_ready(proc, req, log)["access_token"]
            token.write(credential.encode("ascii"))
            token.seek(0)
            yield origin, token, proc
        finally:
            if proc.poll() is None:
                stop(proc)


def restore(args, state):
    entry = args.t3 / "apps/server/dist/bin.mjs"
    if not entry.is_file():
        raise ValueError("receiving compiled T3 entry is missing")
    node = shutil.which("node")
    node_version = subprocess.check_output([node, "--version"], text=True).strip()
    if node_version != "v26.13.1":
        raise ValueError("receiving Node differs from the pinned toolchain")
    dbfile = state / "t3/userdata/statev2.sqlite"
    ack = None
    inspection = {"op":"view", "branch":args.branch}
    marker = "receiver-proof"
    for attempt in range(2):
        with owner(entry, state, args.git_repo) as (origin, token, proc):
            args.server, args.token_fd, args.database = origin, token.fileno(), None

            def command(body):
                token.seek(0)
                return portable.native(args, body)

            if attempt == 0:
                try:
                    portable.native(args, inspection, bearer=b"synthetic-invalid-owner")
                except ValueError as error:
                    if str(error) not in {"native T3 route rejected operation (HTTP 401)",
                                          "native T3 route rejected operation (HTTP 403)"}:
                        raise
                else:
                    raise ValueError("unauthenticated receiver request succeeded")
            token.seek(0)
            response = portable.restore_native(args)
            view = command(inspection)
            if attempt == 0:
                ack = response
                initial = view["at"]
                if any(e["key"] == marker for e in view["entities"]):
                    raise ValueError("synthetic receiver marker already exists")
                appended = command({"op":"put", "branch":args.branch, "expected":initial, "request":marker,
                              "entity":{"key":marker, "kind":"decision", "parent":None, "state":"recorded"}})
                if appended["at"] != initial + 1:
                    raise ValueError("receiving writer failed to append its own decision")
                identity = (dbfile.stat().st_dev, dbfile.stat().st_ino)
                # Drop the owner after its committed response. Retry uses a new process/token.
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=15)
            else:
                if ((dbfile.stat().st_dev, dbfile.stat().st_ino) != identity or response != ack or
                    view["at"] != appended["at"] or sum(e["key"] == marker for e in view["entities"]) != 1):
                    raise ValueError("compiled receiving writer lost data or repeated the restore after restart")
                inactive = {"lease":"ungranted", "authority":"ungranted", "budget":"unfunded"}
                authority_states = [e for e in view["entities"] if e["kind"] in inactive]
                if any(e.get("state") != inactive[e["kind"]] for e in authority_states):
                    raise ValueError("restored projection exposes a live inherited lease, authority or budget")
                scoped = command({"op":"view", "branch":args.branch, "root":"work", "scope":"self"})
                with contextlib.closing(sqlite3.connect(dbfile.as_uri() + "?mode=ro", uri=True)) as db:
                    branch_count, = db.execute("SELECT count(*) FROM sobol_org_branches").fetchone()
                    bindings, attempts, tools, grants = db.execute("""SELECT
                       (SELECT count(*) FROM sobol_bindings), (SELECT count(*) FROM sobol_model_attempts),
                       (SELECT count(*) FROM sobol_tool_reservations), (SELECT count(*) FROM sobol_delegation_grants)""").fetchone()
                    if branch_count != 1 or (bindings, attempts, tools, grants) != (0, 0, 0, 0):
                        raise ValueError("receiver contains duplicate branches or imported execution authority")
    return ack, scoped, {"transport":"T3 owner OAuth + HTTP", "node":node_version,
                         "entrySha256":hashlib.sha256(entry.read_bytes()).hexdigest(),
                         "unauthenticatedDenied":True, "restart":"SIGKILL",
                         "restoreAcksIdentical":True, "receiverDecisionSurvived":True,
                         "branches":branch_count, "nativeBindings":bindings,
                         "modelAttempts":attempts, "toolReservations":tools, "delegationGrants":grants,
                         "inertProjectedAuthorityFacts":len(authority_states)}
