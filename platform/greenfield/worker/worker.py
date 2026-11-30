#!/usr/bin/env python3
"""Finite trusted-side operations for an isolated work order. stdout is a protocol."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
LOCK = HERE / "image.lock.json"
PATH = "/usr/local/bin:/usr/bin:/bin"
BROWSER = [
    "/usr/local/bin/node", "/app/cli.js", "--headless", "--browser", "chromium",
    "--caps", "vision", "--isolated", "--ignore-roots", "--image-responses", "allow",
    "--output-dir", "/tmp/browser-output",
    # This matches Microsoft's container entry point. OCI isolates the producer.
    "--no-sandbox",
]
ID = re.compile(r"[0-9a-f]{64}")
ORDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
PROFILE_LABEL = "org.sobol.worker.profile"
ORDER_LABEL = "org.sobol.worker.order"
GEN_LABEL = "org.sobol.worker.generation"
EXEC_ENV = [
    "PATH=" + PATH, "HOME=/tmp", "TMPDIR=/tmp", "LANG=C.UTF-8",
    "PLAYWRIGHT_BROWSERS_PATH=/ms-playwright",
]


class Blocked(Exception):
    pass


def engine_env():
    env = {k: os.environ[k] for k in ("HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
           if k in os.environ} | {"PATH": PATH, "LANG": "C"}
    if os.environ.get("SOBOL_WORKER_ACCOUNT_STORE") == "1":
        # T3 has a private service HOME. Podman uses the receiving account's store.
        env["HOME"] = pwd.getpwuid(os.getuid()).pw_dir
    return env


def engine(*args, check=True, timeout=40):
    podman = shutil.which("podman", path=PATH)
    if not podman:
        raise Blocked("rootless Podman is not installed")
    p = subprocess.run([podman, "--remote=false", *args], env=engine_env(),
                       capture_output=True, text=True, timeout=timeout)
    if check and p.returncode:
        raise Blocked(f"podman {args[0]} failed ({p.returncode}): {p.stderr.strip()}")
    return p


def local_rootless():
    if platform.system() != "Linux" or os.geteuid() == 0:
        raise Blocked("a non-root local Linux user is required")
    if engine("info", "--format", "{{.Host.Security.Rootless}}").stdout.strip() != "true":
        raise Blocked("local engine did not confirm rootless mode")


def locked_image():
    lock = json.loads(LOCK.read_text())
    image = lock["linux"].get(platform.machine())
    if not image:
        raise Blocked("unsupported architecture")
    return lock["registry"] + "@" + image["manifest"], image["imageId"]


def binding(order, generation):
    if not ORDER.fullmatch(order) or not re.fullmatch("[1-9][0-9]{0,15}", generation):
        raise Blocked("invalid work order or generation")
    name = "sobol-" + hashlib.sha256(f"{order}\0{generation}".encode()).hexdigest()[:32]
    digest = hashlib.sha256(Path(__file__).read_bytes() + LOCK.read_bytes()).hexdigest()
    return name, {ORDER_LABEL: order, GEN_LABEL: generation, PROFILE_LABEL: digest}


def labels_match(actual, expected):
    return all(actual.get(key) == value for key, value in expected.items())


def inspect(kind, ref):
    return json.loads(engine(kind, "inspect", ref).stdout)[0]


def volume(name, labels):
    label_args = [arg for k, v in labels.items() for arg in ("--label", f"{k}={v}")]
    engine("volume", "create", "--ignore", *label_args, name)
    validate_volume(inspect("volume", name), name, labels)


def validate_volume(info, name, labels):
    if (info["Name"] != name or info["Driver"] != "local" or info["Options"] not in (None, {}) or
        not labels_match(info.get("Labels") or {}, labels)):
        raise Blocked("volume name, driver options or owner mismatch")


def checked_container(ref, order, gen):
    if not ID.fullmatch(ref):
        raise Blocked("recorded container ID required")
    name, labels = binding(order, gen)
    info = inspect("container", ref)
    validate_profile(info, ref, name, labels, locked_image()[1])
    if info["State"]["Running"]:
        attest_namespaces(ref)
    for suffix in ("-work", "-state"):
        volume_name = name + suffix
        validate_volume(inspect("volume", volume_name), volume_name, labels)
    return info


def attest_namespaces(ref):
    # Rootless Podman can report an empty UsernsMode even for --userns=auto.
    # Ask a fixed executable in the pinned immutable image for kernel evidence.
    # A workspace, PATH override or application process cannot supply this result.
    probe = """const f = require('node:fs'), names = ['user','pid','net','mnt','ipc'];
      console.log(JSON.stringify({uid:process.getuid(),
        ns:names.map(k => f.readlinkSync('/proc/self/ns/'+k)),
        uidMap:f.readFileSync('/proc/self/uid_map','utf8'),
        gidMap:f.readFileSync('/proc/self/gid_map','utf8')}));"""
    data = json.loads(engine("exec", "--user=1000:1000", "--workdir=/", ref,
                             "/usr/bin/env", "-i", "/usr/local/bin/node", "-e", probe).stdout)
    kinds = ("user", "pid", "net", "mnt", "ipc")
    if data["uid"] != 1000 or len(data["ns"]) != len(kinds):
        raise Blocked("unexpected runtime namespace evidence")
    for kind, observed in zip(kinds, data["ns"]):
        if (not re.fullmatch(rf"{kind}:\[[0-9]+\]", observed) or
                observed == os.readlink("/proc/self/ns/" + kind)):
            raise Blocked(f"shared or unknown runtime {kind} namespace")
    engine_ns = engine("unshare", "/usr/bin/readlink", "/proc/self/ns/user").stdout.strip()
    if not engine_ns or data["ns"][0] == engine_ns:
        raise Blocked("worker shares the rootless engine's user namespace")
    for key in ("uidMap", "gidMap"):
        maps = [list(map(int, row.split())) for row in data[key].splitlines()]
        if (not maps or not all(len(row) == 3 and row[1] > 0 and row[2] > 0 for row in maps) or
                not any(start <= 1000 < start + size for start, _, size in maps)):
            raise Blocked(f"worker lacks a subordinate range covering UID/GID 1000: {key}")


def validate_profile(info, ref, name, labels, image):
    host = info["HostConfig"]
    config = info["Config"]
    expected = {
        "ReadonlyRootfs": True, "Privileged": False, "NetworkMode": "none",
        "PidMode": "private", "IpcMode": "private",
    }
    for field, wanted in expected.items():
        if host.get(field) != wanted:
            raise Blocked(f"container {field}: expected {wanted!r}, observed {host.get(field)!r}")
    if host.get("UsernsMode") not in ("", "private"):
        raise Blocked("unexpected container user namespace mode")
    if (config["Entrypoint"] not in ("/usr/bin/tini", ["/usr/bin/tini"]) or
        config["Cmd"] != ["-s", "--", "/usr/bin/sleep", "infinity"] or
        "--userns=auto" not in config["CreateCommand"]):
        raise Blocked("container command or user namespace declaration mismatch")
    if (info["Id"] != ref or info["Name"].lstrip("/") != name or
        not labels_match(config.get("Labels") or {}, labels) or
        info["Image"].removeprefix("sha256:") != image[7:]):
        raise Blocked("container identity or image mismatch")
    if (config["User"] != "1000:1000" or config["WorkingDir"] != "/workspace" or
        info["EffectiveCaps"] not in (None, []) or info["BoundingCaps"] not in (None, []) or
        set(host["SecurityOpt"]) != {"no-new-privileges"} or host["Devices"]):
        raise Blocked("container user, privileges, devices or security options mismatch")
    expected_volumes = {"/workspace": name + "-work", "/state": name + "-state"}
    mounts = info["Mounts"]
    if (len(mounts) != len(expected_volumes) or
        any(m["Type"] != "volume" or not m["RW"] or m["Driver"] != "local" or
            m.get("SubPath") for m in mounts) or
        {m["Destination"]: m["Name"] for m in mounts} != expected_volumes):
        raise Blocked("container volume topology mismatch")
    tmpfs = host["Tmpfs"]
    if (set(tmpfs) != {"/tmp"} or
        not {"nosuid", "nodev", "noexec"} <= set(tmpfs["/tmp"].split(","))):
        raise Blocked("container tmpfs topology or mount options mismatch")


def start(order, gen, image):
    if image != locked_image()[1]:
        raise Blocked("local image ID differs from lock")
    if inspect("image", image)["Id"].removeprefix("sha256:") != image[7:]:
        raise Blocked("image lookup returned a different ID")
    name, labels = binding(order, gen)
    exists = engine("container", "exists", name, check=False).returncode
    if exists == 1:
        for suffix in ("-state", "-work"):
            volume(name + suffix, labels)
        label_args = [arg for k, v in labels.items() for arg in ("--label", f"{k}={v}")]
        # U changes ownership only on these private named volumes.
        created = engine(
            "create", "--pull=never", "--name", name, *label_args,
            "--network=none", "--pid=private", "--ipc=private", "--userns=auto",
            "--cap-drop=all", "--security-opt=no-new-privileges", "--read-only",
            "--read-only-tmpfs=false", "--http-proxy=false", "--unsetenv-all",
            "--user=1000:1000", "--workdir=/workspace", "--shm-size=256m",
            "--pids-limit=512", "--memory=2g", "--cpus=2",
            "--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=384m,mode=1777",
            "--volume", name + "-work:/workspace:rw,U,nocopy",
            "--volume", name + "-state:/state:rw,U,nocopy",
            "--entrypoint=/usr/bin/tini", image, "-s", "--", "/usr/bin/sleep", "infinity",
            check=False,
        )
        if created.returncode and engine("container", "exists", name, check=False).returncode:
            raise Blocked("container creation failed: " + created.stderr.strip())
    elif exists != 0:
        raise Blocked("cannot query local container")
    ref = inspect("container", name)["Id"]
    if not checked_container(ref, order, gen)["State"]["Running"]:
        engine("start", ref)
    if not checked_container(ref, order, gen)["State"]["Running"]:
        raise Blocked("worker failed to start")
    return ref


def exec_argv(ref, argv):
    if not ID.fullmatch(ref) or not argv or not argv[0]:
        raise Blocked("missing recorded worker or command")
    return ["--remote=false", "exec", "-i", "--user=1000:1000", "--workdir=/workspace",
            ref, "/usr/bin/env", "-i", *EXEC_ENV, *argv]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parts = parser.add_subparsers(dest="action", required=True)
    parts.add_parser("prepare", help="pull only the pinned platform manifest")
    parts.add_parser("doctor", help="check local rootless engine and image lock")
    p = parts.add_parser("start")
    for arg in ("order", "generation", "image"):
        p.add_argument(arg)
    for action in ("exec", "browser", "retire"):
        p = parts.add_parser(action)
        for arg in ("worker", "order", "generation"):
            p.add_argument(arg)
        if action == "exec":
            p.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    local_rootless()
    uri, image = locked_image()
    if args.action == "prepare":
        engine("pull", uri, timeout=600)
        if inspect("image", uri)["Id"].removeprefix("sha256:") != image[7:]:
            raise Blocked("downloaded image configuration mismatch")
        print(image)
    elif args.action == "doctor":
        print(json.dumps({"rootless": True, "lockedManifest": uri, "lockedImageId": image}))
    elif args.action == "start":
        print(start(args.order, args.generation, args.image))
    else:
        info = checked_container(args.worker, args.order, args.generation)
        if args.action == "retire":
            engine("rm", "--force", args.worker)  # named volumes intentionally retained
            return
        if not info["State"]["Running"]:
            raise Blocked("bound worker is stopped")
        argv = BROWSER if args.action == "browser" else args.argv
        if argv[:1] == ["--"]:
            argv = argv[1:]
        podman = shutil.which("podman", path=PATH)
        os.execve(podman, [podman, *exec_argv(args.worker, argv)], engine_env())


if __name__ == "__main__":
    try:
        main()
    except (Blocked, OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
        print("worker blocked:", exc, file=sys.stderr)
        sys.exit(78)
