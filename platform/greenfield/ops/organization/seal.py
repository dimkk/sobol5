"""Stop a scoped worker at a native pause, pin its actual workspace and create a checkpoint."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tempfile

from grant import protected
from workspace import checkout

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "acceptance"))
from freeze import canonical, freeze_worker


def git_tree(repo, entries):
    """Construct the exact supported Git tree without a working directory, index or filters."""
    env = {"PATH":os.environ["PATH"], "GIT_CONFIG_GLOBAL":"/dev/null","GIT_CONFIG_NOSYSTEM":"1",
           "GIT_NO_LAZY_FETCH":"1","GIT_ALLOW_PROTOCOL":"","GIT_NO_REPLACE_OBJECTS":"1"}
    def git(args, data):
        return subprocess.check_output(["git","--git-dir",str(repo),"-c","core.hooksPath=/dev/null",*args],
                                       input=data,env=env,timeout=60).strip().decode("ascii")
    tree = {}
    for path, e in sorted(entries.items()):
        parts = PurePosixPath(path).parts
        if not parts or path.startswith("/") or any(q in (".","..",".git","") for q in path.split("/")):
            raise ValueError("unsupported frozen path")
        parent = tree
        for q in parts[:-1]:
            parent = parent[q]
        if e["type"] == "directory":
            parent[parts[-1]] = {}
        elif e["type"] == "file":
            body = base64.b64decode(e["base64"], validate=True)
            mode = "100755" if e["executable"] else "100644"
            parent[parts[-1]] = (mode,git(["hash-object","-w","--stdin"],body))
        else:
            raise ValueError("unsupported frozen entry")
    def write(node):
        entries = []
        for name, value in node.items():
            if isinstance(value,dict):
                mode,kind,oid = "040000","tree",write(value)
            else:
                mode,oid = value
                kind = "blob"
            entries.append((mode+" "+kind+" "+oid+"\t"+name).encode()+b"\0")
        return git(["mktree","-z"],b"".join(entries))
    oid = write(tree)
    # Use the actual continuation reader to verify all bytes and executable bits are supported.
    restored = checkout(repo, oid)
    actual = {f["name"]:(f["mode"]=="100755",f["data"]) for f in restored}
    expected = {name:(e["executable"],e["base64"]) for name,e in entries.items() if e["type"]=="file"}
    if actual != expected:
        raise ValueError("frozen workspace Git round trip differs")
    return oid


def attest(directory, receipt):
    protected(directory,directory=True)
    cmd=receipt["command"]
    target=directory/(hashlib.sha256(canonical([cmd["branch"],cmd["request"]])).hexdigest()+".json")
    data=canonical(receipt)
    with tempfile.NamedTemporaryFile(dir=directory) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name,target)
        except FileExistsError:
            if protected(target).read_bytes()!=data:
                raise ValueError("request already has a different frozen workspace")
    fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def seal(do, repo, directory, branch, order, workspace, worker, generation, expected, request):
    # Request and revision are supplied by caller so a crash after pause can reuse the exact command.
    directory=Path(directory)
    if not directory.is_absolute() or not request or len(request)>137:
        raise ValueError("absolute owner seal directory and bounded request ID required")
    protected(directory,directory=True)
    paused=do({"op":"pause","branch":branch,"root":order,"scope":"self","expected":expected,"request":request+".pause"})
    view=do({"op":"view","branch":branch,"root":order,"scope":"self"})
    work=next(e["id"] for e in view["entities"] if e["key"]==order and e["kind"]=="order")
    with tempfile.TemporaryDirectory() as temp:
        frozen=freeze_worker(worker,work,str(generation),temp)
        data=(Path(temp)/(frozen+".json")).read_bytes()
        if hashlib.sha256(data).hexdigest()!=frozen:
            raise ValueError("frozen worker digest mismatch")
        snapshot=json.loads(data)
        if snapshot["format"]!="sobol.snapshot.v1":
            raise ValueError("unsupported frozen worker snapshot")
        tree=git_tree(repo,snapshot["entries"])
    cmd={"op":"seal","branch":branch,"order":order,"workspace":workspace,"request":request,
         "expected":paused["at"],"observedWorker":worker,"generation":generation,"ref":{"kind":"workspace-tree","oid":tree}}
    attest(directory,{"schema":"sobol.host-seal.v1","frozenDigest":frozen,"command":cmd})
    sealed=do(cmd)
    return {"checkpoint":sealed["checkpoint"],"tree":tree,"frozenDigest":frozen,"at":sealed["at"],
            "observedTools":sealed["observedTools"],"watermark":sealed["watermark"]}


def resume(do, repo, directory, branch, order, request, expected):
    # Proof is from the same scoped host freeze. It identifies the original physical process,
    # not a portable checkpoint sharing the same logical order name.
    from workspace import materialize
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"worker"))
    import worker as controller
    directory=Path(directory)
    protected(directory,directory=True)
    name=hashlib.sha256(canonical([branch,request])).hexdigest()+".json"
    att=json.loads(protected(directory/name).read_bytes())
    cmd=att["command"]
    if cmd["op"]!="seal" or cmd["branch"]!=branch or cmd["order"]!=order or cmd["request"]!=request:
        raise ValueError("seal proof does not select this order")
    sealed=do(cmd)
    view=do({"op":"view","branch":branch,"root":order,"scope":"self"})
    work=next(e["id"] for e in view["entities"] if e["kind"]=="order" and e["key"]==order)
    ws=next(e for e in view["entities"] if e["key"]==cmd["workspace"])
    if ws["refs"]!=[{"kind":"workspace-tree","oid":sealed["tree"]}]:
        raise ValueError("working tree changed since host seal")
    unpause={"op":"resume","branch":branch,"root":order,"scope":"self","expected":expected,"request":request+".resume"}
    if view["at"]!=expected or {"root":order,"scope":"self"} not in view["paused"]:
        # Only SQLite can acknowledge a retry of the exact past resume in this case.
        if view["at"]<=expected:
            raise ValueError("worker does not have the selected pause at that revision")
        return do(unpause)
    controller.local_rootless()
    ref=cmd["observedWorker"]
    generation=str(cmd["generation"])
    controller.checked_container(ref,work,generation)
    with tempfile.TemporaryDirectory() as temp:
        if freeze_worker(ref,work,generation,temp)!=att["frozenDigest"]:
            raise ValueError("worker drifted after the captured cut")
    reopened=controller.start(work,generation,controller.locked_image()[1])
    if reopened!=ref:
        raise ValueError("sealed native worker changed identity")
    materialize(repo,sealed["tree"],ref,work,cmd["generation"],directory/(name+".resume"))
    return do(unpause)

def main():
    from portable import native, read_token
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server",required=True)
    parser.add_argument("--token-fd",type=int,required=True)
    parser.add_argument("--git-dir",required=True,type=Path)
    parser.add_argument("--attestations",required=True,type=Path)
    for name in ("branch","order","workspace","worker","request"):
        parser.add_argument(name)
    parser.add_argument("generation",type=int)
    parser.add_argument("expected",type=int)
    a=parser.parse_args()
    a.database=None
    token=read_token(a.token_fd)
    do=lambda command:native(a,command,bearer=token)
    result=seal(do,a.git_dir,a.attestations,a.branch,a.order,a.workspace,a.worker,a.generation,a.expected,a.request)
    print(json.dumps(result,sort_keys=True))

if __name__=="__main__":
    main()
