"""Two-stage CI qualification; the verifier can run on a separate clean machine."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import freeze
import verify

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
CRITERIA = json.loads((FIXTURES / "criteria.json").read_bytes())
INPUT = freeze.sha(b"Deliver the original small single-box puzzle in levels/first.xsb")
PLAN = freeze.sha(b"Submit a level and independently replay its legal moves")


def binding(artifact, generation):
    return {"workOrderId": "a2-level-qualification", "generation": generation,
            "artifact": artifact, "input": INPUT, "plan": PLAN, "criteria": freeze.sha(freeze.canonical(CRITERIA))}


def produce(dest):
    sys.path.insert(0, str(HERE.parent / "worker"))
    import worker

    tool = [sys.executable, str(HERE.parent / "worker" / "worker.py")]
    def command(*args, data=None):
        result = subprocess.run([*tool, *args], input=data, capture_output=True, timeout=660)
        if result.returncode:
            raise RuntimeError(f"worker {args[0]}: {result.stderr.decode(errors='replace')}")
        return result.stdout.decode().strip()
    image = command("prepare")
    # A unique disposable worker for each candidate. Work-order/epoch
    # admission remains the T3 caller's responsibility in production.
    order = "a2-level-qualification"
    hashes = []
    for generation, fixture in enumerate(("broken.xsb", "repaired.xsb"), 1):
        gen = str(generation)
        ref = command("start", order, gen, image)
        try:
            command("exec", ref, order, gen, "--", "/bin/sh", "-ec",
                    "mkdir -p levels; cat > levels/first.xsb; echo accepted > verdict.json",
                    data=(FIXTURES / fixture).read_bytes())
            digest = freeze.freeze_worker(ref, order, gen, dest / "store")
            hashes.append(digest)
            info = worker.checked_container(ref, order, gen)
            assert not info["State"]["Running"]
        finally:
            command("retire", ref, order, gen)
            name, labels = worker.binding(order, gen)
            for suffix in ("-work", "-state"):
                volume = name + suffix
                worker.validate_volume(worker.inspect("volume", volume), volume, labels)
                worker.engine("volume", "rm", volume)
    (dest / "candidates.json").write_bytes(freeze.canonical(hashes))


def evaluate(dest, out):
    hashes = json.loads((dest / "candidates.json").read_bytes())
    if len(hashes) != 2 or hashes[0] == hashes[1]:
        raise ValueError("two distinct frozen fixtures required")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as private:
        key = Path(private) / "private.pem"
        pub = out / "verifier-public.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)], check=True)
        subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(pub)], check=True)
        for gen, digest in enumerate(hashes, 1):
            t = binding(digest, gen)
            receipt = verify.issue(dest / "store", t, CRITERIA, key)
            expected = ("repair", "accepted")[gen - 1]
            if verify.check(dest / "store", t, CRITERIA, pub, receipt) != expected:
                raise ValueError("fixture result disagrees with independent oracle")
            freeze.publish_once(out / f"generation-{gen}.json", freeze.canonical(receipt))
            print(json.dumps(receipt["body"], ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["produce", "evaluate"])
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if args.stage == "produce":
        args.input.mkdir(parents=True, exist_ok=True)
        produce(args.input)
    elif args.output is not None:
        evaluate(args.input, args.output)
    else:
        parser.error("evaluate requires an output directory")
