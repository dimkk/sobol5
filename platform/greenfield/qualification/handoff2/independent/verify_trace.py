import argparse
import hashlib
import json
import subprocess
from pathlib import Path


def load(path):
    return json.loads(path.read_bytes())


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(trace_path, root):
    trace = load(trace_path)
    rev = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    require(trace["sourceSha"] == rev, "wrong inspected candidate")
    tree = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD^{tree}"], text=True).strip()
    require(tree == trace["sourceTree"], "wrong candidate tree")
    for source in (trace["registry"], trace["requirements"]):
        require(digest(root / source["path"]) == source["sha256"], "wrong frozen " + source["path"])
    registry = load(root / trace["registry"]["path"])["testCases"]
    matrix = load(root / trace["requirements"]["path"])["requirements"]
    require(len(registry) == 80 and len(matrix) == 63, "unexpected frozen registry sizes")
    require(len(registry) == len(trace["cases"]), "missing or extra test rows")
    require(len({r["id"] for r in trace["cases"]}) == 80, "duplicate case")
    counts = dict.fromkeys(trace["statusDefinitions"], 0)
    for frozen, row in zip(registry, trace["cases"]):
        for field in ("id", "assertion", "invariants", "executionBoundary"):
            require(frozen[field] == row[field], "frozen case changed: " + row["id"] + "/" + field)
        requirements = [r["requirementId"] for r in matrix if row["id"] in r["tests"]]
        require(requirements == row["requirements"], "invalid requirement links: " + row["id"])
        require(row["finding"] and all(v in trace["references"] for v in row["evidence"]), "invalid evidence row")
        if row["status"] == "observed":
            require(row["evidence"] and all(trace["references"][v]["job"] for v in row["evidence"]), "missing execution record")
        counts[row["status"]] += 1
    require(counts == trace["counts"], "incorrect status aggregation")
    for ref in trace["references"].values():
        if ref["sourceRef"] != rev:
            require(ref["sourceRef"] == trace["controls"]["harnessSha"], "unexpected external source")
            path = trace_path.parent / "business-controls.mjs"
            data = path.read_bytes()
            blob = hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\x00" + data).hexdigest()
        else:
            path = root / ref["path"]
            # Sparse checkout is permitted. Resolve a blob from the candidate tree even if its working file is absent.
            blob = subprocess.check_output(["git", "-C", root, "rev-parse", rev + ":" + ref["path"]], text=True).strip()
        require(blob == ref["gitBlob"], "source blob mismatch: " + str(path))
    base = (root / trace["registry"]["path"]).parent
    for fixture, expected in trace["frozenFixtures"].items():
        require(digest(base / fixture) == expected, "fixture drift: " + fixture)
    print(f"Verified {len(registry)} frozen rows, {len(matrix)} requirements, {len(trace['references'])} source pins and {len(trace['frozenFixtures'])} fixture digests")
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    verify(Path(__file__).with_name("trace.json"), args.candidate.resolve())
