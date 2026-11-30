"""Allowlisted, same-run GitHub artifact transport outside offline qualification namespaces."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile

FILES = {"target": ("target.json",), "source": ("source.json",), "activated": ("activated.json",),
         "portable": ("manifest.json", "portable.json", "signature.bin", "signer.pem")}


def gh_api(route):
    return subprocess.check_output(["gh", "api", route], timeout=60)


def wait_local(work, phase):
    marker = work / "exchange/out" / (phase + ".json") if phase != "end" else work / "end"
    expires = time.monotonic() + 960
    while not marker.is_file():
        if (work / "end").exists() or time.monotonic() >= expires:
            raise RuntimeError("offline runtime ended or timed out before " + phase)
        time.sleep(1)
    if phase == "end":
        if marker.read_text().strip() != "0" or not (work / "receipt.json").is_file():
            raise RuntimeError("installed verifier returned HOLD")


def publish_donor(work):
    folder = work / "staged"
    folder.mkdir(mode=0o700)
    for name in FILES["portable"]:
        with (folder / name).open("xb") as target:
            subprocess.run(["sudo", "-u", "sobol-cutover", "--", "cat", work / "home/export" / name],
                           check=True, stdout=target)


def receive_artifact(work, label):
    repo = os.environ["GITHUB_REPOSITORY"]
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    name = f"h2-cutover-{label}-{attempt}"
    route = f"repos/{repo}/actions/runs/{run}/artifacts?per_page=100&name={name}"
    until = time.monotonic() + 960
    while True:
        artifacts = json.loads(gh_api(route))["artifacts"]
        candidates = [a for a in artifacts if a["name"] == name and not a["expired"] and a["workflow_run"]["id"] == int(run)]
        if candidates:
            break
        if (work / "end").exists() or time.monotonic() >= until:
            raise TimeoutError("missing same-attempt GitHub artifact " + name)
        time.sleep(3)
    if len(candidates) != 1:
        raise ValueError("ambiguous same-run artifact")
    meta = candidates[0]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", meta["digest"]):
        raise ValueError("missing immutable Actions digest")
    with tempfile.TemporaryDirectory(dir=work) as scratch:
        packed = Path(scratch) / "payload.zip"
        with packed.open("xb") as target:
            subprocess.run(["gh", "api", f"repos/{repo}/actions/artifacts/{meta['id']}/zip"],
                           check=True, stdout=target, timeout=120)
        with packed.open("rb") as fp:
            digest = hashlib.file_digest(fp, "sha256").hexdigest()
        if "sha256:" + digest != meta["digest"]:
            raise ValueError("Actions transport digest mismatch")
        destination = work / "handoff" if label == "portable" else work / "exchange/in"
        with zipfile.ZipFile(packed) as bundle:
            members = bundle.infolist()
            if sorted(m.filename for m in members) != sorted(FILES[label]):
                raise ValueError("unexpected transport member")
            for member in members:
                if member.file_size > 128 * 1024 * 1024 or stat.S_ISLNK(member.external_attr >> 16):
                    raise ValueError("invalid transport member")
                out = destination / member.filename
                tmp = out.with_suffix(".incoming")
                with bundle.open(member) as inp, tmp.open("xb") as fp:
                    shutil.copyfileobj(inp, fp)
                tmp.chmod(0o444)
                if out.exists():
                    raise ValueError("public delivery would replace earlier evidence")
                os.replace(tmp, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("op", choices=["wait", "pack", "receive"])
    parser.add_argument("phase", choices=[*FILES, "end"])
    args = parser.parse_args()
    work = Path(os.environ["CUTOVER_WORK"])
    if args.op == "wait":
        wait_local(work, args.phase)
    elif args.op == "pack" and args.phase == "portable":
        publish_donor(work)
    elif args.op == "receive" and args.phase in FILES:
        receive_artifact(work, args.phase)
    else:
        raise ValueError("unsupported handoff phase")
