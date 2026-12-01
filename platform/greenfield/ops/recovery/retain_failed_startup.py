"""Preserve the exact stock executable when its isolated, pre-delivery readiness probe exits."""
import argparse
import json
from pathlib import Path
import re
import shutil

from component_stage import NATIVE_OC, outputs, regular_below
from recovery import canonical, digest, require


def retain(demo, evidence, output, source):
    require(re.fullmatch(r"[0-9a-f]{40}", source) is not None, "expected the tested source commit")
    parts = (evidence / "health-status").read_text(encoding="ascii").split()
    require(len(parts) == 3 and parts[0] in {"Unclassified", "ServeError", "PlatformError", "SQLiteError", "TypeError", "Error"}
            and parts[1] in {"UNCLASSIFIED", "EMPTY_STDERR", "LISTEN_FAILED", "ENOTDIR", "ENOENT", "EACCES", "EPERM",
                             "EROFS", "EADDRINUSE", "EADDRNOTAVAIL", "ENOSPC", "ENOMEM", "EPIPE", "EMFILE",
                             "SQLITE_BUSY", "SQLITE_CANTOPEN", "SQLITE_TABLE_EXISTS"}
            and re.fullmatch(r"-?\d{1,3}", parts[2]), "missing bounded exit observation")
    raw = (evidence / "runtime.json").read_bytes()
    manifest = json.loads(raw)
    expected = outputs({"build-output.sha256": demo/"build-inventory/build-output.sha256"})[NATIVE_OC]
    require(manifest["closure"]["files"].get("components/" + NATIVE_OC) == [expected, True],
            "the built stock executable differs from the assembled generation")
    executable = regular_below(demo / "source", NATIVE_OC)
    require(digest(executable) == expected, "the stock executable differs from tested build inputs")
    output.mkdir()
    destination = output / "opencode"
    shutil.copyfile(executable, destination)
    require(digest(destination) == expected, "copied executable differs")
    (output / "runtime.json").write_bytes(raw)
    (output / "startup.json").write_bytes(canonical({
        "format": "sobol.unqualified-native-startup.v1", "source": source, "phase": "pre-delivery-offline-health",
        "releaseSubject": None, "decision": "hold", "generation": digest(output / "runtime.json"), "opencodeSha256": expected,
        "errorType": parts[0], "reason": parts[1], "childStatus": int(parts[2]),
    }))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("demo", "evidence", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("source")
    args = parser.parse_args()
    retain(args.demo, args.evidence, args.output, args.source)
