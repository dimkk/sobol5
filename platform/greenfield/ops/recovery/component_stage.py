#!/usr/bin/env python3
"""Seal and stage the exact Linux T3 distribution files and OpenCode binary that passed native smoke."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import tempfile

from recovery import canonical, digest, flush, publish, require


SCHEMA = "sobol.qualified-linux-components/v1"
PACKAGE = Path(__file__).resolve().parents[2]
T3 = "t3/apps/server/dist/bin.mjs"
OC = "opencode/packages/cli/dist/cli-linux-x64/bin/opencode"
NATIVE_OC = "opencode-native/cli-linux-x64/bin/opencode"
NATIVE_RECEIPT = "native-opencode.json"
EVIDENCE = {"candidate.lock.json", "worker-image.lock.json", "build-output.sha256", "build-inputs.cdx.json",
            "source-receipt.json", "native-a1.json"}


def source_evidence(demo, package):
    lock = json.loads((package / "candidate.lock.json").read_bytes())
    extra = {NATIVE_RECEIPT: demo / NATIVE_RECEIPT} if "productProfile" in lock["sources"]["opencode"] else {}
    return {**extra, "candidate.lock.json": package / "candidate.lock.json", "worker-image.lock.json": package / "worker/image.lock.json",
            "native-a1.json": demo / "native-a1.json",
            **{key: demo / "build-inventory" / key for key in ("build-output.sha256", "build-inputs.cdx.json", "source-receipt.json")}}


def outputs(evidence):
    files = {}
    for line in evidence["build-output.sha256"].read_text().splitlines():
        match = re.fullmatch(r"([a-f0-9]{64})  ([^\\\x00-\x1f\x7f]+)", line)
        require(match is not None, "unsupported output inventory")
        expected, raw = match.groups()
        path = PurePosixPath(raw)
        require(str(path) == raw and ".." not in path.parts and raw not in files and
                (raw in (OC, NATIVE_OC) or raw.startswith("t3/apps/server/dist/")), "unexpected or duplicate build output path")
        files[raw] = expected
    require({T3, OC} <= files.keys(), "missing compiled entry points")
    return files


def physical_admission_evidence(profile, receipt):
    # Independently reject truncated or empty compiled campaigns at the packaging boundary.
    sizes = {"ordinary":1,"missing":0,"tampered":0,"denied":0,"non200":0,"malformed":0,"mismatch":0,
             "two-steps":2,"second-denied":1,"retry":2,"settle-failed":1}
    observed = receipt.get("physicalAdmission", {})
    cases = observed.get("cases", [])
    names = [case.get("case") for case in cases]
    require(profile["kind"] == "upstream-native-physical-admission" and profile.get("patches")
            and receipt.get("patches") == profile["patches"] and re.fullmatch(r"[a-f0-9]{40}",profile.get("patchedTree",""))
            and receipt.get("productTree") == profile["patchedTree"]
            and observed.get("format") == "sobol.native-physical-admission.v1" and observed.get("status") == "PASS"
            and sorted(names) == sorted([*sizes,"subagent"]), "incomplete native admission campaign or source pins")
    for item in cases:
        name, posts = item["case"], item["posts"]
        require(all(re.fullmatch(r"[a-f0-9]{64}", value) for value in posts) and
                (len(posts) == sizes[name] if name in sizes else bool(posts)), "unexpected native physical send count")
        reserves, settlements = item["reserves"], item["settlements"]
        if name in {"missing","tampered","ordinary"}:
            require(not reserves and not settlements, "unexpected control traffic from native session")
            continue
        require(reserves and len(reserves) == len(set(reserves)) and set(settlements) <= set(reserves),
                "invalid native physical grant identities")
        if name == "two-steps":
            require(len(reserves) == 2 and set(settlements) == set(reserves) and len(set(posts)) == 2,
                    "native tool loop did not reserve and settle two physical requests")
        elif name == "retry":
            require(len(reserves) == 2 and settlements == [reserves[1]], "native retry did not retain its unknown first attempt")
        elif name == "settle-failed":
            require(len(reserves) == 1 and settlements == reserves * 2, "settlement retried a physical request")
        elif name == "second-denied":
            require(len(reserves) >= 2 and settlements == [reserves[0]], "second native reserve was not refused")
        elif name == "subagent":
            require(len(posts) == len(reserves) == len(settlements), "child model usage is incomplete")
        else:
            require(not settlements, "rejected native reserve received a settlement")


def read_evidence(evidence):
    receipts = {key: digest(path) for key, path in evidence.items()}
    def load(key):
        return json.loads(evidence[key].read_bytes())
    lock, src, smoke = load("candidate.lock.json"), load("source-receipt.json"), load("native-a1.json")
    pins = receipts["candidate.lock.json"]
    require(lock["format"] == 1 and src["candidateLockSha256"] == smoke["sources"]["candidateLockSHA256"] == pins,
            "source and native qualification lock mismatch")
    for name in ("t3", "opencode"):
        actual = smoke["sources"][name]
        sealed = src["sources"][name]
        require(actual["commit"] == sealed["commit"] == lock["sources"][name]["commit"] and
                actual["patchedTree"] == sealed["patchedTree"] == lock["sources"][name]["patchedTree"] and
                actual["dependencyLockSHA256"] == sealed["dependencyLockSha256"] == lock["sources"][name]["dependencyLock"]["sha256"],
                "revision or dependency lock differs from the qualified input")
    require(smoke["status"] == "PASS" and smoke["scope"] == "native-a1-retained-worker" and
            smoke["workspaceMarkerCreated"] is False and smoke["fixtureReturnedToolDenial"] is True and
            smoke["browserImageAtModelBoundary"]["sha256"], "expected a successful compiled worker smoke")
    files = outputs(evidence)
    t3, oc = smoke["executables"]["t3"], smoke["executables"]["opencode"]
    require(t3["type"] == "node-bundle" and t3["entrySHA256"] == files[T3] and
            oc["type"] == "compiled-binary" and oc["entrySHA256"] == files[OC],
            "qualified executables disagree with build inventory")
    require(oc["version"] in ("opencode v2.4.3", "2.4.3"), "unexpected qualified OpenCode version")
    product = lock["sources"]["opencode"].get("productProfile")
    if product is None:
        require(NATIVE_OC not in files and NATIVE_RECEIPT not in evidence, "unexpected native OpenCode profile")
    else:
        require(product.get("kind") in {"upstream-native","upstream-native-physical-admission"} and re.fullmatch(r"[a-f0-9]{40}", product.get("tree", "")),
                "invalid native OpenCode product profile")
        native = load(NATIVE_RECEIPT)
        if product["kind"] == "upstream-native-physical-admission":
            physical_admission_evidence(product,native)
        require(native["format"] == "sobol.native-opencode-inference.v1" and native["status"] == "PASS" and
                native["upstreamCommit"] == lock["sources"]["opencode"]["commit"] and native["upstreamTree"] == product["tree"] and
                native["dependencyLockSha256"] == lock["sources"]["opencode"]["dependencyLock"]["sha256"] and
                (product["kind"] != "upstream-native-physical-admission" or native["physicalAdmission"].get("executableSha256") == native["executableSha256"]) and
                native["executableSha256"] == files[NATIVE_OC] and native["physicalRequests"] == 1 and native["replyObserved"] is True and
                native["selection"] == "release-witness-provider/release-witness-model" and re.fullmatch(r"[a-f0-9]{64}",native["requestSha256"]),
                "native product inference evidence disagrees with the qualified input")
    sbom = load("build-inputs.cdx.json")
    require(sbom["bomFormat"] == "CycloneDX" and bool(sbom["components"]), "invalid build-input SBOM")
    worker = load("worker-image.lock.json")["linux"]["x86_64"]
    require(all(re.fullmatch(r"sha256:[0-9a-f]{64}", worker[k]) for k in ("manifest", "imageId")),
            "invalid worker image pin")
    return {"schema": SCHEMA, "platform": "linux-x86_64", "evidence": receipts, "qualifiedOutputs": files,
            "openCodeVersion": oc["version"], "workerImagePin": worker["imageId"]}


def subject(record):
    return hashlib.sha256(canonical(record)).hexdigest()


def regular_below(root, relative):
    path = root / relative
    current = root
    require(not current.is_symlink() and current.is_dir(), "unexpected component root")
    for part in Path(relative).parts[:-1]:
        current = current / part
        require(not current.is_symlink() and current.is_dir(), "unsafe component parent")
    require(stat.S_ISREG(path.lstat().st_mode), "expected a regular component")
    return path


def check(destination, expected, probe=True):
    require(re.fullmatch(r"[0-9a-f]{64}", expected), "invalid component anchor")
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "unsupported component host")
    record = json.loads(regular_below(destination, "subject.json").read_bytes())
    require(subject(record) == expected and record["schema"] == SCHEMA, "subject digest mismatch")
    lock = json.loads(regular_below(destination, "evidence/candidate.lock.json").read_bytes())
    names = EVIDENCE | ({NATIVE_RECEIPT} if "productProfile" in lock["sources"]["opencode"] else set())
    evidence = {key: regular_below(destination, "evidence/" + key) for key in names}
    require(read_evidence(evidence) == record, "subject evidence disagrees")
    required = {"subject.json"} | {"evidence/" + key for key in names}
    for raw, checksum in record["qualifiedOutputs"].items():
        path = regular_below(destination, raw)
        required.add(raw)
        require(digest(path) == checksum, "staged executable or dependency changed")
        st = path.stat()
        require(st.st_nlink == 1 and st.st_uid == os.getuid() and
                stat.S_IMODE(st.st_mode) == (0o500 if raw in (OC, NATIVE_OC) else 0o400), "invalid staged component permissions")
    parents = {str(p) for raw in required for p in PurePosixPath(raw).parents}
    for dirpath, dirs, names in os.walk(destination, followlinks=False):
        directory = Path(dirpath)
        require(str(directory.relative_to(destination)) in parents, "unexpected staged directory")
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
                "component directory must be private")
        require(all(not (directory / d).is_symlink() for d in dirs), "unexpected symlink in staged distribution")
        for name in names:
            p = directory / name
            require(p.relative_to(destination).as_posix() in required, "extra staged file")
            require(p.stat().st_uid == os.getuid() and p.stat().st_nlink == 1 and p.stat().st_mode & 0o222 == 0,
                    "staged file is writable or shared")
    for executable in (OC, NATIVE_OC) if NATIVE_OC in record["qualifiedOutputs"] else (OC,):
        with (destination / executable).open("rb") as exe:
            hdr = exe.read(20)
        require(len(hdr) == 20 and hdr[:6] == b"\x7fELF\x02\x01" and hdr[18:20] == b"\x3e\x00",
                "expected Linux x86-64 ELF")
        if probe:
            # Launch only after the external content anchor and every byte have been checked.
            with tempfile.TemporaryDirectory() as home:
                env = {"PATH": os.defpath, "HOME": home, "XDG_CONFIG_HOME": home, "LANG": "C", "CI": "1"}
                run = subprocess.run([str((destination / executable).absolute()), "--version"], capture_output=True, text=True,
                                     env=env, cwd=home, timeout=20)
                require(run.returncode == 0 and run.stdout.strip() == record["openCodeVersion"],
                        "running OpenCode version differs from the qualified version")
    return {"anchor": expected, "files": len(record["qualifiedOutputs"]), "platform": record["platform"],
            "status": "components-verified", "productionActivated": False}


def stage(demo, package, destination, expected):
    evidence = source_evidence(demo, package)
    record = read_evidence(evidence)
    require(subject(record) == expected, "qualified input changed")
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "unsupported component host")
    require(not destination.absolute().resolve().is_relative_to(demo.resolve()), "stage outside the build tree")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".component-stage-") as tmp:
        root = Path(tmp) / "generation"
        root.mkdir(mode=0o700)
        for key, origin in evidence.items():
            target = root / "evidence" / key
            target.parent.mkdir(exist_ok=True, mode=0o700)
            shutil.copyfile(origin, target)
            target.chmod(0o400)
        for raw, checksum in record["qualifiedOutputs"].items():
            src = regular_below(demo / "source", raw)
            target, current = root / raw, root
            for part in Path(raw).parts[:-1]:
                current /= part
                current.mkdir(exist_ok=True, mode=0o700)
            shutil.copyfile(src, target)
            require(digest(target) == checksum, "compiled bytes differ from inventory")
            target.chmod(0o500 if raw in (OC, NATIVE_OC) else 0o400)
        subject_file = root / "subject.json"
        subject_file.write_bytes(canonical(record))
        subject_file.chmod(0o400)
        check(root, expected)
        for dirpath, _, names in os.walk(root, topdown=False):
            for name in names:
                flush(Path(dirpath) / name)
            flush(Path(dirpath))
        publish(root, destination)
    return check(destination, expected)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    desc = sub.add_parser("describe")
    desc.add_argument("demo", type=Path)
    install = sub.add_parser("stage")
    install.add_argument("demo", type=Path)
    for op in (install, sub.add_parser("check")):
        op.add_argument("destination", type=Path)
        op.add_argument("--expect", required=True, help="independently retained component subject SHA-256")
    args = p.parse_args()
    try:
        if args.action == "describe":
            result = {"anchor": subject(read_evidence(source_evidence(args.demo, PACKAGE)))}
        elif args.action == "stage":
            result = stage(args.demo, PACKAGE, args.destination, args.expect)
        else:
            result = check(args.destination, args.expect)
    except (OSError, TypeError, KeyError, ValueError, subprocess.SubprocessError) as exc:
        p.exit(1, f"Component qualification stopped: {exc}\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
