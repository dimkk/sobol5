"""Build the stock native CLI and restore the sealed engineering source index."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "recovery"))
from native_inference import verify


def build(sources, lock_path, receipt_path):
    sources = sources.resolve()
    oc = sources / "opencode"
    src = json.loads(lock_path.read_bytes())["sources"]["opencode"]
    pin, base_tree, patched = src["commit"], src["productProfile"]["tree"], src["patchedTree"]
    dependency = src["dependencyLock"]
    dest = sources / "opencode-native"
    def git(*args):
        return subprocess.check_output(["git","-c","core.hooksPath=/dev/null","-C",oc,*args],text=True).strip()
    if (dest.exists() or dest.is_symlink() or receipt_path.exists() or git("rev-parse","HEAD") != pin
            or git("rev-parse",pin+"^{tree}") != base_tree or git("write-tree") != patched):
        raise ValueError("expected a newly prepared, locked OpenCode build checkout")
    git("diff-files","--quiet","--")
    # Both binaries share this pinned dependency installation. The protected
    # profile changes tracked engine sources only, so each build sees its own
    # complete source tree with the same workspace-relative package links.
    try:
        git("read-tree","--reset","-u",pin)
        got = hashlib.sha256((oc/dependency["path"]).read_bytes()).hexdigest()
        if got != dependency["sha256"] or git("write-tree") != base_tree:
            raise ValueError("native OpenCode dependency/source mismatch")
        subprocess.run(["bun","install","--frozen-lockfile"],cwd=oc,check=True)
        subprocess.run(["bun","run","script/build.ts","--single","--skip-install","--skip-web-ui","--outdir="+str(dest)],
                       cwd=oc/"packages/cli",check=True,env={**os.environ,"OPENCODE_CHANNEL":"sobol","OPENCODE_VERSION":"2.4.3"})
        git("diff-files","--quiet","--")
        result = verify(dest / "cli-linux-x64/bin/opencode")
        result.update({"upstreamCommit":pin,"upstreamTree":base_tree,"dependencyLockSha256":got})
        receipt_path.write_text(json.dumps(result,sort_keys=True)+"\n")
    finally:
        git("read-tree","--reset","-u",patched)
        if git("write-tree") != patched:
            raise ValueError("protected engine source was not restored")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("sources","lock","receipt"):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    build(args.sources,args.lock,args.receipt)
