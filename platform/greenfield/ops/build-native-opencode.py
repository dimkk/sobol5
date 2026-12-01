"""Build the pinned native product CLI and restore the separate engineering source index."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "recovery"))
from native_inference import verify
from native_admission_smoke import verify as verify_admission


def build(sources, lock_path, receipt_path):
    sources = sources.resolve()
    oc = sources / "opencode"
    src = json.loads(lock_path.read_bytes())["sources"]["opencode"]
    profile = src["productProfile"]
    pin, base_tree, patched = src["commit"], profile["tree"], src["patchedTree"]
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
        if profile["kind"] != "upstream-native-physical-admission" or not profile.get("patches"):
            raise ValueError("missing mandatory product-profile admission patch")
        for patch in profile["patches"]:
            path = (lock_path.parent / patch["path"]).resolve(strict=True)
            if not path.is_relative_to((lock_path.parent / "patches/opencode-native").resolve()) or hashlib.sha256(path.read_bytes()).hexdigest() != patch["sha256"]:
                raise ValueError("invalid product admission patch path or digest")
            git("apply","--index","--whitespace=error-all",str(path))
        if git("write-tree") != profile["patchedTree"]:
            raise ValueError("native product source differs from its exact reconstructed tree")
        subprocess.run(["bun","install","--frozen-lockfile"],cwd=oc,check=True)
        subprocess.run(["bun","test","test/session/native-browser-catalog.test.ts","test/session/native-bounded-tool.test.ts"],
                       cwd=oc/"packages/core",check=True)
        wire_test = lock_path.parent / "qualification/handoff2/independent/native_work_plan_transport.test.mjs"
        subprocess.run(["node","--test",str(wire_test.resolve())],check=True,
                       env={**os.environ,"SOBOL_NATIVE_PLAN_SOURCE":str(oc/"packages/core/src/session/managed-plan.ts")})
        subprocess.run(["bun","run","script/build.ts","--single","--skip-install","--skip-web-ui","--outdir="+str(dest)],
                       cwd=oc/"packages/cli",check=True,env={**os.environ,"OPENCODE_CHANNEL":"sobol","OPENCODE_VERSION":"2.4.3"})
        git("diff-files","--quiet","--")
        binary = dest / "cli-linux-x64/bin/opencode"
        result = verify(binary)
        result["physicalAdmission"] = verify_admission(binary)
        result.update({"upstreamCommit":pin,"upstreamTree":base_tree,"productTree":profile["patchedTree"],
                       "patches":profile["patches"],"dependencyLockSha256":got})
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
