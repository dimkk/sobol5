#!/usr/bin/env python3
"""Exercise new review predicates on retained installed journals and one-sided changes."""
import argparse
import copy
import gzip
import json
from pathlib import Path
import zipfile

from review_mcp import evaluate, require, sha
from review_mcp_routes import conserved

BASELINE = {
    "branches": "f3f067e534df882d1e3e5670fe779d83537a7e2b3d408dbd7d2227e960b455ad",
    "browser": "388a560cdefb3400dd7fd0a5134d07e51b92fb62ff7445c93b2d3c276db11aa0",
}
ZIP = "d3282458544fe864a86a734161df43c5dc241f4f2c64ccb40902ca5dd9277316"


def evaluate_retained(case, rows):
    if case == "MC-09":
        require(rows and all(row.get("ordinal") == i for i, row in enumerate(rows, 1)),
                "missing or reordered retained observations")
        return conserved(rows, historical=True)
    return evaluate(case, rows, Path(__file__).resolve().parents[1])


def cross_check(read, group):
    raw = read("index.json")
    require(sha(raw) == BASELINE[group], "different reference receiver index")
    index = json.loads(raw)
    changes = {
        "MC-09": [
            (lambda row: row["action"]=="loopback.model-requests-after-recovery", "ordinals", [2,3]),
            (lambda row: row["action"]=="native.runtime-restarted-before-model-response", "producerResponseReleased", True),
            (lambda row: row["action"]=="receiver.read-only-sqlite", "rows", []),
        ],
        "MC-10": [
            (lambda row: row["action"]=="receiver.read-only-sqlite", "rows", [["branch","inherited"]]),
            (lambda row: "error" in row and "MODEL_NOT_ALLOWED" in row["error"]["message"], "error", {"message":"another error"}),
        ],
        "MC-16": [
            (lambda row: row["action"]=="office.live-framed-observation", "document", "replacement-page"),
            (lambda row: row["action"]=="office.live-framed-observation" and row["title"] is None, "visibleSeq", -1),
        ],
        "MC-17": [
            (lambda row: row["action"]=="receiver.physical-model-requests", "after", 999),
            (lambda row: row["action"]=="mcp.directed-notification", "response", {"method":"notifications/resources/updated","params":{}}),
        ],
    }
    for case in (("MC-09","MC-10") if group=="branches" else ("MC-16","MC-17")):
        raw = read(case+".json.gz")
        require(sha(raw) == index["cases"][case]["sha256"], "damaged reference transcript")
        rows=json.loads(gzip.decompress(raw))
        count=evaluate_retained(case, rows)
        if case == "MC-09":
            try:
                evaluate(case, rows, Path(__file__).resolve().parents[1])
            except ValueError:
                pass
            else:
                raise ValueError("the current physical reviewer accepted the retained legacy wallet")
        for choose,key,bad in changes[case]:
            modified=copy.deepcopy(rows)
            next(r for r in modified if choose(r))[key]=bad
            try:
                evaluate_retained(case, modified)
            except ValueError:
                continue
            raise ValueError("reviewer accepted a changed "+case+" observation")
        print(case,count,"assertions;",len(changes[case]),"changed journals refused")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("branch_zip",type=Path)
    parser.add_argument("browser_dir",type=Path)
    args=parser.parse_args()
    require(sha(args.branch_zip.read_bytes())==ZIP,"different retained branch archive")
    with zipfile.ZipFile(args.branch_zip) as retained:
        cross_check(retained.read,"branches")
    cross_check(lambda name:(args.browser_dir/name).read_bytes(),"browser")
