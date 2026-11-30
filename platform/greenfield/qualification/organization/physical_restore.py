"""Independent offline recovery of a checkpoint and actual files produced by the compiled native turn."""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

BASE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(BASE/"ops"/"organization"))
sys.path.insert(0,str(BASE/"native-smoke"))
import portable
import worker_probe
from workspace import materialize
from qualify import runner_fingerprint


def publish(do, repo, directory, saved, source_order):
    root=Path(directory)
    root.mkdir(mode=0o700)
    snapshot=do({"op":"export","checkpoint":saved["checkpoint"]})
    with tempfile.TemporaryDirectory() as tmp:
        checkpoint=Path(tmp)/"checkpoint.json"
        checkpoint.write_bytes(portable.canonical(snapshot))
        record=portable.pack(checkpoint,repo,root/"organization.sobol")
    manifest={"schema":"sobol.physical-cross-host.v1",**record,"tree":saved["tree"],
              "sourceOrder":source_order,"publicBuildFixture":"sobol-answer-42",
              "sourceRunner":runner_fingerprint()}
    (root/"manifest.json").write_bytes(portable.canonical(manifest))
    return {"bundleSha256":record["bundleSha256"],"checkpointDigest":record["checkpointDigest"],
            "manifestSha256":hashlib.sha256((root/"manifest.json").read_bytes()).hexdigest()}


def restore(directory, expected, t3, *, compiled=False):
    directory=Path(directory)
    raw=(directory/"manifest.json").read_bytes()
    if len(raw)>4096 or hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError("producer manifest digest mismatch")
    m=json.loads(raw)
    if m["schema"]!="sobol.physical-cross-host.v1" or m["publicBuildFixture"]!="sobol-answer-42":
        raise ValueError("unsupported physical transfer profile")
    if runner_fingerprint()==m["sourceRunner"]:
        raise ValueError("a separately allocated receiver runner is required")
    with tempfile.TemporaryDirectory() as temp, contextlib.ExitStack() as cleanup:
        control=Path(temp)
        repo=control/"owner.git"
        subprocess.run(["git","init","--bare","-q",str(repo)],check=True)
        a=SimpleNamespace(t3=t3,node="node",database=control/"fixture.sqlite",server=None,token_fd=None,
             git_repo=repo,bundle=directory/"organization.sobol",expected_sha256=m["bundleSha256"],
             branch="received",request="independent-host")
        if compiled:
            import receiving_writer
            proof, view, writer = receiving_writer.restore(a, control)
        else:
            proof=portable.restore_native(a)
            if portable.restore_native(a)!=proof:
                raise ValueError("portable import failed to recover the same checkpoint after retry")
            view=portable.native(a,{"op":"view","branch":"received","root":"work","scope":"self"})
            writer = {"transport":"native offline fixture SQLite"}
        if proof["checkpointDigest"]!=m["checkpointDigest"]:
            raise ValueError("receiver restored a different checkpoint")
        order=next(e for e in view["entities"] if e["key"]=="work" and e["kind"]=="order")
        files=next(e for e in view["entities"] if e["key"]=="files" and e["kind"]=="workspace")
        if order["id"]==m["sourceOrder"] or files["refs"]!=[{"kind":"workspace-tree","oid":m["tree"]}]:
            raise ValueError("wrong restored order identity or Git tree")
        worker=cleanup.enter_context(worker_probe.isolated(order["id"]))
        materialized=materialize(repo,m["tree"],worker[0],order["id"],1,control/"workspace.receipt")
        branch=worker_probe.cli("exec",*worker,"--","cat","branch.txt")
        if branch!="child":
            raise ValueError("restored physical tree lacks the native child's modified file")
        result=worker_probe.observe(worker,"sobol-forbidden-marker")
        return {"schema":"sobol.physical-cross-host-receipt.v1","checkpointDigest":m["checkpointDigest"],
                "manifestSha256":expected,"bundleSha256":m["bundleSha256"],"tree":m["tree"],
                "newOrder":order["id"],"originOrder":order["origin"],"distinctHost":True,
                "workspaceReceipt":materialized,"recoveredProduct":result,"branchFile":branch,"writer":writer,
                "inferenceRequests":0,"authorityImported":False}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--manifest-sha256",required=True)
    p.add_argument("--t3",type=Path,required=True)
    p.add_argument("--receipt",type=Path,required=True)
    p.add_argument("--compiled-owner",action="store_true",help="import twice through a restarted compiled T3 owner")
    a=p.parse_args()
    a.receipt.write_text(json.dumps(restore(a.input,a.manifest_sha256,a.t3,compiled=a.compiled_owner),sort_keys=True,indent=2)+"\n")
