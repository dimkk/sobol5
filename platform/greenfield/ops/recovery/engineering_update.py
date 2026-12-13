"""One retained pair per installation, independent of the qualified H2 selector."""
import contextlib
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile

from recovery import canonical, digest, flush, publish, require
from runtime_generation import fingerprints
from runtime_health import hermes_providers, verifier_bytes

MULTI_PROFILE_PREDECESSORS = frozenset({
    "521c395061892b9fa2ed9e64c83d6f8fe985014034fa21dcfc3106c038c65c65",
    "b81273357e23ad6e7f1bf2df3d231ee36a60f81436cef1c7f39fd7f2d613828f",
    "7a99875f17e431e257ac7c33983c69cc170c4f212d60480600d105b281b9c2fb",
    "f284951b8c34c9dfacad8fa30b173889622f04f6ef94786ea87ae5bdf91b08d6",
    "d454a8bbd4334924ba84c680b7b74616e585ba4aace32d7654848408c333b69f",
})
PREDECESSORS = frozenset({
    "d80baf8127d2aa8e02165692b085e17001ae592a531eb846b494c767c3636cf6",
    "3f387e348781931207de98a678f21892c03d75c69609dcd21b8a96b29208f33b",
    "224e7163fb00b5dc3ffc64832cefea5591cd1243a31484f61846d51497c70d17",
    "0fe9c03516efff5147ebf9df34c73a0253d41ebe670a0064cd37843cbf3a426a",
    *MULTI_PROFILE_PREDECESSORS,
})
# Both Linux binaries were built and tested separately. The reviewed pair
# does not authorize other builds, even if they claim identical source pins.
NATIVE_TRANSITION = (
    "a0a02b5471b325013cd5424e9b1056ad5256633880ce940fca9e7f643223560a",
    "b81b24ed3b5bc6832665a9c754624859c05fa0c172d2a136b7c8165132156681",
)


def launcher(anchor):
    return ('#!/bin/sh\nset -eu\ncd -- "$(dirname -- "$0")"\n'
            f'exec python3 -B runtime/tools/launch.py {anchor} "$@"\n').encode()


def private(path, directory=False):
    info = path.lstat()
    require((stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            and info.st_uid == os.getuid() and not info.st_mode & 0o077, "expected private owned installation")


def idle(state):
    db = state / "t3/userdata/statev2.sqlite"
    if not os.path.lexists(db):
        return
    require(stat.S_ISREG(db.lstat().st_mode), "unexpected database path")
    with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        require(conn.execute("PRAGMA quick_check").fetchall() == [("ok",)], "database check failed")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        require({"orchestration_events", "sobol_bindings"} <= tables, "unexpected database")
        if "orchestration_v2_projection_runs" in tables:
            require(not conn.execute("""SELECT 1 FROM orchestration_v2_projection_runs
                WHERE status IN ('preparing','queued','starting','waiting','running') LIMIT 1""").fetchone(),
                    "finish or cancel active runs before changing the application")
        if "sobol_control_activations" in tables:
            require(not conn.execute("""SELECT 1 FROM sobol_control_activations
                WHERE status IN ('preparing','ready','running') LIMIT 1""").fetchone(),
                    "pause active Office scopes before changing the application")
        if "sobol_control_charges" in tables:
            require(not conn.execute("SELECT 1 FROM sobol_control_charges WHERE settlement IS NULL LIMIT 1").fetchone(),
                    "resolve outstanding usage before changing the application")


def distribution(record, runtime):
    """Remove only the separately checked installation-specific public pins."""
    neutral = dict(record)
    release = neutral.pop("hermes")
    require(release["shim"] == record["hermesFiles"]["sobol_hermes.py"], "wrong Hermes adapter")
    if "verifierSha256" in neutral:
        pem = verifier_bytes(runtime / "verifier.pem")
        key = neutral.pop("verifierSha256")
        closure = dict(record["closure"])
        files = dict(closure["files"])
        require(hashlib.sha256(pem).hexdigest() == key and files.pop("verifier.pem") == [key, False],
                "verifier pin mismatch")
        neutral["closure"] = {**closure, "files": files, "bytes": closure["bytes"] - len(pem)}
    return hashlib.sha256(canonical(neutral)).hexdigest()


def inspect(runtime):
    private(runtime, True)
    manifest = runtime / "runtime.json"
    private(manifest)
    record = json.loads(manifest.read_bytes())
    require(record["schema"] == "sobol.engineering-install/v1" and record["releaseQualified"] is False
            and fingerprints(runtime) == record["closure"], "installed application changed")
    return distribution(record, runtime), digest(manifest), record


def compatible(old, new, previous):
    multi = previous in MULTI_PROFILE_PREDECESSORS
    require(old["sources"]["sources"]["opencode"] == new["sources"]["sources"]["opencode"]
            and old["hermesFiles"]["install.py"] == new["hermesFiles"]["install.py"]
            and old.get("verifierSha256") == new.get("verifierSha256")
            and (old["hermesFiles"] == new["hermesFiles"] if multi else "profiles" not in old["hermes"])
            and {**old["hermes"], "shim": new["hermes"]["shim"]} == new["hermes"],
            "installation profile change is unsupported")
    # The multi-profile predecessors already shipped the reviewed new binary.
    pins = (NATIVE_TRANSITION[1],) * 2 if multi else NATIVE_TRANSITION
    for record, pin in zip((old, new), pins, strict=True):
        require(record.get("nativeOpenCodeSha256") == pin
                and record["closure"]["files"].get("bin/opencode") == [pin, True],
                "unsupported OpenCode executable transition")
    def fixed(record):
        closure = record["closure"]
        def dependency(name):
            return name.split("/", 1)[0] in ("bin", "worker", "modules")
        return ({name: pin for name, pin in closure["files"].items() if dependency(name) and name != "bin/opencode"},
                {name: link for name, link in closure["links"].items() if dependency(name)},
                [name for name in closure["directories"] if dependency(name)])
    require(fixed(old) == fixed(new), "native dependency update needs separate qualification")


def replace_bytes(path, data, mode):
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / "ready"
        staged.write_bytes(data)
        staged.chmod(mode)
        flush(staged)
        os.replace(staged, path)
        flush(path.parent)


def exchange(active, retained):
    # Linux RENAME_EXCHANGE keeps both complete directories or changes neither.
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    require(rename is not None, "Linux renameat2 support is required")
    if rename(-100, os.fsencode(active), -100, os.fsencode(retained), 2):
        raise OSError(ctypes.get_errno(), "cannot exchange application directories")
    flush(active.parent)
    flush(retained.parent)


def change(root, kit, unpack, rollback=False, fault=None):
    private(root, True)
    root = root.resolve(strict=True)
    state, active, backup = root / "state", root / "runtime", root / "retained"
    hermes, command = state / "hermes", root / "sobol"
    private(state, True)
    private(command)
    private(hermes, True)
    fd = os.open(state, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        idle(state)
        target = digest(kit / "distribution.json")
        current, anchor, record = inspect(active)
        require(target not in PREDECESSORS and (current == target or current in PREDECESSORS),
                "unsupported application pair")
        shim, release = hermes / "sobol_hermes.py", hermes / "release.json"
        for path in (shim, release, hermes / "profile.json", hermes / "t3-provider.json"):
            private(path)
        retained = backup / "runtime"
        if not os.path.lexists(backup):
            require(not rollback and current in PREDECESSORS and command.read_bytes() == launcher(anchor),
                    "no compatible predecessor")
            hermes_providers(hermes)
            require(record["hermes"] == json.loads(release.read_bytes()), "Hermes profile changed")
            with tempfile.TemporaryDirectory(dir=root, prefix=".preparing-") as tmp:
                stage = Path(tmp) / "pair"
                stage.mkdir(mode=0o700)
                new = unpack(stage / "runtime")
                require("verifierSha256" not in new and not (stage / "runtime/verifier.pem").exists(),
                        "kit supplied verifier authority")
                if "verifierSha256" in record:
                    replace_bytes(stage / "runtime/verifier.pem", verifier_bytes(active / "verifier.pem"), 0o400)
                    new["verifierSha256"] = record["verifierSha256"]
                new["hermes"] = {**record["hermes"], "shim": new["hermesFiles"]["sobol_hermes.py"]}
                new["closure"] = fingerprints(stage / "runtime")
                compatible(record, new, current)
                # Persist the private copies and then their parent directories.
                # The verified closure lists regular files separately from links.
                for name in new["closure"]["files"]:
                    flush(stage / "runtime" / name)
                for name in reversed(new["closure"]["directories"]):
                    flush(stage / "runtime" / name)
                replace_bytes(stage / "old-shim.py", shim.read_bytes(), 0o400)
                replace_bytes(stage / "runtime/runtime.json", canonical(new), 0o400)
                flush(stage)
                publish(stage, backup)
        private(backup, True)
        other, other_anchor, alternate = inspect(retained)
        previous = other if current == target else current
        require(previous in PREDECESSORS and target in (current, other), "unexpected retained application")
        if current == target:
            compatible(alternate, record, previous)
        else:
            compatible(record, alternate, previous)
        desired = previous if rollback else target
        selected, pin = (record, anchor) if current == desired else (alternate, other_anchor)
        source = backup / "old-shim.py" if rollback else kit / "hermes/sobol_hermes.py"
        require(not source.is_symlink() and digest(source) == selected["hermes"]["shim"]
                and digest(hermes / "profile.json") == selected["hermes"]["profile"], "wrong adapter or profile")
        # A previous interruption can only leave the old launcher pointing at
        # the retained manifest. Finish in the same direction before switching back.
        if command.read_bytes() == launcher(anchor):
            hermes_providers(hermes)
            require(json.loads(release.read_bytes()) == record["hermes"], "active Hermes pin mismatch")
            if current != desired:
                exchange(active, retained)
                if fault:
                    fault("after_exchange")
        else:
            require(current == desired and command.read_bytes() == launcher(other_anchor)
                    and json.loads(release.read_bytes()) in (record["hermes"], alternate["hermes"])
                    and digest(shim) in (record["hermes"]["shim"], alternate["hermes"]["shim"]),
                    "interrupted change: retry the original operation")
        require(digest(active / "runtime.json") == pin, "unexpected active manifest")
        replace_bytes(shim, source.read_bytes(), 0o600)
        replace_bytes(release, canonical(selected["hermes"]), 0o600)
        hermes_providers(hermes)
        if fault:
            fault("before_launcher")
        replace_bytes(command, launcher(pin), 0o500)
        return {"distributionSha256": desired, "runtimeSha256": pin, "releaseQualified": False,
                "launcher": str(command), "activated": False}
    finally:
        os.close(fd)
