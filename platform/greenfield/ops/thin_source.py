#!/usr/bin/env python3
"""Ship the Sobol sources and the exact native T3 diff. Restore the locked full build tree."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
LOCK = Path("platform/greenfield/candidate.lock.json")
META = "sobol-source.json"
PATCH = "t3-native.patch"
FORMAT = "sobol.source-delta/v1"


def git(repo, *args, data=None, env=None):
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false",
         "--no-replace-objects", "-C", repo, *args],
        input=data, stdout=subprocess.PIPE, check=True, env={**os.environ, **(env or {})}
    ).stdout


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fetch(repo, spec, mirror):
    git(repo, "init", "-q")
    git(repo, "fetch", "--quiet", "--depth=1", "--no-tags",
        str(mirror.resolve(strict=True)) if mirror else spec["url"], spec["commit"])


def export(root, dest, mirror=None):
    """Read HEAD only. Added files stay editable. Only existing upstream files enter the patch."""
    rev = git(root, "rev-parse", "HEAD").decode().strip()
    spec = json.loads(git(root, "show", f"{rev}:{LOCK}"))["sources"]["t3"]
    require(spec["workspacePath"] == "product" and not spec["patches"], "unsupported T3 source")
    tree = git(root, "rev-parse", rev + ":product").decode().strip()
    require(tree == spec["patchedTree"], "pin the product tree before exporting")
    with tempfile.TemporaryDirectory() as work:
        upstream = Path(work) / "t3"
        upstream.mkdir()
        fetch(upstream, spec, mirror)
        env = {"GIT_ALTERNATE_OBJECT_DIRECTORIES": str(upstream / ".git/objects"),
               "GIT_INDEX_FILE": str(Path(work) / "source-index")}
        base = spec["commit"]
        paths = git(root, "diff", "--no-renames", "--diff-filter=A", "--name-only", "-z",
                    base, tree, env=env).split(b"\0")
        owned = {b"product/" + name for name in paths if name}
        patch = git(root, "diff", "--no-renames", "--binary", "--full-index", "--no-ext-diff",
                    "--diff-filter=a", base, tree, env=env)
        files = {}
        for item in git(root, "ls-tree", "-r", "-z", rev).split(b"\0"):
            if not item:
                continue
            head, path = item.split(b"\t", 1)
            if path.startswith(b"product/") and path not in owned:
                continue
            mode, kind, oid = head.split()
            require(kind == b"blob" and mode in (b"100644", b"100755"), "unsupported source entry")
            files[path.decode()] = [mode.decode(), oid.decode()]
        require(META not in files and PATCH not in files, "reserved source name")
        git(root, "read-tree", rev, env=env)
        dest.mkdir(mode=0o700)
        names = b"".join(name.encode() + b"\0" for name in files)
        git(root, "checkout-index", "--prefix=" + str(dest.resolve()) + "/", "-z", "--stdin",
            env=env, data=names)
        (dest / PATCH).write_bytes(patch)
        doc = {"format": FORMAT, "source": rev, "sourceTree": git(root, "rev-parse", rev + "^{tree}").decode().strip(),
               "upstream": base, "productTree": tree, "ownedProductFiles": len(owned),
               "nativePatchSha256": hashlib.sha256(patch).hexdigest(), "files": files}
        (dest / META).write_text(json.dumps(doc, indent=2) + "\n")
        return {k: v for k, v in doc.items() if k != "files"}


def hydrate(root, dest, mirror=None):
    """Restore a shallow, standalone checkout. No original Git object store or private metadata needed."""
    doc = json.loads((root / META).read_bytes())
    spec = json.loads((root / LOCK).read_bytes())["sources"]["t3"]
    require(doc["format"] == FORMAT and doc["upstream"] == spec["commit"]
            and doc["productTree"] == spec["patchedTree"], "upstream or product pin mismatch")
    patch = (root / PATCH).read_bytes()
    require(hashlib.sha256(patch).hexdigest() == doc["nativePatchSha256"], "native patch mismatch")
    dest.mkdir(mode=0o700)
    try:
        fetch(dest, spec, mirror)
        git(dest, "read-tree", "--prefix=product/", spec["commit"])
        if patch:
            git(dest, "apply", "--cached", "--binary", "--whitespace=nowarn", "--directory=product", "-", data=patch)
        entries = bytearray()
        for name, (mode, expected) in doc["files"].items():
            file = root / name
            require(mode in ("100644", "100755") and file.resolve(strict=True).is_relative_to(root.resolve())
                    and not Path(name).is_absolute() and ".." not in Path(name).parts
                    and ".git" not in Path(name).parts and stat.S_ISREG(file.lstat().st_mode), "invalid source path")
            oid = git(dest, "hash-object", "-w", "--stdin", data=file.read_bytes()).decode().strip()
            require(oid == expected, f"source changed: {name}")
            entries.extend(f"{mode} {oid}\t{name}\0".encode())
        git(dest, "update-index", "-z", "--index-info", data=entries)
        tree = git(dest, "write-tree").decode().strip()
        require(tree == doc["sourceTree"] and git(dest, "rev-parse", tree + ":product").decode().strip()
                == spec["patchedTree"], "restored source or product tree mismatch")
        date = "2000-01-01T00:00:00Z"
        identity = {f"GIT_{role}_{k}": v for role in ("AUTHOR", "COMMITTER")
                    for k, v in {"NAME": "Sobol", "EMAIL": "build@localhost", "DATE": date}.items()}
        head = git(dest, "commit-tree", tree, "-m", f"Rehydrate Sobol {doc['source']}", env=identity).decode().strip()
        git(dest, "checkout", "--force", "--quiet", "--detach", head)
        require(not git(dest, "status", "--porcelain"), "incomplete restored working tree")
        return {"source": doc["source"], "checkout": head, "sourceTree": tree, "productTree": spec["patchedTree"]}
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["export", "hydrate"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--mirror", type=Path, help="local T3 Git mirror with the locked commit")
    args = parser.parse_args()
    require(not args.output.resolve().is_relative_to(ROOT), "choose a new path outside the source tree")
    fn = export if args.action == "export" else hydrate
    print(json.dumps(fn(ROOT, args.output, args.mirror), indent=2))


if __name__ == "__main__":
    main()
