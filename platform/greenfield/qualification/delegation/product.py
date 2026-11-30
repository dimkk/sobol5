"""Exercise two real rootless workers and independently verify their frozen levels."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Barrier
from time import monotonic_ns

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[1]
sys.path.insert(0, str(PACKAGE / "acceptance"))
sys.path.insert(0, str(PACKAGE / "worker"))
import freeze
import verify
import worker

JOBS = {"left": (5, "R"), "right": (7, "RRR")}
CRITERIA = json.loads((PACKAGE / "acceptance/fixtures/criteria.json").read_text())


def level_input(width):
    return freeze.sha(f"Generate a closed one-box corridor of width {width}, player at column 2, goal at the last interior cell.".encode())


def invoke(args, data=None, timeout=660):
    return subprocess.run(args, input=data, check=True, capture_output=True, timeout=timeout).stdout


def produce(tree, dest, private):
    dest.mkdir()
    private.mkdir()
    db = private / "statev2.sqlite"

    def native(phase, data=None):
        return json.loads(invoke(["node", str(HERE / "native.mjs"), phase, str(tree), str(db)],
                                 None if data is None else freeze.canonical(data)))

    def worker_command(*args):
        return invoke([sys.executable, str(PACKAGE / "worker/worker.py"), *args]).decode().strip()

    plan = native("plan")
    image = worker_command("prepare")
    refs = {}
    try:
        for order in plan:
            refs[order["key"]] = worker_command("start", order["id"], "1", image)
        if len(set(refs.values())) != 2:
            raise RuntimeError("workers must be distinct")
        permits = native("claim", refs)
        barrier = Barrier(2, timeout=20)

        def execute(p):
            if p["worker"] != refs[p["key"]]:
                raise ValueError("binding and worker disagree")
            barrier.wait()
            begin = monotonic_ns()
            worker_command("exec", p["worker"], p["id"], "1", "--", "/bin/sh", "-ec", p["command"])
            return {"key": p["key"], "id": p["id"], "width": p["width"], "worker": p["worker"],
                    "actionDigest": p["actionDigest"], "planDigest": p["planDigest"], "beginNs": begin, "endNs": monotonic_ns()}

        with ThreadPoolExecutor(max_workers=2) as pool:
            outputs = list(pool.map(execute, permits))
        if max(p["beginNs"] for p in outputs) >= min(p["endNs"] for p in outputs):
            raise RuntimeError("producer process lifetimes did not overlap")
        budgets = native("fence")
        for p in outputs:
            p["artifact"] = freeze.freeze_worker(p["worker"], p["id"], "1", dest / "store")
        native("freeze",[{**p,"manifest":str(dest/"store"/(p["artifact"]+".json"))} for p in outputs])
        with sqlite3.connect(db) as original, sqlite3.connect(private/"replay.sqlite") as copy:
            original.backup(copy)
        result = {"format": "sobol.d1.paired-work.v1", "image": image, "outputs": outputs, "closed": budgets}
        (dest / "delivery.json").write_bytes(freeze.canonical(result))
        print(json.dumps(result))
    finally:
        for order in plan:
            key, oid = order["key"], order["id"]
            if key in refs:
                worker_command("retire", refs[key], oid, "1")
                name, labels = worker.binding(oid, "1")
                for suffix in ("-work", "-state"):
                    vol = name + suffix
                    worker.validate_volume(worker.inspect("volume", vol), vol, labels)
                    worker.engine("volume", "rm", vol)


def evaluate(frozen, dest):
    dest.mkdir()
    delivery = json.loads((frozen / "delivery.json").read_bytes())
    workers = delivery["outputs"]
    if (delivery["format"] != "sobol.d1.paired-work.v1" or len(workers) != 2 or
        {w["key"] for w in workers} != set(JOBS) or
        any(len({w[k] for w in workers}) != 2 for k in ("id", "worker", "actionDigest", "artifact")) or
        max(w["beginNs"] for w in workers) >= min(w["endNs"] for w in workers)):
        raise ValueError("missing distinct overlapping work orders")
    closed = delivery["closed"]
    if len(closed) != 2 or {x["order"] for x in closed} != set(JOBS) or any(
            x["state"] != "closed" or x["spent"] != 0 or x["returned"] != 1 or x["admissible"] for x in closed):
        raise ValueError("grants or unpaid reservations remain")
    with tempfile.TemporaryDirectory() as temp:
        key, public = Path(temp) / "signer.pem", dest / "verifier-public.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(public)], check=True, capture_output=True)
        results = []
        for job in workers:
            width, solution = JOBS[job["key"]]
            binding = {"workOrderId": job["id"], "generation": 1, "artifact": job["artifact"],
                       "input": level_input(width), "plan": freeze.sha(freeze.canonical({"steps":[{
                           "text":f"Generate the corridor of width {width}",
                           "verify":"Freeze the exact bytes and independently solve the level"}]})),
                       "criteria": freeze.sha(freeze.canonical(CRITERIA))}
            if job["planDigest"] != binding["plan"]:
                raise ValueError("independently expected plan differs from native commitment")
            receipt = verify.issue(frozen / "store", binding, CRITERIA, key)
            if verify.check(frozen / "store", binding, CRITERIA, public, receipt) != "accepted":
                raise ValueError("independent solver rejected level")
            entries = verify.load_inputs(frozen / "store", binding, CRITERIA)
            data = base64.b64decode(entries["levels/first.xsb"]["base64"], validate=True)
            lines = data.decode("ascii").splitlines()
            if len(lines) != 3 or any(len(row) != width for row in lines) or receipt["body"]["evidence"][0]["moves"] != solution:
                raise ValueError("wrong deliverable for assigned work order")
            (dest / (job["key"] + ".receipt.json")).write_bytes(freeze.canonical(receipt))
            (dest / (job["key"] + ".xsb")).write_bytes(data)
            results.append({"workOrderId": job["id"], "artifact": job["artifact"], "moves": solution})
        print(json.dumps({"verified": results, "modelRequests": 0, "profile": "deterministic-engineering"}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="phase", required=True)
    p = commands.add_parser("produce")
    for arg in ("t3", "output", "private"):
        p.add_argument(arg, type=Path)
    v = commands.add_parser("verify")
    v.add_argument("frozen", type=Path)
    v.add_argument("out", type=Path)
    a = parser.parse_args()
    if a.phase == "produce":
        produce(a.t3, a.output, a.private)
    else:
        evaluate(a.frozen, a.out)
