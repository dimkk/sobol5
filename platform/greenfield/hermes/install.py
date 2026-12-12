#!/usr/bin/env python3
"""Install the managed Hermes provider without loading a user's existing profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import urllib.parse

COMMIT = "0d1146454c1f98757ec420f14ab480c29dc8367e"
LOCK = "d62b333e2f7dd30426cfe25f4d03edb3b9bca63253a48c00e68926c188af7494"
UPSTREAM = "https://github.com/NousResearch/hermes-agent.git"
HERE = Path(__file__).resolve().parent


def run(*args, **kwargs):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, text=True, **kwargs).stdout.strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, obj):
    tmp = path.with_suffix(".tmp")
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source", type=Path, help="Local Git mirror or checkout containing the pinned release")
    parser.add_argument("--endpoint", help="Approved local OpenAI-compatible inference route")
    parser.add_argument("--model")
    parser.add_argument("--effort", choices=["none", "low", "medium", "high"], default="none")
    parser.add_argument("--max-input", type=int, default=131072)
    parser.add_argument("--max-output", type=int, default=4096)
    parser.add_argument("--max-turn-seconds", type=int, default=120)
    parser.add_argument("--max-iterations", type=int, default=12)
    args = parser.parse_args()
    if bool(args.endpoint) != bool(args.model):
        parser.error("--endpoint and --model must be set together")
    if args.model and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}", args.model):
        parser.error("invalid model id")
    if args.endpoint and not (
        re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/v1/chat/completions", args.endpoint)
        and urllib.parse.urlsplit(args.endpoint).port
    ):
        parser.error("requires a numeric loopback model endpoint")
    if not (1 <= args.max_input <= 2097152 and 1 <= args.max_output <= 2097152 and
            1 <= args.max_turn_seconds <= 600 and 1 <= args.max_iterations <= 1000):
        parser.error("invalid local limits")
    os.umask(0o077)
    root = args.root.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        parser.error("Hermes install root must be private")
    src = root / "source"
    venv = root / ".venv"
    py = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not src.exists():
        run("git", "init", "-q", str(src))
        run("git", "-C", str(src), "fetch", "--no-tags", "--depth=1",
            str(args.source.resolve()) if args.source else UPSTREAM, COMMIT)
        run("git", "-C", str(src), "checkout", "--detach", "-q", COMMIT)
    if (run("git", "-C", str(src), "rev-parse", "HEAD") != COMMIT or
            run("git", "-C", str(src), "status", "--porcelain") or sha(src / "uv.lock") != LOCK):
        raise SystemExit("Unverified Hermes source or dependency lock")
    run("uv", "sync", "--frozen", "--extra", "acp", "--python", "3.14", "--no-dev", cwd=src,
        env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(venv)})
    shim = root / "sobol_hermes.py"
    shutil.copyfile(HERE / shim.name, shim)
    profile = {"model": args.model, "endpoint": args.endpoint, "effort": args.effort,
               "maxInput": args.max_input, "maxOutput": args.max_output,
               "wallMs": args.max_turn_seconds * 1000, "maxIterations": args.max_iterations}
    write(root / "profile.json", profile)
    write(root / "release.json", {"commit": COMMIT, "version": "1.0.3", "uvLock": LOCK,
                                 "shim": sha(shim), "profile": sha(root / "profile.json")})
    config = {"source": "local", "commandPath": str(py), "commandArgs": ["-I", "-B", str(shim)]}
    # T3 publishes a provisional local ACP catalog before its asynchronous probe.
    # Seed only the pinned model so a fresh Office can select it on first launch.
    if args.model:
        config["customModels"] = [args.model]
    provider = {"driver": "acpRegistry", "displayName": "Hermes Agent", "enabled": bool(args.model),
                "usageAccess": "denied", "config": config}
    write(root / "t3-provider.json", {"providerInstances": {"sobol-hermes": provider}})
    print(json.dumps({"installed": True, "enabled": bool(args.model), "commit": COMMIT}))


if __name__ == "__main__":
    main()
