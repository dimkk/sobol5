"""Exercise detached comparisons on real browser output and original installed receipts when available."""
import argparse
import copy
import json
import tempfile
from pathlib import Path

from compare_repair_worlds import collect_public, compare, first_difference
from repair_parity_bytes import Originals, browser_outcome, normalized_screenshot, parse, require, sha
from repair_parity_world import owner_operations


def denied(fn):
    try:
        fn()
    except (ValueError, KeyError):
        return
    raise ValueError("altered evidence accepted")


def calibrate(directory, clean):
    controls = []
    original = {}
    for verdict in ("repair", "accepted"):
        files = []
        for suffix in ("1", "2"):
            folder = directory/(verdict+suffix)
            observed = parse((folder/"observed.json").read_bytes())
            actual = (folder/"tally.png").read_bytes()
            normalized = (folder/"tally-normalized.png").read_bytes()
            artifact = clean if verdict == "accepted" else (directory/"defect.mjs").read_bytes()
            browser_outcome(observed,actual,artifact,clean,verdict)
            normalized_screenshot(observed["evidence"],normalized)
            bad = copy.deepcopy(observed)
            bad["evidence"]["afterRestart"][0] += 1
            denied(lambda: browser_outcome(bad,actual,artifact,clean,verdict))
            denied(lambda: browser_outcome(observed,actual[:-9],artifact,clean,verdict))
            denied(lambda: browser_outcome(observed,actual,artifact+b"\n",clean,verdict))
            moved = copy.deepcopy(observed["evidence"])
            moved["clientIds"].reverse()
            denied(lambda: normalized_screenshot(moved,normalized))
            denied(lambda: normalized_screenshot(observed["evidence"],actual))
            controls.extend([verdict+suffix+"/"+k for k in ("restart","truncated-png","artifact","client-identity","normalized-image")])
            files.append({"originalSha256":sha(actual),"normalizedSha256":sha(normalized),
                          "clientIds":observed["evidence"]["clientIds"]})
        require(files[0]["originalSha256"] != files[1]["originalSha256"] and files[0]["clientIds"] != files[1]["clientIds"]
                and files[0]["normalizedSha256"] == files[1]["normalizedSha256"],
                "original independent clients or normalized Chromium rendering differ")
        original[verdict] = files
    require(original["repair"][0]["normalizedSha256"] != original["accepted"][0]["normalizedSha256"],
            "displayed score difference vanished under UUID normalization")
    return {"scope":"external-browser-calibration","samples":original,"rejected":controls}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--browser", type=Path, required=True)
    p.add_argument("--clean", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args=p.parse_args()
    out=calibrate(args.browser,args.clean.read_bytes())
    args.output.write_text(json.dumps(out,indent=2,sort_keys=True)+"\n")
