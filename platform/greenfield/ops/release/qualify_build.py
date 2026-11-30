#!/usr/bin/env python3
"""Exercise R1 packaging and a fail-closed unsigned assessment on an actual compiled Linux candidate."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from assemble import assemble
from assess import assess, canonical, require, sha
from component_stage import OC, NATIVE_OC, PACKAGE, T3, read_evidence, source_evidence


def exercise(demo, receipt):
    demo = demo.resolve(strict=True)
    pinned = source_evidence(demo, PACKAGE)
    components = read_evidence(pinned)
    source = demo / "source"
    with tempfile.TemporaryDirectory(dir=demo.parent) as scratch:
        root = Path(scratch)
        cli = source / "t3/apps/server/src/sobol/orgCli.ts"
        node = demo / "tools/node_modules/node-linux-x64/bin/node"
        def org(body):
            result = subprocess.run([node, cli, root/"fixture.sqlite"], input=canonical(body),
                                    capture_output=True, check=True, timeout=30)
            return json.loads(result.stdout)
        org({"op":"init", "branch":"release-fixture"})
        org({"op":"put", "branch":"release-fixture", "request":"add", "expected":0,
             "entity":{"key":"advisor","kind":"matryoshka","parent":None}})
        point = org({"op":"checkpoint","branch":"release-fixture","request":"freeze","expected":1})
        snapshot = org({"op":"export", "checkpoint":point["checkpoint"]})
        (root/"point.json").write_bytes(canonical(snapshot))
        scope = {"scope":"isolated one-matryoshka organization", "source":"release-fixture",
                 "criteria":"organization-fixture", "checkpoint":point["checkpoint"],
                 "externalResources":[], "activeProduction":False}
        (root/"scope.json").write_bytes(canonical(scope))
        # Independently eligible reviewers supply their own keys and signatures.
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",root/"producer.key"],check=True)
        subprocess.run(["openssl","pkey","-in",root/"producer.key","-pubout","-out",root/"producer.pub"],check=True)
        product_exe = NATIVE_OC if NATIVE_OC in components["qualifiedOutputs"] else OC
        inputs = {"candidateLock":pinned["candidate.lock.json"],"buildInventory":pinned["build-output.sha256"],
                  "buildInputsSBOM":pinned["build-inputs.cdx.json"],"t3Executable":source/T3,"openCodeExecutable":source/product_exe,
                  "config":pinned["worker-image.lock.json"],"reducer":source/"t3/apps/server/src/sobol/orgTime.ts",
                  "modelAndPermissions":pinned["native-a1.json"],"sourceCheckpoint":root/"point.json","migrationScope":root/"scope.json",
                  "runtimeClosure":demo/"runtime-closure.json"}
        desc = {"format":"sobol.release-inputs/v1","profile":scope["criteria"],"inputs":{k:str(p) for k,p in inputs.items()},
                "producerPublicKeys":["producer.pub"],"evidence":[],"receipts":[]}
        (root/"input.json").write_bytes(canonical(desc))
        assembled = assemble(root/"input.json", root/"bundle")
        tested = json.loads((demo/"offline-install.json").read_bytes())
        require(tested["verdict"]=="pass", "missing qualified offline runtime")
        subject = json.loads((root/"bundle/subject.json").read_bytes())
        require(tested["closure"]["anchor"]==subject["inputs"]["runtimeClosure"],"installed generation differs from dossier")
        for name, key in ((T3,"t3Executable"),(product_exe,"openCodeExecutable")):
            require(components["qualifiedOutputs"][name]==subject["inputs"][key], "dossier and native executable differ")
        trust = canonical({"format":"sobol.release-trust/v1","reviewers":{}})
        (root/"trust.json").write_bytes(trust)
        result = assess(root/"bundle",assembled["manifest"],root/"trust.json",sha(trust),scope["criteria"])
        require(result["decision"]=="hold" and len(result["missing"])==11 and not result["activated"],
                "incomplete engineering dossier was released")
        report = {"format":"sobol.unsigned-engineering-dossier-drill/v1","subject":subject,
                  "assessment":result,"sourceScope":scope, "nativeResultSha256":subject["inputs"]["modelAndPermissions"]}
        with receipt.open("xb") as output:
            output.write(canonical(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("demo",type=Path)
    parser.add_argument("new_receipt",type=Path)
    args = parser.parse_args()
    exercise(args.demo,args.new_receipt)
