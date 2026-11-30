"""Finite journal and generation fence for the disposable installation rehearsal."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile


PROFILE = "synthetic-sobol-cutover/v1"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def durable(root, data):
    with tempfile.NamedTemporaryFile(dir=root, delete=False, prefix=".journal-", mode="w") as f:
        tmp = f.name
        try:
            json.dump(data, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, root / "maintenance.json")
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def install_fixture(root):
    # Production paths are deliberately absent from this adapter.
    root.mkdir(mode=0o700)
    (root / "writer.lock").touch(mode=0o600)
    durable(root, {"profile": PROFILE, "epoch": 0, "active": "legacy", "operations": {}})


@contextlib.contextmanager
def locked(root, exclusive):
    with (root / "writer.lock").open("rb") as guard:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(guard, mode | fcntl.LOCK_NB)
        state = json.loads((root / "maintenance.json").read_bytes())
        if state.get("profile") != PROFILE:
            raise ValueError("unsupported installation")
        yield state


@contextlib.contextmanager
def writer(root, expected_epoch, generation):
    # Held until the actual mutation completes. A stale actor never reaches the write.
    with locked(root, False) as state:
        if (state["epoch"], state["active"]) != (expected_epoch, generation):
            raise ValueError("writer fenced")
        yield


def activate(root, request, decision, verify, fault=None):
    """Apply synthetic consent bound to both sides. Never derive authority from a PASS report."""
    expected = {"kind", "expectedEpoch", "from", "to", "evidenceDigest"}
    if set(decision) != expected or decision["kind"] != "synthetic-fixture-decision" or (decision["from"], decision["to"]) not in {("legacy", "candidate"), ("candidate", "legacy")}:
        raise ValueError("unsupported decision")
    with locked(root, True) as state:
        command = digest(decision)
        prior = state["operations"].get(request)
        if prior and prior["digest"] != command:
            raise ValueError("operation identity conflict")
        if prior and prior["phase"] == "switched":
            return prior
        if (state["epoch"], state["active"]) != (decision["expectedEpoch"], decision["from"]):
            raise ValueError("activation compare-and-swap failed")
        evidence = verify()
        if evidence["verdict"] != "pass" or decision["evidenceDigest"] != digest(evidence):
            raise ValueError("evidence stale or blocked")
        state["operations"][request] = {"digest": command, "phase": "prepared"}
        durable(root, state)
        if fault:
            fault("after_prepare")
        result = {"digest": command, "phase": "switched", "epoch": state["epoch"] + 1,
                  "evidenceDigest": decision["evidenceDigest"]}
        state.update(active=decision["to"], epoch=result["epoch"])
        state["operations"][request] = result
        durable(root, state)
        if fault:
            fault("after_switch")
        return result
