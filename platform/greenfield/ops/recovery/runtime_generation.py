#!/usr/bin/env python3
"""Assemble and verify a relocatable, offline Sobol engineering generation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True

import component_stage as components
from recovery import canonical, digest, flush, publish, require


NAME = re.compile(r"(?:@[a-zA-Z0-9._~-]+/)?[a-zA-Z0-9][a-zA-Z0-9._~-]*")
SCHEMA = "sobol.offline-linux-runtime/v1"
SOURCE = 'source'
NODE = "bin/node"


def relative_link(target, link):
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(os.path.relpath(target, link.parent))


def resolve_package(start, name, t3):
    require(NAME.fullmatch(name), "unsupported package name")
    for path in [start, *start.parents]:
        if not path.is_relative_to(t3):
            break
        if path.name == "node_modules":
            continue
        pkg = path / "node_modules" / name
        if (pkg / "package.json").is_file():
            actual = pkg.resolve(strict=True)
            require(actual.is_relative_to(t3), "external dependency escapes the prepared checkout")
            return actual
    return None


def copy_payload(package, target, relocation):
    # Installed PNPM dependencies are graph edges. Copy the module itself once
    # and generate the edges separately so symlinks survive a different machine.
    for base, dirs, names in os.walk(package, followlinks=False):
        folder = Path(base)
        dst = target / folder.relative_to(package)
        dst.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder == package:
            dirs[:] = [d for d in dirs if d != "node_modules"]
        for name in list(dirs) + names:
            src = folder / name
            if src.is_symlink():
                endpoint = src.resolve(strict=True)
                owner = package if endpoint.is_relative_to(package) else next(
                    (known for known in relocation if endpoint.is_relative_to(known)), None)
                require(owner is not None, "module payload symlink escapes its declared runtime graph")
                relative_link(relocation[owner] / endpoint.relative_to(owner), dst / name)
            elif name in names:
                shape = src.stat()
                require(stat.S_ISREG(shape.st_mode), "unsupported package payload type")
                shutil.copyfile(src, dst / name)
                (dst / name).chmod(0o500 if shape.st_mode & 0o111 else 0o400)


def stage_modules(t3, root, names):
    app = t3 / "apps/server"
    roots = {name: resolve_package(app, name, t3) for name in names}
    require(all(roots.values()), "a pinned T3 runtime external root is absent")
    packages, queue = {}, list(roots.values())
    def target(pkg):
        return root / "modules" / hashlib.sha256(os.fsencode(pkg.relative_to(t3))).hexdigest() / "package"
    while queue:
        src = queue.pop()
        if src in packages:
            continue
        meta = json.loads((src / "package.json").read_bytes())
        deps = set(meta.get("dependencies", {})) | set(meta.get("optionalDependencies", {})) | set(meta.get("peerDependencies", {}))
        # Include locally bundled children even when the upstream package omits
        # a runtime dependency declaration. Linked PNPM siblings remain resolved
        # by each parent's actual package/peer context.
        local = src / "node_modules"
        if local.is_dir():
            for entry in local.iterdir():
                if entry.name.startswith("."):
                    continue
                children = [str(p.relative_to(local)) for p in entry.iterdir()] if entry.name.startswith("@") else [entry.name]
                deps.update(n for n in children if (local / n / "package.json").is_file())
        resolved = {}
        for name in sorted(deps):
            found = resolve_package(src, name, t3)
            if found is None:
                optional = name in meta.get("optionalDependencies", {}) or meta.get("peerDependenciesMeta", {}).get(name, {}).get("optional", False)
                require(optional, "unresolved runtime dependency " + name + " in " + meta["name"])
                continue
            resolved[name] = found
        packages[src] = resolved
        queue.extend(resolved.values())
        require(len(packages) <= 1024, "package graph exceeds engineering profile")
    for name, src in sorted(roots.items()):
        relative_link(target(src), root / "node_modules" / name)
    relocation = {src: target(src) for src in packages}
    for src, links in packages.items():
        copied = relocation[src]
        copy_payload(src, copied, relocation)
        for name, dep in links.items():
            relative_link(target(dep), copied.parent / "node_modules" / name)
    return len(packages)


def fingerprints(root):
    root = root.resolve(strict=True)
    require(root.stat().st_uid == os.getuid() and root.stat().st_mode & 0o077 == 0, "generation must be private and owned")
    files, links, folders, total = {}, {}, [], 0
    for base, dirs, names in os.walk(root, followlinks=False):
        path = Path(base)
        require(path.stat().st_uid == os.getuid() and path.stat().st_mode & 0o022 == 0, "shared runtime directory")
        folders.append(path.relative_to(root).as_posix())
        for name in list(dirs) + names:
            entry = path / name
            key = entry.relative_to(root).as_posix()
            if key == "runtime.json":
                continue
            if entry.is_symlink():
                link = os.readlink(entry)
                require(not os.path.isabs(link) and entry.resolve(strict=True).is_relative_to(root),
                        "runtime link escapes the generation")
                links[key] = link
            elif name in names:
                info = entry.stat()
                require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "runtime file must be a private regular copy")
                require(info.st_uid == os.getuid() and info.st_mode & 0o022 == 0, "shared runtime file")
                total += info.st_size
                require(total <= 6 << 30 and len(files) < 130000, "runtime closure exceeds size budget")
                files[key] = [digest(entry), bool(info.st_mode & 0o111)]
    return {"files": files, "links": links, "directories": sorted(folders), "bytes": total}


def check(root, expected):
    require(root.is_dir() and not root.is_symlink(), "unsupported generation directory")
    manifest = components.regular_below(root, "runtime.json")
    require(digest(manifest) == expected, "runtime manifest differs from trusted digest")
    record = json.loads(manifest.read_bytes())
    require(record["schema"] == SCHEMA and fingerprints(root) == record["closure"], "runtime closure integrity error")
    component = components.check(root / "components", record["componentAnchor"])
    version = subprocess.check_output([root.resolve() / NODE, "--version"], env={"PATH":os.defpath},
                                      text=True, timeout=15).strip()
    require(version == "v" + record["node"], "installed Node version differs")
    return {"schema": SCHEMA, "anchor": expected, "componentAnchor": component["anchor"], "node": version,
            "modules": record["modules"], "bytes": record["closure"]["bytes"], "activated": False}


def copy_attestation(demo, root, package, lock):
    source = root / "source-inputs"
    source.mkdir(mode=0o700)
    for name, spec in lock["sources"].items():
        for patch in spec["patches"]:
            path = patch["path"]
            require(path.startswith("patches/") and ".." not in Path(path).parts, "unsafe locked patch path")
            src = components.regular_below(package, path)
            dest = source / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
            require(digest(dest) == patch["sha256"], "source patch differs from lock")
        dep = spec["dependencyLock"]
        src = components.regular_below(demo / SOURCE / name, dep["path"])
        dest = source / name / dep["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        require(digest(dest) == dep["sha256"], "source dependency lock differs")
    for name in ("package.json", "package-lock.json"):
        shutil.copyfile(package / "ops/demo-tools" / name, source / ("demo-tools-" + name))


def runtime_dependencies(node, source, pinned_tree):
    # Consume the pinned upstream selector used by T3's own CLI archive. Its
    # source is contained in the verified T3 input tree of this demo.
    selector = source / "scripts/lib/cli-external-packages.ts"
    require(re.fullmatch(r"[a-f0-9]{40,64}", pinned_tree), "invalid patched T3 tree")
    git_env = {"PATH":os.defpath,"GIT_CONFIG_GLOBAL":os.devnull,"GIT_CONFIG_NOSYSTEM":"1",
               "GIT_NO_LAZY_FETCH":"1","GIT_ALLOW_PROTOCOL":""}
    for path in (selector, source / "apps/server/package.json"):
        trusted = subprocess.check_output(["git","--no-replace-objects","-C",source,"cat-file","blob",
                        pinned_tree+":"+path.relative_to(source).as_posix()], env=git_env)
        require(trusted == path.read_bytes(), "T3 runtime selection inputs changed after qualification")
    script = """import fs from 'node:fs';import {pathToFileURL} from 'node:url';
const {selectCliRuntimeExternalDependencies:select}=await import(pathToFileURL(process.argv[1]));
const app=JSON.parse(fs.readFileSync(process.argv[2]));console.log(JSON.stringify(Object.keys(select(app.dependencies))));"""
    return json.loads(subprocess.check_output([node, "--input-type=module", "-e", script, selector,
                                               source / "apps/server/package.json"], text=True))


def assemble(demo, destination, package=components.PACKAGE):
    require(not destination.resolve().is_relative_to(demo.resolve()), "choose an external runtime generation")
    demo = demo.resolve(strict=True)
    source = demo / SOURCE / "t3"
    node = (demo / "tools/node_modules/node-linux-x64/bin/node").resolve(strict=True)
    require(node.is_relative_to(demo / "tools"), "unexpected Node tool path")
    lock = json.loads((package / "candidate.lock.json").read_bytes())
    expected_node = lock["toolchain"]["node"]
    require(subprocess.check_output([node, "--version"], text=True).strip() == "v" + expected_node, "build Node version mismatch")
    pinned_tree = json.loads((demo / "build-inventory/source-receipt.json").read_bytes())["sources"]["t3"]["patchedTree"]
    names = runtime_dependencies(node, source, pinned_tree)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".assembling-") as tmp:
        gen = Path(tmp) / "generation"
        gen.mkdir(mode=0o700)
        anchor = components.subject(components.read_evidence(components.source_evidence(demo, package)))
        components.stage(demo, package, gen / "components", anchor)
        (gen / "bin").mkdir(mode=0o700)
        shutil.copyfile(node, gen / NODE)
        (gen / NODE).chmod(0o500)
        if "productProfile" in lock["sources"]["opencode"]:
            relative_link(gen / "components" / components.NATIVE_OC, gen / "bin/opencode")
            relative_link(gen / "components" / components.OC, gen / "bin/opencode-fixture")
        else:
            relative_link(gen / "components" / components.OC, gen / "bin/opencode")
        modules = stage_modules(source, gen, names)
        copy_attestation(demo, gen, package, lock)
        worker_tools = gen / "worker"
        worker_tools.mkdir(mode=0o700)
        for filename in ("worker.py", "image.lock.json", "worker_capture.py"):
            shutil.copyfile(package / "worker" / filename, worker_tools / filename)
            (worker_tools / filename).chmod(0o500 if filename == "worker.py" else 0o400)
        toolkit = gen / "tools"
        toolkit.mkdir(mode=0o700)
        for filename in ("runtime_generation.py", "runtime_health.py", "component_stage.py", "recovery.py",
                         "runtime_switch.py", "runtime_upgrade_drill.py", "native_inference.py"):
            shutil.copyfile(Path(__file__).resolve().parent / filename, toolkit / filename)
            (toolkit / filename).chmod(0o400)
        shutil.copyfile(Path(__file__).resolve().parent.parent / "organization/portable.py", toolkit / "portable.py")
        (toolkit / "portable.py").chmod(0o400)
        record = {"schema": SCHEMA, "node": expected_node, "componentAnchor": anchor, "modules": modules,
                  "closure": fingerprints(gen)}
        manifest = gen / "runtime.json"
        manifest.write_bytes(canonical(record))
        manifest.chmod(0o400)
        expected = digest(manifest)
        for path, _, files in os.walk(gen, topdown=False):
            for file in files:
                entry = Path(path) / file
                if not entry.is_symlink():
                    flush(entry)
            flush(Path(path))
        publish(gen, destination)
    return check(destination, expected)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest="action", required=True)
    b = subs.add_parser("assemble")
    b.add_argument("demo", type=Path)
    b.add_argument("generation", type=Path)
    for label in ("check", "health", "serve"):
        op = subs.add_parser(label)
        op.add_argument("generation", type=Path)
        op.add_argument("--expect", required=True)
        if label == "health":
            op.add_argument("--owner-tools", type=Path, help="exercise the delivered owner CLI on a new engineering branch")
        if label == "serve":
            op.add_argument("state", type=Path, help="private, new or previously initialized installation home")
            op.add_argument("--port", type=int, default=3773)
    args = p.parse_args()
    try:
        if args.action == "assemble":
            result = assemble(args.demo, args.generation)
        else:
            result = check(args.generation, args.expect)
            if args.action in ("health", "serve"):
                import runtime_health
                if args.action == "health":
                    result["health"] = runtime_health.drill(args.generation.resolve(), args.owner_tools)
                else:
                    runtime_health.serve(args.generation.resolve(), args.state.resolve(), args.port)
        print(json.dumps(result, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        p.exit(1, f"Runtime operation stopped: {exc}\n")


if __name__ == "__main__":
    main()
