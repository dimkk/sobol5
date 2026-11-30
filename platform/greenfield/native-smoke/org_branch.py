"""Owner-side evidence for a fresh native fork. Uses only T3's authenticated public commands."""
import json
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request

import worker_probe

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ops" / "organization"))
from workspace import materialize

MARK = "SOBOL_PORTABLE_NOTE_78"
def request(origin, bearer, command):
    route = urllib.request.Request(origin + "/api/sobol/v1/organization", data=json.dumps(command).encode(),
                                   headers={"Authorization":"Bearer " + bearer.decode(),"Content-Type":"application/json"})
    with urllib.request.urlopen(route,timeout=45) as rsp:
        return json.load(rsp)

def git_source(control):
    repo = control / "owner-source"
    repo.mkdir()
    subprocess.run(["git","init","-q",str(repo)], check=True)
    (repo/"source.mjs").write_text(worker_probe.APP)
    (repo/"build.mjs").write_text(worker_probe.BUILD)
    subprocess.run(["git","-C",str(repo),"add","--","source.mjs","build.mjs"],check=True)
    tree = subprocess.check_output(["git","-C",str(repo),"write-tree"],text=True).strip()
    return repo/".git", tree

def checkpoint(origin, bearer, worker_token, tree):
    do = lambda **cmd: request(origin,bearer,cmd)
    try:
        request(origin, worker_token.encode(), {"op":"init","branch":"forbidden"})
    except urllib.error.HTTPError as err:
        if err.code != 403: raise
    else:
        raise ValueError("worker principal reached organization commands")
    do(op="init",branch="base")
    order={"kind":"order","key":"work","parent":None,"links":[],"refs":[],"model":"inert"}
    do(op="put",branch="base",expected=0,request="order",entity=order)
    do(op="put",branch="base",expected=1,request="workspace",
       entity={"kind":"workspace","key":"files","parent":"work","refs":[{"kind":"workspace-tree","oid":tree}]})
    do(op="put",branch="base",expected=2,request="note",
       entity={"kind":"message","key":"note","parent":"work","text":MARK})
    source = do(op="view",branch="base",root="work")
    point=do(op="checkpoint",branch="base",request="cut",root="work")
    do(op="fork",branch="alt",request="fork",checkpoint=point["checkpoint"])
    do(op="put",branch="alt",request="child-model",expected=0,entity={**order,"model":"inert-alt"})
    child=do(op="view",branch="alt",root="work")
    src_id=next(e["id"] for e in source["entities"] if e["kind"]=="order")
    dst_id=next(e["id"] for e in child["entities"] if e["kind"]=="order")
    src_workspace=next(e["id"] for e in source["entities"] if e["kind"]=="workspace")
    dst_workspace=next(e["id"] for e in child["entities"] if e["kind"]=="workspace")
    if src_id==dst_id or src_workspace==dst_workspace:
        raise ValueError("fork reused organization instance identity")
    return {"checkpoint":point["checkpoint"],"sourceOrder":src_id,"childOrder":dst_id,
            "sourceWorkspace":src_workspace,"childWorkspace":dst_workspace,"tree":tree}

def workers(cleanup, control, git_dir, data):
    original=cleanup.enter_context(worker_probe.isolated(data["sourceOrder"]))
    child=cleanup.enter_context(worker_probe.isolated(data["childOrder"]))
    if original[0]==child[0]: raise ValueError("fork reused the worker")
    for name,binding in (("source",original),("child",child)):
        materialize(git_dir,data["tree"],binding[0],binding[1],1,control/(name+".receipt"))
    def check_original():
        worker_probe.cli("exec",*original,"--","test","!","-e","dist")
        if worker_probe.cli("exec",*original,"--","cat","source.mjs") != worker_probe.APP.rstrip():
            raise ValueError("child altered source workspace")
    return child,check_original,original

def live_seal(cleanup, control, git_dir, origin, bearer, source_binding, child_binding):
    from seal import seal
    do=lambda cmd:request(origin,bearer,cmd)
    at=do({"op":"view","branch":"alt"})["at"]
    args=(do,git_dir,control/"seals","alt","work","files",child_binding[0],1,at,"native-seal")
    saved=seal(*args)
    if saved!=seal(*args) or saved["observedTools"]<1:
        raise ValueError("native seal retry lost an admitted workspace action")
    recipe=do({"op":"export","checkpoint":saved["checkpoint"]})
    ws=next(e for e in recipe["entities"] if e["kind"]=="workspace")
    if ws["refs"]!=[{"kind":"workspace-tree","oid":saved["tree"]}]:
        raise ValueError("checkpoint lost the exact stopped worker Git tree")
    do({"op":"fork","branch":"after-seal","request":"fork-seal","checkpoint":saved["checkpoint"]})
    target=do({"op":"view","branch":"after-seal","root":"work","scope":"self"})
    order=next(e["id"] for e in target["entities"] if e["key"]=="work")
    recipient=cleanup.enter_context(worker_probe.isolated(order))
    materialize(git_dir,saved["tree"],recipient[0],order,1,control/"restored-seal.receipt")
    if worker_probe.cli("exec",*recipient,"--","cat","branch.txt")!="child":
        raise ValueError("fork did not restore the worker's modified product")
    if worker_probe.cli("exec",*source_binding,"--","cat","branch.txt")!="source":
        raise ValueError("sealing child disturbed running source")
    return {**saved,"restoredWorkspaceOrder":order,"restoredProduct":"child","sourceProduct":"source"}
