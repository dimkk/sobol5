"""Restore the synthetic owner fixture and reconcile two independent signed results."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Barrier
from time import monotonic_ns

import product


HERE = Path(__file__).resolve().parent


def node(t3, db, phase, data=None, env=None):
    payload = product.freeze.canonical(data) if data is not None else None
    completed = subprocess.run(
        ["node", HERE / "native.mjs", phase, t3, db],
        env=env,
        input=payload,
        check=True,
        timeout=120,
        stdout=subprocess.PIPE,
    )
    return json.loads(completed.stdout)


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def agree(t3, db, frozen, verified, state_anchor, verifier_anchor):
    if file_hash(db) != state_anchor:
        raise ValueError("owner database differs from the independently retained producer output")
    public = verified / "verifier-public.pem"
    if file_hash(public) != verifier_anchor:
        raise ValueError("verifier identity differs from the independently retained output")
    env = {**os.environ, "SOBOL_VERIFIER_PUBLIC_KEY": str(public.resolve())}
    return node(t3, db, "agree", {
        "frozen": str(frozen.resolve()),
        "verified": str(verified.resolve()),
        "trust": str(public.resolve()),
    }, env)


def drill(t3):
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        frozen = base / "frozen"
        frozen.mkdir()
        original = base / "producer.sqlite"
        jobs = node(t3, original, "plan")
        ids = {j["key"]: hashlib.sha256(j["key"].encode()).hexdigest() for j in jobs}
        permits = node(t3, original, "claim", ids)
        together = Barrier(2, timeout=10)

        def execute(permit):
            work = base / permit["key"]
            work.mkdir()
            together.wait()
            start = monotonic_ns()
            subprocess.run(["/bin/sh", "-ec", permit["command"]], cwd=work, check=True, timeout=20)
            end = monotonic_ns()
            artifact = product.freeze.freeze_closed(work, frozen / "store")
            record = {key: permit[key] for key in ("key", "id", "width", "worker", "actionDigest", "planDigest")}
            return {**record, "artifact": artifact, "beginNs": start, "endNs": end}

        with ThreadPoolExecutor(max_workers=2) as pool:
            rows = list(pool.map(execute, permits))
        closed = node(t3, original, "fence")
        node(t3, original, "freeze", [
            {**row, "manifest": str(frozen / "store" / (row["artifact"] + ".json"))} for row in rows
        ])
        (frozen / "delivery.json").write_bytes(product.freeze.canonical({
            "format": "sobol.d1.paired-work.v1",
            "image": "offline-reconciliation-fixture",
            "outputs": rows,
            "closed": closed,
        }))
        verified = base / "verified"
        subprocess.run([sys.executable, HERE / "product.py", "verify", frozen, verified],
                       check=True, timeout=120, stdout=subprocess.PIPE)
        receiver = base / "receiver"
        receiver.mkdir()
        copy = receiver / "owner.sqlite"
        with sqlite3.connect(original) as origin, sqlite3.connect(copy) as dest:
            origin.backup(dest)
        result = agree(t3, copy, frozen, verified, file_hash(copy), file_hash(verified / "verifier-public.pem"))
        assert result["selectedDeps"] == 2 and result["units"] == result["returned"] == 2 and result["charged"] == 0
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="action")
    local = sub.add_parser("drill")
    local.add_argument("t3", type=Path)
    final = sub.add_parser("agree")
    for name in ("t3", "database", "frozen", "verified"):
        final.add_argument(name, type=Path)
    final.add_argument("state_sha256")
    final.add_argument("verifier_sha256")
    args = parser.parse_args()
    if args.action == "drill":
        result = drill(args.t3)
    else:
        result = agree(args.t3, args.database, args.frozen, args.verified,
                       args.state_sha256, args.verifier_sha256)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
