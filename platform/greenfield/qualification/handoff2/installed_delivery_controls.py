"""Exercise the installed Linux transport's rejection paths on the delivered bytes."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def different(pin):
    return ("1" if pin[0] == "0" else "0") + pin[1:]


def reject(arguments, expected_error):
    result = subprocess.run([sys.executable, "-I", *arguments], capture_output=True, text=True, timeout=180)
    if result.returncode != 1 or expected_error not in result.stderr:
        raise RuntimeError(f"Missing expected refusal ({expected_error}); exit {result.returncode}: {result.stderr[:300]}")
    return {"exitCode": result.returncode, "reason": expected_error}


def qualify(extractor, archive, runtime, kit, generation):
    if digest(archive) != runtime or digest(kit / "generation/runtime.json") != generation:
        raise ValueError("Independent negative controls need the same delivered runtime and generation")
    if archive.stat().st_size < 2:
        raise ValueError("Cannot exercise a partial delivery on this archive")
    cases = {}
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        destination = work / "installation"
        def refuse_archive(name, data, supplied_pin):
            observed = reject([extractor, "extract", data, supplied_pin, destination],
                              "archive digest differs from independent receipt")
            if destination.exists() or destination.is_symlink():
                raise AssertionError(f"Rejected {name} published an installation")
            cases[name] = {**observed, "inputSha256": digest(data), "inputBytes": data.stat().st_size,
                           "suppliedSha256": supplied_pin, "published": False}

        refuse_archive("wrongRuntimePin", archive, different(runtime))
        altered = work / "altered.tar.gz"
        with archive.open("rb") as src, altered.open("xb") as dst:
            dst.write(bytes([src.read(1)[0] ^ 1]))
            shutil.copyfileobj(src, dst, length=1 << 20)
        refuse_archive("corruptRuntime", altered, runtime)
        with archive.open("rb") as src, altered.open("wb") as dst:
            dst.write(src.read(min(1 << 20, archive.stat().st_size - 1)))
        refuse_archive("partialRuntime", altered, runtime)

        verifier = kit / "platform/greenfield/ops/recovery/verify_toolkit.py"
        supplied = different(generation)
        refused = reject([verifier, kit / "generation", "--expect", supplied], "untrusted runtime manifest")
        cases["wrongManifestPin"] = {**refused, "inputSha256": generation, "suppliedSha256": supplied,
                                      "verifierSha256": digest(verifier)}
    return {"format": "sobol.h2.installed-delivery-controls.v1", "runtimeSha256": runtime,
            "generation": generation, "extractorSha256": digest(extractor),
            "driverSha256": digest(Path(__file__)), "observations": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extractor", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("runtime_sha256")
    parser.add_argument("kit", type=Path)
    parser.add_argument("generation")
    args = parser.parse_args()
    print(json.dumps(qualify(args.extractor, args.archive, args.runtime_sha256, args.kit, args.generation),
                     sort_keys=True))
