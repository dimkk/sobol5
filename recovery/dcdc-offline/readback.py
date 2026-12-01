"""Verify the independently retained dcdc Linux engineering kit and as-issued dossier."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import zipfile

SOURCE = "dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb"
PRODUCT = "75465ade9c93f90d6b278cc838b7bfe0ff0be37c"
RUN = 46586012995
DRAFT = 464351485
PROFILE = "handoff2-linux-x64"
SUBJECT = "23769b84692de34ec5749617a25ef475cb8ce17e902efb39f7bc4d85a0039e22"
EMPTY = "917d0329fbf8c38b44cabf96905194e110b7bfd7254b578417ea68273c142380"
MANIFEST = "40d81224a6fc53f48a357efa025e3f838be6736bf2f44e798e15e2439783c2e2"
TRUST = "488438fed350ab3abb5326ce63ca2d060da4f2f200077571e5a24af9cda37f02"
ASSESSMENT = "9581fa92c6e51003282f1f105cb9d4cf977d19fcf98398017e2058b01f0fc7fb"
RUNTIME = "74c1d4a70632ea62933eb1dd4516442b953665180a563c19617a6c4aa471ffdf"
GENERATION = "5d0dd830f663b6c0fe655983da7c4711401954a1cbbc8ff941dd89161f6abff5"
EXTRACTOR = "db248f033888639db3ed77d95cf2a578b673747346ac20a2d2b3e6a7622738e6"
OCI = "dcf2214fdf7e33b8c1b002bff7520be5e8f68ad9941bc75cacc6b18b33202ac8"
ASSETS = {
    "runtime": (816048363, 531068403, "51a982339a42c5e3113a3ed43d929c81750c33e0bf28a3b052784b8541974aea"),
    "worker": (816046548, 462953153, "9516a9441be8d04ea8e552dc0962daf6655006c8aac6540f5339fe338ed97f35"),
    "frozen": (816047575, 114151151, "346d34570bd3644b03d130ccae76f15bf3c5872e3b0cc52da6a92fcb2417df09"),
    "assessed": (816070085, 126675780, "336e409ce2dc273bf83d9144e95bd0fee8e640582b16a1c6d736b8dbc18d1c16"),
    "worlds": (816070582, 2416226, "2f491ad4e8c3e41473537413ffee04bfa60000d972e4921792ef8353b11371c3"),
    "install-index": (816049793, 1982, "5ae86285b407dcb47d3d88f0d7292bf476006c9685cd6608e275db0179f30d29"),
    "review-index": (816070669, 1991, "86f2b85156d934c0faf246f183cba75e56c1acbb115441972c19fd007500317f"),
}
WORLDS = {
    "h2-installed-repair-api-1": (15458066316, 417866, "058eb2617108aa245fb2c150a49ee9af2b84707944ee7b8a0d2d5e58d1da2a37"),
    "h2-installed-repair-mcp-1": (15458315934, 417592, "cd0c0b17b9606ef3655d4974aad8da1d3034cf85004bd3d8e67bf4780facf1fb"),
    "h2-installed-repair-office-1": (15458765462, 426557, "efa485591e8255859d46da726d0872e2d44d22726635ad11f95f4c40c4f5a81d"),
    "h2-installed-repair-parity-1": (15458361595, 1153377, "08e1c4d8db9db9d431f5452d9e64cf24a597efe76527a3e325cbf221756088fd"),
}
GRADER = {
    "platform/greenfield/acceptance": "1ef687a248a39c76ef2715593aa9d98d6a98d6bc",
    "platform/greenfield/ops/release": "536eb09975ca876ce82c22a6163ff6edfbbaaef5",
    "platform/greenfield/qualification/handoff2/TEST_CASE_REGISTRY.json": "9446dc0118de4d79a80ec91d1f570a9ce0a49b99",
}


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def file_sha(path):
    with path.open("rb") as stream:
        return digest(stream)


def pinned(path, expected, size=None):
    require(path.is_file() and not path.is_symlink() and (size is None or path.stat().st_size == size)
            and file_sha(path) == expected, "different file: " + path.name)


def checked_asset(stage, key):
    _, size, sha = ASSETS[key]
    path = stage / key
    pinned(path, sha, size)
    return path


def prepare(stage):
    stage.mkdir(mode=0o700)
    endpoint = "repos/dimkk/sobol5/releases"
    metadata = json.loads(subprocess.check_output(["gh", "api", f"{endpoint}/{DRAFT}"]))
    require(metadata["id"] == DRAFT and metadata["draft"] and
            metadata["tag_name"] == "evidence-only-h2-dcdc5e6c-46586012995", "different release")
    for key, (asset_id, size, sha) in ASSETS.items():
        matches = [a for a in metadata["assets"] if a["id"] == asset_id]
        require(len(matches) == 1 and matches[0]["state"] == "uploaded" and matches[0]["size"] == size
                and matches[0]["digest"] == "sha256:" + sha, "different release asset: " + key)
        with (stage/key).open("xb") as out:
            subprocess.run(["gh", "api", "-H", "Accept: application/octet-stream",
                            f"{endpoint}/assets/{asset_id}"], check=True, stdout=out)
        checked_asset(stage, key)
    with (stage/"grader.tar").open("xb") as out:
        subprocess.run(["git", "archive", "--format=tar", SOURCE, "--", *GRADER], check=True, stdout=out)


def zip_member(archive, name, target):
    matches = [item for item in archive.infolist() if item.filename == name]
    require(len(matches) == 1 and not matches[0].is_dir(), "absent or ambiguous ZIP member: " + name)
    with archive.open(matches[0]) as src, target.open("xb") as out:
        shutil.copyfileobj(src, out, 1 << 20)


def install(stage, dest):
    if os.geteuid() == 0:
        raise ValueError("use an ordinary installation account")
    dest.mkdir(mode=0o700)
    runtime_zip, worker_zip = [checked_asset(stage, key) for key in ("runtime", "worker")]
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        tmp = Path(temp)
        with zipfile.ZipFile(runtime_zip) as archive:
            for name in ("extract_kit.py", "sobol-engineering-linux-x64.tar.gz", "delivery.json"):
                zip_member(archive, name, tmp/name)
        with zipfile.ZipFile(worker_zip) as archive:
            zip_member(archive, "worker.oci.tar", dest/"worker.oci.tar")
            zip_member(archive, "oci-delivery.json", tmp/"oci-delivery.json")
        tar = tmp/"sobol-engineering-linux-x64.tar.gz"
        runtime = json.loads((tmp/"delivery.json").read_bytes())
        worker = json.loads((tmp/"oci-delivery.json").read_bytes())
        require(runtime["generation"] == GENERATION and runtime["tarSha256"] == RUNTIME and
                runtime["extractorSha256"] == EXTRACTOR and worker["restore"]["archiveSha256"] == OCI,
                "different original delivery records")
        pinned(tar, RUNTIME, runtime["tarBytes"])
        pinned(tmp/"extract_kit.py", EXTRACTOR)
        pinned(dest/"worker.oci.tar", OCI)
        subprocess.run([sys.executable, "-I", tmp/"extract_kit.py", "extract", tar, RUNTIME, dest/"kit"],
                       stdout=subprocess.DEVNULL, check=True)
        return file_sha(tmp/"delivery.json"), file_sha(tmp/"oci-delivery.json")


def grader(stage, work):
    target = work/"grader"
    target.mkdir()
    with (stage/"grader.tar").open("rb") as src:
        commit = subprocess.check_output(["git", "get-tar-commit-id"], stdin=src, text=True).strip()
    require(commit == SOURCE, "wrong assessor source commit")
    with tarfile.open(stage/"grader.tar", "r:") as archive:
        for member in archive:
            path = Path(member.name)
            require(not path.is_absolute() and ".." not in path.parts and
                    (str(path) in GRADER or any(Path(p) in path.parents for p in GRADER) or
                     (member.isdir() and any(path in Path(p).parents for p in GRADER))), "unexpected grader path")
            out = target/path
            if member.isdir():
                out.mkdir(parents=True, exist_ok=True)
            else:
                require(member.isfile() and member.size <= 16 << 20, "invalid grader member")
                out.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as original, out.open("xb") as dest:
                    shutil.copyfileobj(original, dest)
                out.chmod(0o755 if member.mode & 0o100 else 0o644)

    def oid(path):
        if path.is_file():
            data = path.read_bytes()
            kind = b"blob"
        else:
            entries = []
            for entry in path.iterdir():
                name = os.fsencode(entry.name)
                folder = entry.is_dir()
                mode = b"40000" if folder else (b"100755" if entry.stat().st_mode & 0o100 else b"100644")
                entries.append((name + (b"/" if folder else b""), mode + b" " + name + b"\0" + oid(entry)))
            data = b"".join(row for _, row in sorted(entries))
            kind = b"tree"
        return hashlib.sha1(kind + b" " + str(len(data)).encode() + b"\0" + data).digest()

    for name, expected in GRADER.items():
        require(oid(target/name).hex() == expected, "different assessor Git object: " + name)
    return target/"platform/greenfield/ops/release/assess.py"


def verify_indexes(stage):
    install_index, review = [json.loads(checked_asset(stage, k).read_bytes()) for k in ("install-index", "review-index")]
    for index in (install_index, review):
        require(index["archiveDraftId"] == DRAFT and index["status"] == "HOLD"
                and all(a["sha"] == SOURCE and a["run"] == RUN for a in index["artifacts"]), "mixed inventory origin")
    names = {"engineering-runtime-linux-x64": "runtime", "engineering-worker-oci-linux-x64": "worker",
             "h2-release-subject": "frozen", "h2-release-assessment": "assessed"}
    for normal_name, key in names.items():
        original = install_index if key != "assessed" else review
        matches = [a for a in original["artifacts"] if a["name"] == normal_name]
        require(len(matches) == 1 and (matches[0]["releaseAssetId"], matches[0]["bytes"], matches[0]["zip"])
                == ASSETS[key], "different indexed delivery: " + key)
    require((review["receiptPackAssetId"], review["receiptPackSha256"]) ==
            (ASSETS["worlds"][0], ASSETS["worlds"][2]), "different indexed evidence pack")
    rows = [r for r in review["artifacts"] if "memberInReceiptPack" in r]
    require(len(rows) == len(WORLDS) and {r["name"] for r in rows} == set(WORLDS), "unexpected world inventory")
    with zipfile.ZipFile(checked_asset(stage, "worlds")) as archive:
        require(sorted(archive.namelist()) == sorted(r["memberInReceiptPack"] for r in rows), "different ZIP members")
        for r in rows:
            require((r["id"], r["bytes"], r["zip"]) == WORLDS[r["name"]], "different original world coordinates")
            member = f"{SOURCE[:8]}_{RUN}_{r['id']}_{r['name']}.zip"
            require(member == r["memberInReceiptPack"] and archive.getinfo(member).file_size == r["bytes"],
                    "different indexed world payload")
            with archive.open(member) as original:
                require(digest(original) == r["zip"], "different original ZIP bytes")
    return len(rows)


def open_tar(stage, key, member, work):
    target = work/member
    with zipfile.ZipFile(checked_asset(stage, key)) as archive:
        zip_member(archive, member, target)
    return tarfile.open(target, "r:")


def freeze(stage, work, records):
    with open_tar(stage, "frozen", "h2-release-subject.tar", work) as archive:
        def read(name, sha=None):
            members = [m for m in archive.getmembers() if m.name.removeprefix("./") == name]
            require(len(members) == 1 and members[0].isfile() and members[0].size <= 4 << 20,
                    "invalid frozen member " + name)
            with archive.extractfile(members[0]) as stream:
                raw = stream.read()
            if sha is not None:
                require(hashlib.sha256(raw).hexdigest() == sha, "different frozen object")
            return json.loads(raw)
        require(read("anchors.json") == {"subject": SUBJECT, "manifest": EMPTY, "profile": PROFILE,
                                         "receiptCount": 0}, "unexpected freeze anchors")
        require(read("dossier/manifest.json", EMPTY) == {"format": "sobol.release-dossier/v1",
                "subject": SUBJECT, "receipts": []}, "different empty manifest")
        subject = read("dossier/subject.json", SUBJECT)
        inputs = subject["inputs"]
        require(subject["profile"] == PROFILE and inputs["runtimeClosure"] == GENERATION and
                (inputs["runtimeDelivery"], inputs["workerDelivery"]) == records, "subject delivery mismatch")
        scope = read("dossier/objects/" + inputs["migrationScope"], inputs["migrationScope"])
        require(scope["source"] == SOURCE and scope["productTree"] == PRODUCT and scope["productionActivated"] is False,
                "different source scope")


def assessed(stage, work, program):
    destination = work/"issued"
    destination.mkdir()
    with open_tar(stage, "assessed", "h2-release-assessed.tar", work) as archive:
        for member in archive:
            name = member.name.removeprefix("./")
            if name in ("assessment.json", "engineering-trust.json", "dossier/manifest.json", "dossier/subject.json") or re.fullmatch(
                    r"dossier/(?:objects|receipts)/[0-9a-f]{64}", name):
                require(member.isfile(), "nonregular assessed member")
                path = destination/name
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as original, path.open("xb") as target:
                    shutil.copyfileobj(original, target, 1 << 20)
    trust = destination/"engineering-trust.json"
    dossier = destination/"dossier"
    issued = destination/"assessment.json"
    pinned(trust, TRUST)
    pinned(dossier/"manifest.json", MANIFEST)
    pinned(dossier/"subject.json", SUBJECT)
    pinned(issued, ASSESSMENT)
    def assess(path):
        return subprocess.run([sys.executable, "-B", program, path, "--manifest-sha256", MANIFEST,
                               "--expect-profile", PROFILE, "--trust", trust, "--trust-sha256", TRUST], capture_output=True)
    valid = assess(dossier)
    require(valid.returncode == 1, f"stock assessor returned {valid.returncode}, expected HOLD (1)")
    result = json.loads(valid.stdout)
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    require(raw == issued.read_bytes(), "stock assessment differs from canonical issued bytes")
    counts = Counter(v["outcome"] for v in result["verified"].values())
    invariants = result["invariantCoverage"]
    require(result["decision"] == "hold" and result["activated"] is False and result["required"] == 146
            and result["subject"] == SUBJECT and counts == {"pass": 48, "not_run": 1} and len(result["missing"]) == 97
            and invariants["required"] == 77 and len(invariants["missing"]) == 50, "different qualified scope")
    damaged = work/"damaged"
    shutil.copytree(dossier, damaged, copy_function=os.link)
    receipt = damaged/"receipts"/next(iter(result["verified"].values()))["receipt"]
    original = receipt.read_bytes()
    receipt.unlink()
    receipt.write_bytes(original + b"\n")
    rejected = assess(damaged)
    require(rejected.returncode == 2 and b"dossier digest mismatch" in rejected.stderr, "damage was not rejected by stock assess")
    return {"signatures": sum(counts.values()), "outcomes": dict(counts), "missing": len(result["missing"]),
            "required": result["required"], "invariantsCovered": 27, "invariantsRequired": 77,
            "decision": result["decision"], "activated": result["activated"], "assessExit": 1, "damagedReceiptExit": 2}


def verify(stage, dest):
    try:
        interfaces = [name for _, name in socket.if_nameindex()]
    except PermissionError:
        # Some unprivileged Linux hosts restrict netlink while procfs still
        # reports the interfaces of this process's actual network namespace.
        interfaces = [line.split(":", 1)[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]]
    require(os.geteuid() != 0 and interfaces == ["lo"], "offline verification needs an unprivileged loopback-only namespace")
    worlds = verify_indexes(stage)
    records = install(stage, dest)
    kit = dest/"kit"
    tools = kit/"platform/greenfield/ops/recovery"
    subprocess.run([sys.executable, "-I", tools/"verify_toolkit.py", "generation", "--expect", GENERATION],
                   cwd=kit, stdout=subprocess.DEVNULL, check=True)
    health = json.loads(subprocess.check_output([sys.executable, "-B", tools/"runtime_generation.py", "health",
                         "generation", "--expect", GENERATION, "--owner-tools", kit/"platform/greenfield/ops/organization"], cwd=kit))
    oci = json.loads(subprocess.check_output([sys.executable, "-B", tools/"worker_image.py", "verify",
                     dest/"worker.oci.tar", "--expect", OCI], cwd=kit))
    require(health["anchor"] == GENERATION and health["health"]["t3Authenticated"] is True and
            health["health"]["officeAssetDigests"] and oci["archiveSha256"] == OCI and oci["architecture"] == "amd64",
            "installed health or OCI differs")
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        work = Path(temp)
        freeze(stage, work, records)
        status = assessed(stage, work, grader(stage, work))
    return {"format": "sobol.dcdc-offline-readback.v1", "source": SOURCE, "product": PRODUCT, "releaseDraft": DRAFT,
            "originRun": RUN, "subject": SUBJECT, "manifest": MANIFEST, "assessedSha256": ASSESSMENT,
            "interfaces": interfaces, "uid": os.geteuid(), "runtime": RUNTIME, "generation": GENERATION,
            "worker": OCI, "toolkitVerified": True, "officeAssetsVerified": True, "t3Authenticated": True,
            "verifiedNestedOriginalZips": worlds, **status}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("prepare", "install", "verify"):
        command = sub.add_parser(name)
        command.add_argument("stage", type=Path)
        if name != "prepare":
            command.add_argument("destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    stage = args.stage.resolve()
    if args.action == "prepare":
        prepare(stage)
    elif args.action == "install":
        install(stage, args.destination.resolve())
    else:
        print(json.dumps(verify(stage, args.destination.resolve()), sort_keys=True))


if __name__ == "__main__":
    main()
