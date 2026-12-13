"""Start a private loopback T3 and OpenCode V2 for an installed generation."""
import base64
import contextlib
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import stat
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

from component_stage import T3
from recovery import canonical, require, retain, restore


START_FILES = ("runtime_switch.py", "runtime_generation.py", "runtime_health.py", "component_stage.py", "recovery.py")
FEEDBACK_MODES = ("OFF", "FLAG_ONLY", "ACTIVE")
START_FRAME = re.compile(r"^SOBOL_START_FRAME ((?:" + "|".join(map(re.escape, START_FILES)) + r"):[1-9][0-9]{0,4})$", re.MULTILINE)


def report_start_frames(error):
    if os.environ.get("SOBOL_RUNTIME_START_DIAGNOSTICS") != "1":
        return
    source = Path(__file__).resolve().parent
    for frame, line in traceback.walk_tb(error.__traceback__):
        location = Path(frame.f_code.co_filename)
        if location.name in START_FILES and location.resolve().parent == source:
            print(f"SOBOL_START_FRAME {location.name}:{line}", file=sys.stderr, flush=True)


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def verifier_bytes(path):
    """Match the native Office 1–16 distinct Ed25519 SPKI PUBLIC KEY blocks."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        require(stat.S_ISREG(os.fstat(fd).st_mode), "expected a public verifier PEM file")
        raw = stream.read(8193)
    require(0 < len(raw) <= 8192, "invalid verifier key file size")
    pattern = re.compile(rb"-----BEGIN PUBLIC KEY-----\s+([A-Za-z0-9+/=\s]+?)\s+-----END PUBLIC KEY-----")
    blocks = pattern.findall(raw)
    require(1 <= len(blocks) <= 16 and not pattern.sub(b"", raw).strip(), "expected only PUBLIC KEY blocks")
    keys = set()
    for block in blocks:
        encoded = b"".join(block.split())
        der = base64.b64decode(encoded, validate=True)
        # RFC 8410 SubjectPublicKeyInfo with id-Ed25519 and a 32-byte public key.
        require(len(der) == 44 and der.startswith(bytes.fromhex("302a300506032b6570032100"))
                and base64.b64encode(der) == encoded, "expected Ed25519 SPKI public key")
        require(der not in keys, "duplicate verifier public key")
        keys.add(der)
    return raw


def check_hermes_profiles(primary, profiles):
    require(primary.get("model") and isinstance(profiles, list) and 1 <= len(profiles) <= 15,
            "additional Hermes profiles require a primary model and at most 15 distinct alternatives")
    seen = {(primary["model"], primary["effort"])}
    for item in profiles:
        require(isinstance(item, dict) and set(item) == {"model", "effort"} and
                isinstance(item["model"], str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}", item["model"]) and
                item["effort"] in ("none", "low", "medium", "high"), "invalid Hermes model or effort")
        pair = (item["model"], item["effort"])
        require(pair not in seen, "duplicate Hermes profile")
        seen.add(pair)


def managed_hermes(directory):
    """Provision the pinned local ACP launcher. Never import arbitrary provider settings."""
    for path in (directory, directory / "t3-provider.json", directory / "sobol_hermes.py",
                 directory / "release.json", directory / "profile.json"):
        info = path.lstat()
        kind = stat.S_ISDIR if path == directory else stat.S_ISREG
        require(kind(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "expected private, owned Hermes installation")
    release = json.loads((directory / "release.json").read_bytes())
    for key, name in (("shim", "sobol_hermes.py"), ("profile", "profile.json")):
        require(hashlib.sha256((directory / name).read_bytes()).hexdigest() == release[key],
                "managed Hermes install digest mismatch")
    python = directory / ".venv/bin/python"
    require(python.is_file() and os.access(python, os.X_OK), "missing managed Hermes Python")
    model = json.loads((directory / "profile.json").read_bytes())["model"]
    provider = {"driver": "acpRegistry", "displayName": "Hermes Agent",
                "enabled": bool(model),
                "usageAccess": "denied", "config": {"source": "local", "commandPath": str(python),
                "commandArgs": ["-I", "-B", str(directory / "sobol_hermes.py")]}}
    # Keep the pinned local route available while native ACP discovery starts.
    if model:
        provider["config"]["customModels"] = [model]
    data = json.loads((directory / "t3-provider.json").read_bytes())
    require(data == {"providerInstances": {"sobol-hermes": provider}}, "unexpected Hermes provider settings")
    return provider


def hermes_providers(directory):
    primary = managed_hermes(directory)
    providers = {"sobol-hermes": primary}
    release = json.loads((directory / "release.json").read_bytes())
    if "profiles" not in release:
        return providers
    profile = json.loads((directory / "profile.json").read_bytes())
    check_hermes_profiles(profile, release["profiles"])
    for item in release["profiles"]:
        model, effort = item["model"], item["effort"]
        pin = json.dumps([release["profile"], model, effort], separators=(",", ":")).encode()
        instance = "sobol-hermes-" + hashlib.sha256(pin).hexdigest()[:16]
        require(instance not in providers, "ambiguous Hermes profile")
        config = primary["config"]
        providers[instance] = {**primary, "displayName": f"Hermes Agent · {model} · {effort}",
            "config": {**config, "customModels": [model], "commandArgs": [*config["commandArgs"], instance]}}
    return providers


def config(root, state, opencode=None, *, engineering=True):
    state.mkdir(mode=0o700, exist_ok=True)
    require(not state.is_symlink() and state.stat().st_uid == os.getuid() and state.stat().st_mode & 0o077 == 0,
            "service state must be a private owned directory")
    require(not state.resolve().is_relative_to(root.resolve()), "choose service state outside the generation")
    home = state / "t3"
    userdata = home / "userdata"
    userdata.mkdir(mode=0o700, parents=True, exist_ok=True)
    workspace = state / "workspace"
    workspace.mkdir(mode=0o700, exist_ok=True)
    artifacts = state / "artifacts.git"
    if not artifacts.exists():
        artifacts.mkdir(mode=0o700)
        subprocess.run(["git", "init", "--bare", "--quiet", artifacts], check=True)
    require(not artifacts.is_symlink() and artifacts.is_dir() and artifacts.stat().st_uid == os.getuid() and
            artifacts.stat().st_mode & 0o077 == 0 and (artifacts / "HEAD").is_file(), "invalid engineering Git store")
    manifests = state / "manifests"
    manifests.mkdir(mode=0o700, exist_ok=True)
    require(not manifests.is_symlink() and manifests.is_dir() and manifests.stat().st_uid == os.getuid()
            and manifests.stat().st_mode & 0o077 == 0, "invalid private manifest store")
    settings = userdata / "settings.json"
    bundled = root / "bin/opencode"
    if engineering and (root / "bin/opencode-fixture").is_file():
        bundled = root / "bin/opencode-fixture"
    providers = {"opencode": {"driver":"opencode", "enabled":True, "config":{"binaryPath":str(opencode or bundled)}}}
    hermes = state.resolve() / "hermes"
    if not engineering and os.path.lexists(hermes):
        providers.update(hermes_providers(hermes))
    body = canonical({"providerInstances": providers})
    try:
        fd = os.open(settings, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    except FileExistsError:
        # Product settings belong to the native T3 settings service. Preserve its
        # provider instances and credential references across service restarts.
        info = settings.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid(), "invalid native T3 settings")
        if engineering:
            require(settings.read_bytes() == body, "existing T3 settings differ; use an isolated engineering state")
    else:
        with os.fdopen(fd,"wb") as out:
            out.write(body)
    env = {
        "HOME":str(state), "PATH":str(root / "bin")+os.pathsep+(os.defpath if engineering else os.environ.get("PATH", os.defpath)),
        "XDG_CONFIG_HOME":str(state / ".config"), "XDG_DATA_HOME":str(state / ".local/share"),
        "XDG_CACHE_HOME":str(state / ".cache"), "XDG_STATE_HOME":str(state / ".local/state"),
        "SOBOL_OFFICE_PORTABLE": str(root / "tools/portable.py"), "SOBOL_OFFICE_MANIFEST_DIR": str(manifests),
        "SOBOL_ORG_GIT_DIR":str(artifacts), "LANG":"C.UTF-8", "CI":"1", "T3CODE_HOME":str(home), "NO_PROXY":"127.0.0.1,localhost",
    }
    if not engineering:
        env["SOBOL_PACER_POLICY"] = str(state / "pacer.json")
    if "sobol-hermes" in providers:
        env["SOBOL_HERMES_ROOT"] = str(hermes)
        env["SOBOL_HERMES_RELEASE_SHA256"] = hashlib.sha256((hermes / "release.json").read_bytes()).hexdigest()
    worker_cli = root / "worker/worker.py"
    if worker_cli.is_file():
        env["SOBOL_WORKER_CLI"] = str(worker_cli.resolve(strict=True))
        env["SOBOL_WORKER_ACCOUNT_STORE"] = "1"
        runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
        if runtime_dir.is_absolute() and not runtime_dir.is_symlink() and runtime_dir.is_dir():
            permissions = runtime_dir.stat()
            require(permissions.st_uid == os.getuid() and not permissions.st_mode & 0o077,
                    "worker runtime directory must be owned and private")
            env["XDG_RUNTIME_DIR"] = str(runtime_dir)
    if engineering:
        env.update({
            "OPENCODE_DISABLE_MODELS_FETCH":"1", "OPENCODE_DISABLE_AUTOUPDATE":"1", "OPENCODE_DISABLE_FFF":"1",
            "OPENCODE_CONFIG_CONTENT":json.dumps({"automations":False,"share":"disabled","update":"disable",
                "policies":[{"action":"provider.use","resource":"*","effect":"deny"}]}),
        })
    return home, workspace, env


def t3_args(root, home, project, listen):
    return [str(root / "bin/node"), str(root / "components" / T3), "serve", "--host", "127.0.0.1",
            "--port", str(listen), "--base-dir", str(home), "--no-browser", "--log-level", "warn", str(project)]


def serve(root, state, listen, opencode=None, bootstrap_fd=None, *, open_browser=False, feedback="FLAG_ONLY",
          verifier_sha256=None):
    require(feedback in FEEDBACK_MODES, "invalid feedback mode")
    home, project, env = config(root, state, opencode, engineering=False)
    env["SOBOL_FEEDBACK"] = feedback
    if verifier_sha256 is not None:
        verifier = root / "verifier.pem"
        require(hashlib.sha256(verifier_bytes(verifier)).hexdigest() == verifier_sha256,
                "installed verifier pin mismatch")
        env["SOBOL_VERIFIER_PUBLIC_KEY"] = str(verifier.resolve(strict=True))
    argv = t3_args(root, home, project, listen)
    if open_browser and bootstrap_fd is None:
        # T3's native browser startup owns device pairing. Do not copy its one-use
        # pairing URL to a redirected output stream or a service log.
        argv[2] = "start"
        argv.remove("--no-browser")
        for name in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"):
            if name in os.environ:
                env[name] = os.environ[name]
    if open_browser and not sys.stdout.isatty():
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    if bootstrap_fd is not None:
        require(bootstrap_fd > 2, "invalid bootstrap descriptor")
        os.set_inheritable(bootstrap_fd, True)
        argv[-1:-1] = ["--bootstrap-fd", str(bootstrap_fd)]
    os.chdir(project)
    if os.environ.get("SOBOL_RUNTIME_START_DIAGNOSTICS") == "1":
        print("SOBOL_START_EXEC_NODE", file=sys.stderr, flush=True)
    os.execve(argv[0], argv, env)


def stop(process):
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(8)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def native_startup_failure(diagnostic):
    # Effect can wrap the SQLite cause and include the entire failing query.
    # Return only the fixed cause, never a table name or the SQL.
    if re.search(r"\bSQLiteError: database is locked(?=[)\s]|$)", diagnostic):
        return "SQLiteError", "SQLITE_BUSY"
    if re.search(r'\bSQLiteError: table [`"]?[a-zA-Z_][a-zA-Z_0-9]{0,127}[`"]? already exists(?=[)\s]|$)', diagnostic):
        return "SQLiteError", "SQLITE_TABLE_EXISTS"
    kind = re.search(r"^(ServeError|PlatformError|SQLiteError|TypeError|Error):(?:\s|$)", diagnostic, re.MULTILINE)
    if re.search(r"Failed to start server\. Is port [0-9]{1,5} in use\?", diagnostic):
        reason = "LISTEN_FAILED"
    else:
        code = re.search(r"\b(ENOTDIR|ENOENT|EACCES|EPERM|EROFS|EADDRINUSE|EADDRNOTAVAIL|ENOSPC|ENOMEM|EPIPE|EMFILE|SQLITE_BUSY|SQLITE_CANTOPEN)\b", diagnostic)
        reason = "UNCLASSIFIED" if diagnostic.strip() else "EMPTY_STDERR"
        if code:
            reason = code.group(1)
    return kind.group(1) if kind else "Unclassified", reason


def read_when_ready(proc, request, log, *, replayable=False):
    # A TCP reset or incomplete reply can occur after the server commits.
    # Only a read or a command bound to a stable idempotency key may be retried.
    replayable = replayable or request.get_method() in {"GET", "HEAD"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(180):
        status = proc.poll()
        if status is not None:
            log.seek(0, os.SEEK_END)
            log.seek(max(0, log.tell() - 65536))
            # Only report known system codes and Node's bounded module name.
            # Native logs may contain temporary credentials or application data.
            diagnostic = log.read(65536).decode(errors="replace")
            codes = sorted(set(re.findall(r"\b(?:EACCES|EPERM|EADDRINUSE|ENOSPC|ENOMEM|EPIPE|EMFILE|SQLITE_BUSY|SQLITE_CANTOPEN)\b", diagnostic)))
            missing = re.search(r"Cannot find (?:module|package) ['\"]([@\w./-]{1,160})['\"]", diagnostic)
            program = Path(proc.args[0]).name
            outcome = f"signal {-status}" if status < 0 else f"exit {status}"
            details = [outcome, *codes]
            if program == "opencode":
                kind, reason = native_startup_failure(diagnostic)
                details.append(kind)
                if reason not in codes:
                    details.append(reason)
                if os.environ.get("SOBOL_RECEIVER_HEALTH_REPORT") == "1":
                    # The receiver opens a dedicated descriptor for this parent.
                    # Only fixed public labels and the child's status leave the probe.
                    with contextlib.suppress(OSError):
                        os.write(3, f"{kind} {reason} {status}\n".encode("ascii"))
            if "worker runtime directory must be owned and private" in diagnostic:
                details.append("invalid worker runtime directory owner or mode")
            if os.environ.get("SOBOL_RUNTIME_START_DIAGNOSTICS") == "1":
                if "SOBOL_START_EXEC_NODE" in diagnostic.splitlines():
                    details.append("reached packaged Node exec")
                details.extend(START_FRAME.findall(diagnostic)[-6:])
            if missing and program != "opencode":
                details.append("missing " + missing.group(1))
            raise RuntimeError(f"{program} exited during health probe ({', '.join(details)})")
        try:
            with opener.open(request, timeout=3) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code != 503:
                raise
            if not replayable:
                try:
                    starting = json.loads(exc.read(4096)).get("status") == "starting"
                except (ValueError, AttributeError):
                    starting = False
                if not starting:
                    raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            cause = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            refused = isinstance(cause, OSError) and cause.errno == errno.ECONNREFUSED
            transient = isinstance(cause, (ConnectionResetError, ConnectionAbortedError, TimeoutError))
            if not refused and not (replayable and transient):
                if isinstance(cause, (ConnectionResetError, ConnectionAbortedError)):
                    raise cause
                raise
        time.sleep(0.25)
    raise TimeoutError("installed service did not become ready")


def check_owner_tools(directory, server, bearer, state):
    directory = directory.resolve(strict=True)
    def command(script, arguments, body=None):
        with tempfile.TemporaryFile() as secret:
            secret.write(bearer.encode())
            secret.seek(0)
            access = ["--server", server, "--token-fd", str(secret.fileno())]
            argv = access + arguments if script == "control.py" else arguments + access
            result = subprocess.run([sys.executable, "-B", directory / script, *argv],
                input=canonical(body) if body is not None else None, stdout=subprocess.PIPE,
                pass_fds=(secret.fileno(),), check=True, timeout=35)
            return json.loads(result.stdout)

    def org(*args, body=None):
        return command("control.py",list(args),body)
    source = "delivered-history"
    org("init", source)
    for rev, (key,kind,parent) in enumerate((("advisor","matryoshka",None),("order","order","advisor"))):
        org("put",source,"--expected",str(rev),"--request","install-"+key,
            body={"key":key,"kind":kind,"parent":parent})
    prior = org("view",source,"--at","1")
    require(prior==org("replay",source,"--at","1") and len(prior["entities"])==1, "owner historical replay differs")
    point = org("checkpoint",source,"--root","advisor","--scope","subtree","--expected","2",
                "--request","install-seal")["checkpoint"]
    org("fork","delivered-child",point,"--request","install-fork")
    org("put","delivered-child","--expected","0","--request","new-strategy",
        body={"key":"strategy","kind":"decision","parent":"advisor","state":"recorded"})
    delta = org("compare","delivered-child",source)
    require("strategy" in delta["removed"] or "strategy" in delta["added"],"owner comparison omitted child strategy")
    require(org("view",source)["at"]==2 and org("view","delivered-child")["at"]==1, "source or fork isolation failed")
    bundle = state/"delivered-checkpoint.sobol"
    repo = state/"artifacts.git"
    send = command("portable.py",["save",point,repo,bundle])
    restore_args = ["restore",bundle,send["bundleSha256"],repo,"delivered-restore","install-restore"]
    first = command("portable.py",restore_args)
    require(first == command("portable.py",restore_args) and len(org("view","delivered-restore")["entities"])==2,
            "owner restore retry changed the branch")
    return {"historicalRevision":1,"sourceRevision":2,"forkRevision":1,"point":point,
            "bundleSha256":send["bundleSha256"],"restoreRetryMatched":True}


def drill(root, owner_tools=None):
    # A whole fresh disposable home can be retried after an uncertain socket
    # close. No live service, receipt or database survives from that attempt.
    try:
        return _fresh_drill(root, owner_tools)
    except (ConnectionResetError, ConnectionAbortedError):
        result = _fresh_drill(root, owner_tools)
        result["freshRetriesAfterSocketClose"] = 1
        return result


def check_office_assets(root, listen):
    """Read the frozen web entry, Office and scene bytes from the installed T3."""
    prefix = Path(T3).parent / "client"
    client = root / "components" / prefix
    manifest = json.loads((client / ".vite/manifest.json").read_bytes())
    require("index.html" in manifest, "Vite web entry is missing")
    seen, pending = set(), ["index.html"]
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        require(key in manifest, "asset manifest points to a missing chunk")
        entry = manifest[key]
        pending.extend(entry.get("imports", []))
        pending.extend(entry.get("dynamicImports", []))

    chunks = ["index.html", "src/office/OfficePage.tsx", "src/office/Space.tsx"]
    outputs = json.loads((root / "components/subject.json").read_bytes())["qualifiedOutputs"]
    routes = {"/office": "index.html"}
    for key in chunks:
        require(key in seen, f"web entry cannot reach {key}")
        entry = manifest[key]
        if key != "index.html":
            require(entry.get("isDynamicEntry"), f"{key} is missing its lazy bundle")
        for name in [entry["file"], *entry.get("css", []), *entry.get("assets", [])]:
            require((prefix / name).as_posix() in outputs, "web asset is outside the tested inventory")
            routes["/" + urllib.parse.quote(name)] = name

    # Redirects and Vite's successful SPA fallback can both hide a missing asset.
    class DirectOnly(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), DirectOnly())
    received = {}
    for route, name in routes.items():
        request = urllib.request.Request(f"http://127.0.0.1:{listen}{route}",
                                         headers={"Accept-Encoding": "identity"})
        with opener.open(request, timeout=15) as response:
            require(response.status == 200, "installed T3 did not serve the Office resources")
            fingerprint = hashlib.sha256()
            for block in iter(lambda: response.read(65536), b""):
                fingerprint.update(block)
        actual = fingerprint.hexdigest()
        require(actual == outputs[(prefix / name).as_posix()], f"served bytes differ for {name}")
        received[route] = actual
    return received


def standalone_probe_env(env, password):
    # The extra health process must not open the managed provider's SQLite/WAL.
    return {**env, "OPENCODE_PASSWORD": password, "OPENCODE_DB": "standalone-health.sqlite"}


def _fresh_drill(root, owner_tools=None):
    with tempfile.TemporaryDirectory(prefix="sobol-installed-health-") as tmp, contextlib.ExitStack() as stack:
        state = Path(tmp)
        home, project, env = config(root, state)
        t3port, ocport = port(), port()
        while ocport == t3port:
            ocport = port()
        secret = secrets.token_hex(32)
        authfile = stack.enter_context(tempfile.TemporaryFile())
        authfile.write(canonical({"mode":"desktop","host":"127.0.0.1","port":t3port,
                     "t3Home":str(home),"noBrowser":True,"tailscaleServeEnabled":False,"tailscaleServePort":443,
                     "shellEnvironmentPrepared":True,"desktopBootstrapToken":secret}))
        authfile.seek(0)
        t3log = stack.enter_context(tempfile.TemporaryFile())
        argv = t3_args(root, home, project, t3port)
        argv[-1:-1] = ["--bootstrap-fd", str(authfile.fileno())]
        t3 = subprocess.Popen(argv, cwd=project, env=env, stdout=t3log, stderr=t3log, start_new_session=True,
                              pass_fds=(authfile.fileno(),))
        stack.callback(stop,t3)
        form = urllib.parse.urlencode({"grant_type":"urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token_type":"urn:t3:params:oauth:token-type:environment-bootstrap",
                "requested_token_type":"urn:ietf:params:oauth:token-type:access_token","subject_token":secret}).encode()
        answer = read_when_ready(t3, urllib.request.Request(f"http://127.0.0.1:{t3port}/oauth/token", data=form), t3log)
        require(bool(answer.get("access_token")), "T3 authentication health check failed")
        oclog = stack.enter_context(tempfile.TemporaryFile())
        password = secrets.token_hex(32)
        # T3 starts its configured provider on this same home. The independent
        # stock server probes its own on-disk database, including cold migrations.
        probe_env = standalone_probe_env(env, password)
        oc = subprocess.Popen([root / "bin/opencode", "serve", "--hostname=127.0.0.1", f"--port={ocport}"],
                              cwd=project,env=probe_env,stdout=oclog,stderr=oclog,start_new_session=True)
        stack.callback(stop,oc)
        request = urllib.request.Request(f"http://127.0.0.1:{ocport}/api/info",headers={
                "Authorization":"Basic "+base64.b64encode(("opencode:"+password).encode()).decode()})
        info = read_when_ready(oc,request,oclog)
        require(info["version"].removeprefix("opencode v") == "2.4.3" and info["pid"] > 0, "OpenCode V2 health check failed")
        dbfile = home / "userdata/statev2.sqlite"
        with contextlib.closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro",uri=True)) as db:
            required = {"orchestration_events","sobol_bindings","sobol_model_attempts"}
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            require(required <= tables,"installed T3 omitted Sobol tables")
            require(db.execute("SELECT count(*) FROM sobol_model_attempts").fetchone()[0] == 0,"unexpected physical attempts")
        # On the recursive-history build, exercise a real new native fact after
        # retaining the old state. A binary/DB recovery attempt cannot overwrite it.
        retained_fact = None
        if "sobol_org_events" in tables:
            branch = "installed-runtime-health"
            def organization(command):
                call = urllib.request.Request(f"http://127.0.0.1:{t3port}/api/sobol/v1/organization",
                        headers={"Authorization":"Bearer "+answer["access_token"],"Content-Type":"application/json"},
                        data=json.dumps(command).encode())
                safe = command["op"] == "view" or (command["op"] == "put" and
                        isinstance(command.get("request"), str) and type(command.get("expected")) is int)
                return read_when_ready(t3, call, t3log, replayable=safe)
            organization({"op":"init","branch":branch})
            kits = state / "kits"
            old = retain(dbfile, root / "components/evidence/candidate.lock.json", kits)["anchor"]
            written = organization({"op":"put","branch":branch,"request":"offline-install-fact","expected":0,
                         "entity":{"key":"after-backup","kind":"decision","parent":None,"state":"recorded"}})
            try:
                restore(kits/old, old, home / "userdata")
            except ValueError:
                pass
            else:
                raise ValueError("old database snapshot replaced operational state")
            now = organization({"op":"view","branch":branch})
            require(written["at"] == now["at"] == 1 and any(e["key"] == "after-backup" for e in now["entities"]),
                    "new native fact was lost during failed recovery")
            retained_fact = True
        owner = check_owner_tools(owner_tools,f"http://127.0.0.1:{t3port}",answer["access_token"],state) if owner_tools else None
        lock = json.loads((root / "components/evidence/candidate.lock.json").read_bytes())
        web = check_office_assets(root, t3port) if lock["sources"]["t3"].get("workspacePath") else None
        native = None
        if "productProfile" in lock["sources"]["opencode"]:
            from native_inference import verify
            native = verify(root / "bin/opencode")
            claim = json.loads((root / "components/evidence/native-opencode.json").read_bytes())
            require(native["executableSha256"] == claim["executableSha256"], "installed native OpenCode differs from qualified output")
        return {"nativeOpenCodeInference":native, "officeAssetDigests":web, "deliveredOwnerCommands":owner,"t3Authenticated":True,"sobolTables":sorted(required),"openCodeServerInfo":info["version"],
                "newNativeFactRetained":retained_fact,
                "modelAttempts":0,"sourceCheckoutRequired":False}
