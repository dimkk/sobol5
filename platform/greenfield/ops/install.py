#!/usr/bin/env python3
"""Install an isolated Linux engineering build with native OpenCode and managed Hermes."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
COMPILED = (HERE / "distribution.json").is_file()
PACKAGE = HERE if COMPILED else HERE.parent
sys.path.insert(0, str(HERE / ("runtime/tools" if COMPILED else "recovery")))

if not COMPILED:
    import candidate
    import offline_bundle
    import thin_source
import component_stage as components
import engineering_update
from recovery import canonical, digest, require
import runtime_generation as generation
import runtime_health


def stage(demo, target):
    """Ship one native OpenCode. The separate scripted fixture is never a product provider."""
    lock = json.loads(candidate.LOCK.read_bytes())
    sources = demo / "source"
    receipt = json.loads((sources / "source-receipt.json").read_bytes())
    require(receipt["candidateLockSha256"] == digest(candidate.LOCK), "source receipt pin changed")
    for name, spec in lock["sources"].items():
        checked = candidate.verify_source(sources / name, PACKAGE, spec, built=True)
        require(receipt["sources"][name] == checked, "staged source differs from the build")
    t3 = sources / "t3"
    node = demo / "tools/node_modules/node-linux-x64/bin/node"
    require(subprocess.check_output([node, "--version"], text=True).strip() == "v" + lock["toolchain"]["node"],
            "unexpected Node version")
    native = json.loads((demo / "native-opencode.json").read_bytes())
    engine = sources / components.NATIVE_OC
    require(native["upstreamCommit"] == lock["sources"]["opencode"]["commit"] and native["status"] == "PASS"
            and native["executableSha256"] == native["physicalAdmission"]["executableSha256"] == digest(engine),
            "unverified native OpenCode executable")
    components.physical_admission_evidence(lock["sources"]["opencode"]["productProfile"], native)

    target.mkdir(mode=0o700)
    for name in ("bin", "tools", "worker"):
        (target / name).mkdir()
    shutil.copyfile(engine, target / "bin/opencode")
    shutil.copyfile(node, target / "bin/node")
    for name in ("node", "opencode"):
        (target / "bin" / name).chmod(0o500)
    dist = (target / "components" / components.T3).parent
    shutil.copytree(t3 / "apps/server/dist", dist, symlinks=True)
    require(all((dist / name).is_file() for name in ("client/index.html", "client/.vite/manifest.json",
                                                    "client/sobol.svg", "bin.mjs")),
            "incomplete T3 distribution")
    # The upstream development bundle emits its own unreferenced brand assets.
    for name in ("favicon.ico", "favicon-16x16.png", "favicon-32x32.png", "apple-touch-icon.png",
                 "icon-192x192.png", "icon-512x512.png"):
        (dist / "client" / name).unlink(missing_ok=True)
    names = generation.runtime_dependencies(node, t3, lock["sources"]["t3"]["patchedTree"])
    count = generation.stage_modules(t3, target, names)
    for name in ("runtime_health.py", "runtime_generation.py", "component_stage.py", "recovery.py", "launch.py",
                 "engineering_update.py"):
        shutil.copyfile(HERE / "recovery" / name, target / "tools" / name)
    shutil.copyfile(HERE / "organization/portable.py", target / "tools/portable.py")
    for name in ("worker.py", "worker_capture.py", "image.lock.json"):
        shutil.copyfile(PACKAGE / "worker" / name, target / "worker" / name)
    (target / "worker/worker.py").chmod(0o500)
    offline_bundle.licenses(demo, target)
    shutil.copyfile(PACKAGE / "notices/Hermes-MIT.txt", target / "licenses/Hermes-MIT.txt")
    shutil.copyfile(t3 / "TRADEMARK.md", target / "licenses/t3/TRADEMARK.md")
    shutil.copyfile(candidate.LOCK, target / "candidate.lock.json")
    return {"schema": "sobol.engineering-install/v1", "releaseQualified": False, "activated": False,
            "sources": receipt, "modules": count, "nativeOpenCodeSha256": digest(engine)}


def package_build(demo, target):
    """Freeze immutable application files only. Native credentials and homes are never inputs."""
    target.mkdir(mode=0o700)
    record = stage(demo.resolve(strict=True), target / "runtime")
    (target / "hermes").mkdir()
    for filename in ("install.py", "sobol_hermes.py"):
        shutil.copyfile(PACKAGE / "hermes" / filename, target / "hermes" / filename)
    shutil.copyfile(HERE / "install.py", target / "install.py")
    shutil.copyfile(HERE / "INSTALL.md", target / "README.md")
    record["closure"] = generation.fingerprints(target / "runtime")
    record["hermesFiles"] = {name: digest(target / "hermes" / name) for name in ("install.py", "sobol_hermes.py")}
    manifest = target / "distribution.json"
    manifest.write_bytes(canonical(record))
    return {"distributionSha256": digest(manifest), "bytes": record["closure"]["bytes"], "releaseQualified": False}


def unpack(runtime):
    record = json.loads((HERE / "distribution.json").read_bytes())
    require(record["schema"] == "sobol.engineering-install/v1" and record["releaseQualified"] is False,
            "unknown distribution format")
    for name in ("install.py", "sobol_hermes.py"):
        require(digest(HERE / "hermes" / name) == record["hermesFiles"][name], "Hermes setup changed")
    shutil.copytree(HERE / "runtime", runtime, symlinks=True)
    require(not os.path.lexists(runtime / "runtime.json") and record["closure"] == generation.fingerprints(runtime),
            "compiled application bytes differ from distribution")
    return record


def seed_offline(directory, hermes):
    """Prime the exact Python 3.14 environment before the normal frozen sync."""
    bundle = directory / "hermes.bundle"
    requirements = directory / "requirements.txt"
    require(digest(bundle) == "1ef306a089bca1e022ce0685b78c553850eed6e392a455c3d912c03f01f04d8a"
            and digest(requirements) == "f26e330b944c7ec09bd5fb272f08cebabd9f0e0a4427a44204f5a87f89b24b42",
            "wrong Hermes supplement")
    env = {**os.environ, "UV_OFFLINE": "1", "UV_NO_CACHE": "1", "UV_NO_INDEX": "1",
           "UV_PYTHON_DOWNLOADS": "never", "UV_LINK_MODE": "copy"}
    revision = "0d1146454c1f98757ec420f14ab480c29dc8367e"
    hermes.mkdir(mode=0o700)
    src = hermes / "source"
    git = ["git", "-c", "core.hooksPath=/dev/null", "-C", src]
    src.mkdir(mode=0o700)
    subprocess.run([*git, "init", "--quiet"], check=True)
    # The bundle contains only the pinned public commit, without parent history.
    (src / ".git/shallow").write_text(revision + "\n")
    subprocess.run([*git, "bundle", "unbundle", bundle], stdout=subprocess.DEVNULL, check=True)
    subprocess.run([*git, "checkout", "--quiet", "--detach", revision], check=True)
    require(digest(src / "uv.lock") == "d62b333e2f7dd30426cfe25f4d03edb3b9bca63253a48c00e68926c188af7494",
            "wrong Hermes lock")
    venv = hermes / ".venv"
    subprocess.run(["uv", "venv", "--python", "3.14", venv], check=True, env=env)
    pip = ["uv", "pip", "install", "--no-deps", "--python", venv / "bin/python"]
    subprocess.run([*pip, "--find-links", directory / "wheels", "--require-hashes", "-r", requirements],
                   check=True, env=env)
    subprocess.run([*pip, "--no-build-isolation", "--editable", src], check=True, env=env)
    return env


def install(args, demo=None):
    root = args.directory.absolute()
    # Reserve the final path before creating the virtual environment. Never move a venv.
    root.mkdir(mode=0o700)
    try:
        private = root.resolve()
        runtime = private / "runtime"
        record = unpack(runtime) if COMPILED else stage(demo.resolve(strict=True), runtime)
        require("verifierSha256" not in record and not os.path.lexists(runtime / "verifier.pem"),
                "the distribution must not supply verifier authority")
        if args.verifier_public_key:
            pem = runtime / "verifier.pem"
            pem.write_bytes(runtime_health.verifier_bytes(args.verifier_public_key))
            pem.chmod(0o400)
            record["verifierSha256"] = digest(pem)
        state = private / "state"
        state.mkdir(mode=0o700)
        (state / "run").mkdir(mode=0o700)
        os.environ["XDG_RUNTIME_DIR"] = str(state / "run")
        hermes = state / "hermes"
        cmd = [sys.executable, "-B", PACKAGE / "hermes/install.py", "--root", hermes, "--effort", args.effort]
        if args.hermes_source:
            cmd.extend(["--source", args.hermes_source])
        if args.model:
            cmd.extend(["--model", args.model, "--endpoint", args.endpoint])
        env = seed_offline(args.offline.resolve(strict=True), hermes) if args.offline else None
        subprocess.run(cmd, check=True, env=env)
        if args.hermes_profile:
            # The primary profile remains byte-for-byte identical. The install
            # manifest also pins each additional model and effort at this endpoint.
            release = hermes / "release.json"
            pinned = json.loads(release.read_bytes())
            pinned["profiles"] = [{"model": model, "effort": effort} for model, effort in args.hermes_profile]
            release.write_bytes(canonical(pinned))
        runtime_health.config(runtime, state, engineering=False)
        record["hermes"] = json.loads((hermes / "release.json").read_bytes())
        record["closure"] = generation.fingerprints(runtime)
        manifest = runtime / "runtime.json"
        manifest.write_bytes(canonical(record))
        anchor = digest(manifest)
        launcher = private / "sobol"
        launcher.write_bytes(engineering_update.launcher(anchor))
        launcher.chmod(0o500)
        return {"launcher": str(launcher), "runtimeSha256": anchor, "bytes": record["closure"]["bytes"],
                "hermes": record["hermes"], "releaseQualified": False, "activated": False}
    except BaseException:
        # Only the new, private staging directory belongs to this invocation.
        shutil.rmtree(root, ignore_errors=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="private installation path outside the source checkout")
    if COMPILED:
        action = parser.add_mutually_exclusive_group()
        action.add_argument("--upgrade", action="store_true", help="switch a stopped, supported predecessor to this kit")
        action.add_argument("--rollback", action="store_true", help="return to the retained predecessor")
    if not COMPILED:
        parser.add_argument("--from-build", type=Path, help="reuse a trusted local --build-product output")
        parser.add_argument("--package", action="store_true", help="freeze a new binary kit from the trusted build")
    parser.add_argument("--hermes-source", type=Path, help="optional local Git mirror of Hermes")
    parser.add_argument("--offline", type=Path, help="compiled kit only: matching offline supplement directory")
    parser.add_argument("--verifier-public-key", type=Path, metavar="PEM",
                        help="pin an owner-approved file of 1–16 distinct Ed25519 public keys")
    parser.add_argument("--model")
    parser.add_argument("--endpoint", help="authorized local Hermes model URL on 127.0.0.1")
    parser.add_argument("--effort", choices=["none", "low", "medium", "high"], default="none")
    parser.add_argument("--hermes-profile", nargs=2, action="append", default=[], metavar=("MODEL", "EFFORT"),
                        help="additional model and effort at the same endpoint, repeatable up to 15 times")
    args = parser.parse_args()
    if args.hermes_profile:
        try:
            runtime_health.check_hermes_profiles({"model": args.model, "effort": args.effort},
                [{"model": model, "effort": effort} for model, effort in args.hermes_profile])
        except ValueError as exc:
            parser.error(str(exc))
    if platform.system() != "Linux" or platform.machine() != "x86_64" or os.geteuid() == 0:
        parser.error("requires a non-root Linux x86-64 account")
    if COMPILED and (args.upgrade or args.rollback):
        if (len(sys.argv) != 3 or args.directory.resolve().is_relative_to(HERE)
                or HERE.is_relative_to(args.directory.resolve())):
            parser.error("use only --upgrade or --rollback and a separate installation directory")
        os.umask(0o077)
        try:
            result = engineering_update.change(args.directory, HERE, unpack, rollback=args.rollback)
        except BlockingIOError:
            parser.error("Сначала остановите Соболь 5.")
        except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
            parser.error(f"Обновление не завершено. {exc}")
        print(json.dumps(result, indent=2))
        return
    if os.path.lexists(args.directory) or args.directory.resolve().is_relative_to(HERE if COMPILED else PACKAGE.parents[1]):
        parser.error("choose a new path outside the checkout")
    if bool(args.endpoint) != bool(args.model):
        parser.error("--endpoint and --model must be set together")
    if args.offline and (not COMPILED or args.hermes_source):
        parser.error("--offline needs the compiled kit and cannot be combined with --hermes-source")
    if not all(shutil.which(x) for x in ("git", "uv", "python3")) or sys.version_info < (3, 11):
        parser.error("requires git, uv and Python 3.11+")
    os.umask(0o077)
    if COMPILED:
        print(json.dumps(install(args), indent=2))
        return
    if args.package:
        if not args.from_build or args.model or args.hermes_source or args.verifier_public_key:
            parser.error("--package needs --from-build only")
        print(json.dumps(package_build(args.from_build, args.directory), indent=2))
        return
    if (thin_source.ROOT / thin_source.META).is_file():
        with tempfile.TemporaryDirectory(dir=args.directory.absolute().parent, prefix=".source-") as work:
            checkout = Path(work) / "checkout"
            thin_source.hydrate(thin_source.ROOT, checkout)
            subprocess.run([sys.executable, "-B", checkout / "platform/greenfield/ops/install.py",
                            *sys.argv[1:]], check=True)
        return
    if args.from_build:
        result = install(args, args.from_build)
    else:
        with tempfile.TemporaryDirectory(dir=args.directory.absolute().parent, prefix=".build-") as work:
            demo = Path(work) / "build"
            subprocess.run(["bash", HERE / "demo.sh", "--build-product", demo], check=True)
            result = install(args, demo)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
