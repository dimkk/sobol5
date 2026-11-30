#!/usr/bin/env python3
"""Run the pinned native T3 -> OpenCode -> local model path on isolated test data."""
import argparse
import contextlib
import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import urllib.parse
import urllib.request
import urllib.error

from fixture import BUILD_CMD, COMMAND, MARKER, PLAN, LocalModel
import worker_probe

HERE = Path(__file__).resolve().parent
T3_PIN = "c16ad0ce179d46c0ae335e6547e81d1cc3522fda"
OC_PIN = "7badd5f1ff817201dc1f46e6fe59b90d72dea32b"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(value):
    return hashlib.sha256(value.encode()).hexdigest()


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as data:
        for block in iter(lambda: data.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def private_json(path, value):
    with open(path, "x", opener=lambda filename, flags: os.open(filename, flags, 0o600)) as f:
        json.dump(value, f)


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def source_identity(path, entry, prepared):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()
    require(git("rev-parse", "HEAD") == entry["commit"], "unexpected upstream HEAD")
    git("diff-files", "--quiet", "--")
    require(not git("ls-files", "--others", "--exclude-standard"), "unexpected untracked source")
    tree = git("write-tree")
    with tempfile.TemporaryDirectory(prefix="sobol-check-index-") as temp:
        index_env = {**os.environ, "GIT_INDEX_FILE": str(Path(temp) / "index")}
        def index_git(*args):
            return subprocess.check_output(["git", "-C", str(path), *args], env=index_env, text=True).strip()
        index_git("read-tree", entry["commit"])
        for pin in entry["patches"]:
            patch = (HERE.parent / pin["path"]).resolve(strict=True)
            require(patch.is_relative_to((HERE.parent / "patches").resolve())
                    and file_hash(patch) == pin["sha256"], "patch digest mismatch")
            index_git("apply", "--cached", "--whitespace=nowarn", str(patch))
        require(tree == index_git("write-tree") == prepared["patchedTree"],
                "effective tree differs from the locked patches or sealed receipt")
    dep = entry["dependencyLock"]
    require(file_hash(path / dep["path"]) == dep["sha256"], "dependency lock changed")
    return {"commit": entry["commit"], "patchedTree": tree, "dependencyLockSHA256": dep["sha256"]}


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
        reservations = [dict(r) for r in db.execute("""
            SELECT invocation_id, action_digest FROM sobol_tool_reservations WHERE work_order_id=? AND generation=?
        """, (intent["workOrderId"], intent["generation"]))]
        actions = getattr(model, "actions", [("shell", getattr(model,"build_command",BUILD_CMD))] if model.build else [])
        if model.browser_url and not hasattr(model, "actions"):
            actions.append(("browser_screenshot", model.browser_url))
        expected_actions = [sha(json.dumps(action, separators=(",", ":"))) for action in actions]
        require(sorted(r["action_digest"] for r in reservations) == sorted(expected_actions),
                "reservation set differs from approved action")
        attempts = [dict(r) for r in db.execute("""
            SELECT attempt_id,body_digest,state,input_tokens,output_tokens,session_id,model,endpoint
            FROM sobol_model_attempts WHERE work_order_id=? AND generation=? ORDER BY rowid
        """, (intent["workOrderId"], intent["generation"]))]
        require(len(attempts) == len(model.bodies) == model.expected_attempts, "physical/reserved attempt count mismatch")
        require(len({r["attempt_id"] for r in attempts}) == model.expected_attempts, "physical attempt ID was reused")
        require([r["body_digest"] for r in attempts] == model.bodies, "wire/request digest mismatch")
        require(all(r["session_id"] == bound["native_session_id"] and r["endpoint"] == model.url
                    and r["model"] == getattr(model, "model_name", "inert") and r["input_tokens"] == 17 and r["output_tokens"] == 5
                    and r["state"] == "settled" for r in attempts), "physical usage was not settled")
        plan_evidence = {}
        if model.record_plan:
            plans = db.execute("""
                SELECT v.revision,v.expected_revision,v.digest,b.body,e.event_type,r.command_type
                FROM sobol_plan_versions v JOIN sobol_plan_blobs b ON b.digest=v.digest
                JOIN orchestration_command_receipts r ON r.command_id=v.native_command_id
                JOIN orchestration_events e ON e.sequence=r.result_sequence AND e.command_id=r.command_id
                WHERE v.work_order_id=? AND v.generation=?
            """, (intent["workOrderId"],intent["generation"])).fetchall()
            require(model.plan_seen and len(plans) == 1, "missing or duplicated canonical plan")
            row = dict(plans[0])
            require(row["revision"] == 1 and row["expected_revision"] == 0 and row["digest"] == sha(json.dumps(getattr(model, "plan", PLAN), separators=(",", ":")))
                    and json.loads(row["body"]) == getattr(model, "plan", PLAN) and row["event_type"] == "sobol.plan.committed"
                    and row["command_type"] == "sobol.plan.record", "native plan receipt, event or digest mismatch")
            plan_evidence["plan"] = {"expectedRevision": 0, "revision": 1, "digest": row["digest"],
                                    "receiptAndEvent": True, "ackAndCapsuleAtModel": True}
        return {**plan_evidence, "binding": bound, "attempts": attempts, "deniedCommand": COMMAND,
                "reservations": reservations, "fixtureReturnedToolDenial": True,
                "workspaceMarkerCreated": False}


def check(args):
    t3, oc = args.t3.resolve(), args.opencode.resolve()
    lock = HERE.parent / "candidate.lock.json"
    sources = json.loads(lock.read_text())["sources"]
    require(sources["t3"]["commit"] == T3_PIN and sources["opencode"]["commit"] == OC_PIN,
            "fixture source pins differ from the candidate lock")
    require(t3.parent == oc.parent, "pinned checkouts and their source receipt must share a directory")
    sealed = json.loads((t3.parent / "source-receipt.json").read_text())
    require(sealed["candidateLockSha256"] == file_hash(lock), "source receipt lock hash mismatch")
    provenance = {"candidateLockSHA256": file_hash(lock),
                  "t3": source_identity(t3, sources["t3"], sealed["sources"]["t3"]),
                  "opencode": source_identity(oc, sources["opencode"], sealed["sources"]["opencode"])}
    node, bun = shutil.which("node"), shutil.which("bun")
    require(node and bun, "node or bun missing")
    for binpath, version in ((node, "v26.13.1"), (bun, "1.4.4")):
        require(subprocess.check_output([binpath, "--version"], text=True).strip() == version,
                "toolchain version mismatch: " + version)
    repair = None
    if args.delegated_siblings:
        from delegated_siblings import LevelModel, SiblingTrial
        local_model = LevelModel("right")
    elif args.audit_output:
        sys.path.insert(0, str(HERE.parent/"acceptance"/"audit-pilot"/"native"))
        import audit_trial as repair
        local_model = repair.AuditModel(args.audit_output)
    elif args.repair_output:
        sys.path.insert(0, str(HERE.parent / "production-repair"))
        import trial as repair
        if args.local_model_dir:
            from open_weight import LocalInference
            local_model = LocalInference(args.local_model_dir, args.repair_output, oc if args.scoped_line_edit else None, args.local_model)
        else:
            local_model = repair.RepairModel(args.repair_output, completion=args.completion_profile)
    else:
        local_model = LocalModel(record_plan=args.record_plan, build=not args.negative_only,
                                 browser_url=worker_probe.BROWSER_URL if args.observe else None)
    if args.organization_fork:
        import org_branch
        local_model.model_name = "inert-alt"
        local_model.required_context = org_branch.MARK
        local_model.forbidden_context = org_branch.ARCHIVE_ONLY
    with tempfile.TemporaryDirectory(prefix="sobol-native-") as tmp, local_model as model, contextlib.ExitStack() as cleanup:
        control = Path(tmp)
        home, workspace, base = control / "home", control / "project", control / "t3"
        home.mkdir()
        workspace.mkdir()
        (base / "userdata").mkdir(parents=True)
        token = secrets.token_hex(32)
        work = str(uuid.uuid4())
        thread = str(uuid.uuid4())
        graph = None
        graph_scope = None
        siblings = SiblingTrial(control,args.delegated_siblings) if args.delegated_siblings else None
        if args.graph_product:
            from graph_product import Product
            graph = Product(control, base, model.output)
            graph_scope = cleanup.enter_context(contextlib.ExitStack())
            if args.completion_profile:
                model.completion_graph = graph
        scope = repair.prepare(model, work) if repair else worker_probe.retained(work, args.observe)
        binding = cleanup.enter_context(scope) if model.build and not args.organization_fork and not graph and not siblings else None
        worker_id = binding[0] if binding else secrets.token_hex(32)
        intent = {"commandId": str(uuid.uuid4()), "workOrderId": work, "threadId": thread,
                  "providerInstanceId": "opencode", "generation": 1, "workerId": worker_id,
                  "credentialDigest": sha(token), "criteriaDigest": file_hash(repair.PILOT/"criteria.json") if args.audit_output else repair.freeze.sha(repair.freeze.canonical(repair.CRITERIA)) if repair else sha("zero effect when denied"),
                  "artifactDigest": sha("pending graph bootstrap") if graph else model.before if repair else sha(worker_probe.APP) if model.build else sha("local negative-control fixture"), "fixtureUrl": model.url,
                  "maxModelAttempts": model.expected_attempts, "allowedCommands": model.commands if repair else [BUILD_CMD] if model.build else []}
        if args.record_plan:
            intent["planEnabled"] = True
        if args.completion_profile:
            intent["completionEnabled"] = True
        if args.observe:
            intent["browserUrl"] = model.browser_url
        intent_file = control / "work-order.json"
        private_json(intent_file, intent)
        entered = control / "worker-entries.jsonl"
        worker_entry = worker_probe.entry(control, entered)
        port = free_port()
        origin = f"http://127.0.0.1:{port}"
        if args.opencode_bin:
            cli = args.opencode_bin.resolve(strict=True)
            require(os.access(cli, os.X_OK), "packaged OpenCode must be executable")
            oc_kind, oc_entry = "compiled-binary", cli
        else:
            (control / "bin").mkdir()
            cli = control / "bin" / "opencode"
            cli_dir = oc / "packages" / "cli"
            # The release build defines this value from the package version. Source otherwise reports "local".
            cli.write_text("#!/bin/sh\nunset SOBOL_A1_INTENT\nexec " + shlex.quote(bun) + " run --cwd " +
                           shlex.quote(str(cli_dir)) + " --define " + shlex.quote('OPENCODE_VERSION:"2.4.3"') +
                           ' src/index.ts "$@"\n')
            cli.chmod(0o700)
            oc_kind, oc_entry = "bun-source", cli_dir / "src/index.ts"
        private_json(base / "userdata" / "settings.json", {
            "providerInstances": {"opencode": {"driver": "opencode", "enabled": True,
                                              "config": {"binaryPath": str(cli)}}}})
        config = {
            "model": "sobol-fixture/inert", "automations": False, "update": "disable", "share": "disabled",
            "snapshots": False, "agents": {"title": {"disabled": True}, "summary": {"disabled": True}},
            "permissions": [{"action": action, "resource": "*", "effect": "allow"}
                            for action in (["shell", "browser_screenshot"] if args.observe else ["shell"]) + (["recordPlan"] if args.record_plan else [])],
            "policies": [{"action": "provider.use", "resource": "*", "effect": "deny"},
                         {"action": "provider.use", "resource": "sobol-fixture", "effect": "allow"}],
            "providers": {"sobol-fixture": {"name": "Local inert fixture",
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": model.url.removesuffix("/chat/completions"), "apiKey": "inert"},
                "models": {"inert": {"name": "Inert", "modelID": "inert", "variants": [], "package": "@opencode/ai/providers/openai-compatible", "limit": {"context": 128000, "output": 2048},
                                    "capabilities": {"reasoning": {"supported": False}, "tools": True, "input": ["text", "image"], "output": ["text"]}}}}}
        }
        if args.organization_fork:
            model_config = config["providers"]["sobol-fixture"]["models"].pop("inert")
            config["model"] = "sobol-fixture/inert-alt"
            config["providers"]["sobol-fixture"]["models"]["inert-alt"] = {**model_config, "name":"Alternate local fixture", "modelID":"inert-alt"}
        if args.local_model_dir:
            model.configure(config)
        (control / "tmp").mkdir()
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "TMPDIR": str(control / "tmp"),
               "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
               "T3CODE_HOME": str(base), "CI": "1", "LANG": "C.UTF-8", "NO_PROXY": "127.0.0.1,localhost",
               "OPENCODE_DISABLE_MODELS_FETCH": "1", "OPENCODE_DISABLE_AUTOUPDATE": "1",
               "OPENCODE_DISABLE_FFF": "1", "OPENCODE_CONFIG_CONTENT": json.dumps(config),
               "SOBOL_T3_ADMIT_URL": origin + "/api/sobol/v1/admit", "SOBOL_WORKER_TOKEN": token,
               "SOBOL_WORK_ORDER_ID": work, "SOBOL_GENERATION": "1", "SOBOL_A1_INTENT": str(intent_file),
               "SOBOL_WORKER_CLI": str(worker_entry)}
        if args.local_model_dir:
            env["SOBOL_LOCAL_MODEL"] = model.name
            if args.scoped_line_edit: env["SOBOL_SCOPED_LINE_EDIT"] = "1"
            env["SOBOL_LOCAL_MODEL_WITNESS"] = str(control / "inference-wire.jsonl")
        if args.organization_fork:
            git_dir, tree = org_branch.git_source(control)
            (control/"seals").mkdir(mode=0o700)
            env["SOBOL_ORG_SEALS_DIR"] = str(control/"seals")
            env["SOBOL_ORG_GIT_DIR"] = str(git_dir)
            env["SOBOL_ORG_WORKSPACE_RECEIPT"] = str(control / "child.receipt")
        if siblings:
            env["SOBOL_ORG_GIT_DIR"] = str(siblings.repo)
            env["SOBOL_VERIFIER_PUBLIC_KEY"] = str(siblings.public)
        if graph:
            env.update(graph.env())
        if args.record_plan:
            env["SOBOL_PLAN_PROFILE"] = "1"
        if args.completion_profile:
            env["SOBOL_COMPLETION_PROFILE"] = "1"
        subprocess.run(["git", "init", "-q", "-b", "main", str(workspace)], env=env, check=True)
        subprocess.run(["git", "-C", str(workspace), "-c", "user.name=Smoke", "-c", "user.email=smoke@localhost",
                        "commit", "-q", "--allow-empty", "-m", "Isolated fixture"], env=env, check=True)
        (control / "node_modules").symlink_to(t3 / "apps" / "server" / "node_modules", target_is_directory=True)
        shutil.copy(HERE / "rpc.mjs", control / "rpc.mjs")
        t3_entry = t3 / ("apps/server/dist/bin.mjs" if args.t3_bundle else "apps/server/src/bin.ts")
        require(t3_entry.is_file(), "T3 CLI entrypoint missing")
        t3_cli = [node, str(t3_entry)]
        version = subprocess.run([str(cli), "--version"], cwd=control, env=env, text=True, capture_output=True,
                                 timeout=30)
        require(version.returncode == 0, "OpenCode version probe failed: " + safe_error(version.stderr.encode()))
        version = version.stdout.strip()
        require(version in ("2.4.3", "opencode v2.4.3"), "OpenCode package version mismatch")
        if not args.local_model_dir:
            threading.Thread(target=model.serve_forever, daemon=True).start()
        # Supply one private bootstrap credential to the native server; only the server writes the auth DB.
        bootstrap_secret = secrets.token_hex(32)
        bootstrap = cleanup.enter_context(tempfile.TemporaryFile())
        bootstrap.write((json.dumps({"mode": "desktop", "host": "127.0.0.1", "port": port,
            "t3Home": str(base), "noBrowser": True, "tailscaleServeEnabled": False, "tailscaleServePort": 443,
            "shellEnvironmentPrepared": True, "desktopBootstrapToken": bootstrap_secret}) + "\n").encode())
        bootstrap.seek(0)
        with (control / "server.log").open("wb") as log:
            def launch():
                bootstrap.seek(0)
                return subprocess.Popen([*t3_cli, "serve", "--host", "127.0.0.1", "--port", str(port),
                                       "--bootstrap-fd", str(bootstrap.fileno()), "--base-dir", str(base), "--no-browser", "--log-level", "warn", str(workspace)],
                                      cwd=t3, env=env, stdout=log, stderr=log, start_new_session=True, pass_fds=(bootstrap.fileno(),))
            server = launch()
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
                form = urllib.parse.urlencode({
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token_type": "urn:t3:params:oauth:token-type:environment-bootstrap",
                    "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
                    "subject_token": bootstrap_secret,
                }).encode()
                exchange = urllib.request.Request(origin + "/oauth/token", data=form, method="POST")
                for _ in range(120):
                    try:
                        with urllib.request.urlopen(exchange, timeout=5) as response:
                            bearer = json.load(response)["access_token"].encode()
                        break
                    except urllib.error.HTTPError as exc:
                        waiting = exc.code == 503 and json.loads(exc.read()).get("status") == "starting"
                        if not waiting:
                            raise
                        time.sleep(0.5)
                else:
                    raise TimeoutError("T3 did not finish its startup migrations")
                if siblings:
                    siblings.prepare(cleanup,origin,bearer,model,env,cli,base/"userdata"/"settings.json")
                    os.killpg(server.pid,signal.SIGTERM)
                    server.wait(timeout=25)
                    server = launch()
                    for _ in range(180):
                        require(server.poll() is None,"T3 exited while loading delegated orders")
                        try:
                            if siblings.call("view")["branch"] == "physical-studio": break
                        except (OSError,urllib.error.URLError):
                            time.sleep(.5)
                    else:
                        raise TimeoutError("T3 did not reload delegated provider grants")
                    writer = server.pid
                    data = siblings.execute(node,t3,base,env,entered,verify_db)
                    require(server.pid==writer and server.poll() is None,"native writer changed between turns")
                    data["writerPid"] = writer
                    return {"delegation":data,"sources":provenance,"executables":{
                        "t3":{"type":"node-bundle","entrySHA256":file_hash(t3_entry)},
                        "opencode":{"type":"compiled-binary","entrySHA256":file_hash(oc_entry),"version":version}}}
                if graph:
                    work = graph.start(origin, bearer, model.name if args.local_model_dir else "inert")
                    binding = graph_scope.enter_context(repair.prepare(model, work, graph))
                    intent.update(workOrderId=work,workerId=binding[0],artifactDigest=model.before,allowedCommands=model.commands)
                    os.killpg(server.pid, signal.SIGTERM)
                    server.wait(timeout=25)
                    refreshed=control / "bound-organization-intent.json"
                    private_json(refreshed, intent)
                    os.replace(refreshed,intent_file)
                    env["SOBOL_WORK_ORDER_ID"]=work
                    server=launch()
                    for _ in range(180):
                        require(server.poll() is None, "T3 exited while reopening graph product")
                        try:
                            if graph.revision() >= 1: break
                        except (OSError,urllib.error.URLError):
                            time.sleep(.5)
                    else:
                        raise TimeoutError("live product organization did not reopen")
                    graph.watch(model)
                    cleanup.callback(graph.stop_watching)
                if args.organization_fork:
                    from org_home import HomeCase
                    home_case = HomeCase(control, git_dir) if args.organization_parallel else None
                    fork = org_branch.checkpoint(origin, bearer, token, tree, home_case)
                    if args.organization_cpu_model_dir:
                        cpu_source_point = org_branch.request(origin,bearer,{"op":"checkpoint","branch":"alt",
                            "request":"before-real-model-fork","root":"work","scope":"self"})["checkpoint"]
                    binding, check_original, source_binding = org_branch.workers(cleanup, control, git_dir, fork)
                    # Re-open the same T3 database under the fresh owner's private launch grant.
                    # The initial owner session is persisted; the worker has no access to it.
                    os.killpg(server.pid, signal.SIGTERM)
                    server.wait(timeout=25)
                    work = fork["childOrder"]
                    intent.update(workOrderId=work,workerId=binding[0],visibleTranscript=True)
                    replacement = control / "new-work-order.json"
                    private_json(replacement, intent)
                    os.replace(replacement, intent_file)
                    env["SOBOL_WORK_ORDER_ID"] = work
                    if args.organization_parallel:
                        from org_parallel import Pair
                        pair = Pair(cleanup,control,source_binding,binding,intent,model,env,cli,base/"userdata"/"settings.json",home_case)
                    server = launch()
                    for _ in range(180):
                        require(server.poll() is None, "T3 exited while reopening the fork")
                        try:
                            restored = org_branch.request(origin, bearer, {"op":"view","branch":"alt"})
                            if restored["branch"] == "alt": break
                        except (OSError, urllib.error.URLError):
                            time.sleep(0.5)
                    else:
                        raise TimeoutError("T3 did not reopen the fork with its existing owner session")
                snapshot = control / "projection.json"
                if args.organization_parallel:
                    rpc = pair.run(node,control/"rpc.mjs",origin,t3,env,bearer,workspace,intent,snapshot)
                else:
                    rpc = subprocess.run([node, str(control / "rpc.mjs"), origin, str(workspace), thread, str(snapshot), *([model.brief, model.name] if args.local_model_dir else [repair.BRIEF] if repair else [ "SOBOL_A1_FIXTURE: build the restored workspace.", "inert-alt"] if args.organization_fork else [])],
                                         cwd=t3, env=env, input=bearer, capture_output=True, timeout=1000 if args.local_model_dir else 170)
                require(rpc.returncode == 0, "T3 RPC failed (fixture requests received: " +
                        str(len(model.bodies)) + "); " + str(model.last_error or safe_error(rpc.stderr)))
                if args.local_model_dir:
                    # A closed candidate can still fail the independent product check after the
                    # T3 runtime exits. Preserve its physical record until acceptance is published.
                    model.diagnostic(base, control)
                    proof = model.evidence(base, control, intent, json.loads(snapshot.read_text()), binding)
                    proof["sources"] = provenance
                    proof["executables"] = {"t3":{"type":"node-bundle","entrySHA256":file_hash(t3_entry)},
                                             "opencode":{"type":"compiled-binary","entrySHA256":file_hash(oc_entry),"version":version}}
                    if graph_scope: graph_scope.close()
                    return proof
                require(model.denial and not (workspace / MARKER).exists(),
                        "negative-control marker, worker, or tool response failed check")
                proof = verify_db(base, intent, json.loads(snapshot.read_text()), model)
                if args.completion_profile:
                    proof["naturalCompletion"] = model.completion_evidence(base)
                entries = [json.loads(line) for line in entered.read_text().splitlines()] if entered.exists() else []
                expected = [["exec", *binding, "--", "/bin/sh", "-c", BUILD_CMD]] if binding else []
                if repair:
                    expected = [["browser", *binding] if tool == "browser_screenshot" else
                                ["exec", *binding, "--", "/bin/sh", "-c", value] for tool, value in model.actions]
                elif args.observe:
                    expected.append(["browser", *binding])
                if args.organization_parallel:
                    expected = [["exec", *source_binding, "--", "/bin/sh", "-c", pair.source.build_command],
                                ["exec", *binding, "--", "/bin/sh", "-c", model.build_command]]
                    require(sorted(entries) == sorted(expected), "one branch consumed another permit or did not execute")
                else:
                    require(entries == expected, "unexpected worker entry or approved build did not execute")
                proof["workerExecutions"] = len(entries)
                proof["sources"] = provenance
                proof["executables"] = {
                    "t3": {"type": "node-bundle" if args.t3_bundle else "node-source",
                           "entrySHA256": file_hash(t3_entry)},
                    "opencode": {"type": oc_kind, "entrySHA256": file_hash(oc_entry), "version": version},
                }
                if binding and not repair:
                    require(model.build_returned, "approved build did not return through native tool messages")
                    proof["artifact"] = worker_probe.observe(binding, MARKER)
                    proof["approvedCommand"] = BUILD_CMD
                if args.observe:
                    native_images = (control / "mcp-sha256").read_text().splitlines()
                    require(model.image and native_images == [model.image["sha256"]],
                            "physical model PNG differs from the worker MCP result")
                    proof["browserImageAtModelBoundary"] = model.image
                if args.audit_output:
                    proof["audit"] = model.evidence()
                elif repair:
                    require(model.report_seen, "original rejection missing from native turn")
                    worker_probe.cli("exec", *binding, "--", "test", "!", "-e", MARKER)
                    model.proof = proof["repair"] = {"workOrderId": work, "generation": intent["generation"],
                        "signedFailureInNativeRequest": True,
                        "scope": "one scripted loopback response path, real product and browsers",
                        "modelAuthoredRepairProven": False, "operatorInterventionsDuringTurn": 0}
                if args.organization_fork:
                    if args.organization_parallel:
                        proof["reviewedGitHome"] = home_case.physical()
                        proof["parallelNativeTurns"] = pair.evidence(base,model,proof,verify_db)
                        proof["sealedLiveWorkspace"] = org_branch.live_seal(
                            cleanup, control, git_dir, origin, bearer, source_binding, binding)
                        proof["resumedOriginalOrder"] = pair.continue_sealed(node,control/"rpc.mjs",origin,t3,env,bearer,
                            base,git_dir,workspace,intent,model,proof["binding"])
                    else:
                        check_original()
                    proof["nativeVisibleTranscript"] = org_branch.visible_history(origin,bearer,git_dir)
                    if not args.organization_parallel and os.environ.get("SOBOL_OWNER_UI_DEPS"):
                        ui = HERE.parent / "qualification" / "owner-ui" / "run.mjs"
                        receipt = control / "owner-ui.json"
                        browser = os.environ.get("SOBOL_OWNER_UI_BROWSER")
                        cli_args = [node, str(ui), "--t3", str(t3), "--deps", os.environ["SOBOL_OWNER_UI_DEPS"],
                                    "--origin", origin, "--receipt", str(receipt)]
                        if browser:
                            cli_args.extend(["--chromium", browser])
                        subprocess.run(cli_args,input=bearer,check=True,timeout=120)
                        proof["ownerDesktopUI"] = json.loads(receipt.read_text())
                    proof["organizationFork"] = {**fork, "sourceWorkspaceIsolated":True, "contextAtModel":True,
                        "wireModel":model.model_name, "distinctWorkers":True, "freshNativeSession":proof["binding"]["native_session_id"],
                        "externalInference":False}
                if args.organization_cpu_model_dir:
                    import org_local
                    proof["cpuModelFork"] = org_local.check(cleanup,args.organization_cpu_model_dir,fork,cpu_source_point,
                        origin,bearer,control,git_dir,base,env,cli,server,launch,t3,node)
                if graph_scope: graph_scope.close()
                return proof
            except Exception as exc:
                if args.local_model_dir:
                    model.diagnostic(base, control)
                print("T3 startup/runtime diagnostic:", safe_error((control / "server.log").read_bytes()), flush=True)
                raise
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
    text = data.decode(errors="replace")
    # Native errors may carry auth URLs. Keep only a short relevant error line; strip encoded data and credentials.
    for line in text.splitlines():
        for term in ("Cannot find", "Module not found", "Error:", "TypeError:", "ReferenceError:",
                     "ERR_MODULE_NOT_FOUND", "ERR_SQLITE", "SQLITE_BUSY", "EACCES", "ENOENT"):
            if term not in line or len(line) > 1500 or " at " in line:
                continue
            message = line[line.index(term):]
            message = re.sub(r"https?://[^\s)]+", "<url>", message)
            message = re.sub(r"(?i)(bearer |(?:token|secret|password|key)[\w _\-]*[=:]\s*)[^\s,}]+",
                             r"\1<redacted>", message)
            message = re.sub(r"[a-zA-Z0-9_+/=-]{24,}", "<redacted>", message)
            return message[:320]
    return next((m for m in ("T3 run ended with failed", "T3 native turn timed out", "HTTP 401", "HTTP 403",
                            "HTTP 404", "HTTP 500", "ECONNREFUSED", "ERR_DLOPEN_FAILED") if m in text),
                "no classified native error")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--t3", type=Path, required=True)
    parser.add_argument("--opencode", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--t3-bundle", action="store_true", help="execute apps/server/dist/bin.mjs")
    parser.add_argument("--opencode-bin", type=Path, help="execute the supplied compiled OpenCode binary")
    parser.add_argument("--negative-only", action="store_true", help="exercise just denied dispatch without Podman")
    parser.add_argument("--observe", action="store_true", help="verify the browser PNG in the raw model POST")
    parser.add_argument("--record-plan", action="store_true", help="verify the native C plan tool in a physical loopback model turn")
    parser.add_argument("--completion-profile", action="store_true",
                        help="qualify a premature natural stop and one signed repair using the native idle hook")
    parser.add_argument("--graph-product", action="store_true", help="execute a real graph-owned product and retain the signed acceptance through fork and transfer")
    parser.add_argument("--scoped-line-edit", action="store_true", help="use one immutable source/line grant with a model-authored bounded replacement")
    parser.add_argument("--local-model",choices=("qwen3-vl-2b-instruct-q4km","qwen3-vl-4b-instruct-q4km"),
                        default="qwen3-vl-2b-instruct-q4km")
    parser.add_argument("--local-model-dir", type=Path, help="run pinned local open-weight inference with --repair-output")
    parser.add_argument("--repair-output", type=Path,
                        help="run the frozen shared tally repair trial and persist its two exact snapshots in a new directory")
    parser.add_argument("--organization-fork", action="store_true", help="fork an order, materialize its exact workspace in a new worker and run the alternate loopback model")
    parser.add_argument("--organization-cpu-model-dir", type=Path, help="qualify a real locally pinned model in a separate fork")
    parser.add_argument("--organization-parallel", action="store_true", help="exercise concurrent original and child native turns under a single T3 writer")
    parser.add_argument("--delegated-siblings",type=Path,help="qualify two physical native children, their signed levels and parent settlement under one writer")
    parser.add_argument("--audit-output", type=Path, help="produce and repair the synthetic X1 audit pair in a new output directory")
    args = parser.parse_args()
    if args.local_model=="qwen3-vl-4b-instruct-q4km" and not (args.local_model_dir and args.scoped_line_edit and args.repair_output and not args.graph_product):
        parser.error("4B is qualified only for a scoped single-order repair")
    if args.scoped_line_edit and not args.local_model_dir:
        parser.error("--scoped-line-edit requires --local-model-dir")
    if args.completion_profile and (not args.graph_product or args.local_model_dir):
        parser.error("--completion-profile requires the scripted retained graph product")
    if args.graph_product and not args.repair_output:
        parser.error("--graph-product requires --repair-output")
    if args.local_model_dir and not args.repair_output:
        parser.error("--local-model-dir requires --repair-output")
    if args.organization_cpu_model_dir:
        if args.organization_parallel or args.local_model_dir or not args.t3_bundle or not args.opencode_bin:
            parser.error("CPU model fork requires both compiled runtimes and its own profile")
        args.organization_fork = True
    if args.organization_parallel:
        args.organization_fork = True
    if args.organization_fork and (args.negative_only or args.observe or args.record_plan or args.repair_output):
        parser.error("--organization-fork requires a retained worker and its dedicated continuation fixture")
    if args.delegated_siblings:
        if args.audit_output or args.negative_only or args.organization_fork or args.observe or args.repair_output or not args.t3_bundle or not args.opencode_bin:
            parser.error("--delegated-siblings requires both compiled runtimes and its two dedicated workers")
        args.record_plan = True
    if args.audit_output:
        if args.negative_only or args.observe or args.repair_output or args.organization_fork or args.local_model_dir or not args.t3_bundle or not args.opencode_bin:
            parser.error("audit qualification requires one fresh native worker and both compiled runtimes")
        args.record_plan = True
    if args.repair_output:
        if not args.t3_bundle or not args.opencode_bin or args.negative_only:
            parser.error("--repair-output requires both compiled runtimes and a retained worker")
        args.observe = args.record_plan = True
    if args.observe and args.negative_only:
        parser.error("--observe requires the retained worker")
    result = {"schema": 1, "scope": "native-delegated-sibling-turns" if args.delegated_siblings else "native-synthetic-audit-turn" if args.audit_output else "native-open-weight-tally" if args.local_model_dir else "native-organization-parallel" if args.organization_parallel else "native-organization-fork-turn" if args.organization_fork else "native-a2-repair-turn" if args.repair_output else "native-a2-plan-turn" if args.record_plan else "native-a1-negative-control" if args.negative_only else "native-a1-retained-worker", "pins": {"t3": T3_PIN, "opencode": OC_PIN}}
    try:
        result.update(check(args))
        result["status"] = "PASS"
    except (worker_probe.worker.Blocked, RuntimeError, OSError, sqlite3.Error, IndexError, KeyError, ValueError, subprocess.SubprocessError) as e:
        result.update(status="FAIL", reason=str(e))
        if args.local_model_dir and args.repair_output:
            result["incompleteEvidence"] = {name:file_hash(args.repair_output/name)
                for name in ("incomplete.json","incomplete-product.json") if (args.repair_output/name).is_file()}
    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    args.receipt.write_text(json.dumps(result, indent=2) + "\n")
    print(result["status"], result.get("reason", result["scope"]))
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())

