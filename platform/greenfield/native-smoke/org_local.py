"""Qualify one real CPU response on an alternative organization and its own private provider instance."""
import base64
import hashlib
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import uuid
import urllib.error

import org_branch
import worker_probe
from workspace import materialize

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/"production-repair"))
from open_weight import LocalInference, MODEL, PINS


def stop(server):
    if server.poll() is None:
        os.killpg(server.pid,signal.SIGTERM)
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(server.pid,signal.SIGKILL)
            server.wait()


def check(cleanup, model_directory, known_parent, earlier, origin, bearer, control, git_dir,
          base, env, cli, server, launch, t3, node):
    do=lambda **c: org_branch.request(origin,bearer,c)
    # The cut predates the first parent action. Both executions therefore share the same initial work.
    do(op="fork",branch="cpu-fork",request="cpu-fork",checkpoint=earlier)
    do(op="put",branch="cpu-fork",request="choose-cpu",expected=0,
       entity={"kind":"order","key":"work","model":MODEL})
    view=do(op="view",branch="cpu-fork",root="work",scope="self")
    order=next(e["id"] for e in view["entities"] if e["kind"]=="order" and e["key"]=="work")
    space=next(e for e in view["entities"] if e["kind"]=="workspace")
    tree=space["refs"][0]["oid"]
    if order==known_parent["childOrder"]:
        raise ValueError("CPU fork reused its parent's work-order instance")
    worker=cleanup.enter_context(worker_probe.isolated(order))
    receipt=control/"cpu-workspace.json"
    materialized=materialize(git_dir,tree,worker[0],order,1,receipt)
    provider="sobol-cpu-fork"
    thread=str(uuid.uuid4())
    project=control/"cpu-project"
    subprocess.run(["git","init","-q",str(project)],check=True)
    with LocalInference(model_directory,control/"cpu-scope") as model:
        intent={"commandId":str(uuid.uuid4()),"workOrderId":order,"threadId":thread,"providerInstanceId":provider,
            "generation":1,"workerId":worker[0],"criteriaDigest":hashlib.sha256(b"one physical scoped CPU response").hexdigest(),
            "artifactDigest":hashlib.sha256(b"synthetic selected checkpoint").hexdigest(),"fixtureUrl":model.url,
            "maxModelAttempts":2,"allowedCommands":[]}
        fresh=control/"cpu-fresh.json"
        fresh.write_bytes(json.dumps(intent).encode())
        grants=control/"cpu-provider-grants"
        opt={**os.environ,"SOBOL_LOCAL_MODEL":MODEL}
        subprocess.run([sys.executable,str(BASE/"ops"/"organization"/"grant.py"),str(grants),MODEL,
                        str(fresh),"--workspace-receipt",str(receipt)],env=opt,check=True,capture_output=True)
        cfg=json.loads(env["OPENCODE_CONFIG_CONTENT"])
        models=cfg["providers"]["sobol-fixture"]["models"]
        if "inert" not in models: models["inert"]=models.pop("inert-alt")
        model.configure(cfg)
        # This probe has no edit permission. The only productive capability being qualified here is inference.
        cfg["permissions"]=[p for p in cfg["permissions"] if p["action"]!="replaceLine"]
        witness=control/"scoped-cpu-wire.jsonl"
        stop(server)
        for key in ("SOBOL_A1_INTENT","SOBOL_WORKER_TOKEN","SOBOL_WORK_ORDER_ID","SOBOL_GENERATION","SOBOL_ORG_WORKSPACE_RECEIPT"):
            env.pop(key,None)
        env.update(SOBOL_LOCAL_MODEL=MODEL,SOBOL_LOCAL_MODEL_WITNESS=str(witness),
                   SOBOL_ORG_GRANTS_DIR=str(grants),OPENCODE_CONFIG_CONTENT=json.dumps(cfg))
        settings=base/"userdata"/"settings.json"
        settings.write_text(json.dumps({"providerInstances":{"opencode":{"driver":"opencode","enabled":False,"config":{}},
                        provider:{"driver":"opencode","enabled":True,"config":{"binaryPath":str(cli)}}}}))
        owner=launch()
        try:
            for _ in range(160):
                if owner.poll() is not None: raise ValueError("T3 stopped reopening the scoped CPU grant")
                try:
                    if do(op="view",branch="cpu-fork",root="work")["branch"]=="cpu-fork": break
                except (OSError,urllib.error.URLError): time.sleep(.5)
            else: raise ValueError("CPU fork owner did not reopen")
            result=control/"cpu-projection.json"
            rpc=subprocess.run([node,str(control/"rpc.mjs"),origin,str(project),thread,str(result),
                  "Answer the question directly without tools, using one word. What colour is a clear daytime sky?",MODEL,provider],
                  cwd=t3,env=env,input=bearer,capture_output=True,timeout=300)
            if rpc.returncode or not result.is_file() or not witness.is_file():
                raise ValueError("no completed native CPU reply with a physical wire witness")
            projected=json.loads(result.read_bytes())
            with sqlite3.connect((base/"userdata/statev2.sqlite").as_uri()+"?mode=ro",uri=True) as db:
                binding=db.execute("SELECT run_id,native_session_id,provider_instance_id,max_model_attempts FROM sobol_bindings WHERE work_order_id=?",(order,)).fetchone()
                parent_binding=db.execute("SELECT worker_id FROM sobol_bindings WHERE work_order_id=?",(known_parent["childOrder"],)).fetchone()
                cpu_binding=db.execute("SELECT worker_id,generation FROM sobol_bindings WHERE work_order_id=?",(order,)).fetchone()
                attempts=db.execute("SELECT attempt_id,body_digest,model,endpoint,state,input_tokens,output_tokens,pricing_profile FROM sobol_model_attempts WHERE work_order_id=? ORDER BY rowid",(order,)).fetchall()
                effects=db.execute("SELECT count(*) FROM sobol_tool_reservations WHERE work_order_id=?",(order,)).fetchone()[0]
            if not binding or binding[0]!=projected["runId"] or binding[2]!=provider or binding[3]!=2 or effects:
                raise ValueError("CPU reply did not come from the newly issued scoped grant")
            if (not parent_binding or cpu_binding!=(worker[0],1) or parent_binding[0]==cpu_binding[0] or
                    materialized["tree"]!=tree or materialized["workerId"]!=cpu_binding[0] or
                    materialized["workOrderId"]!=order or space["id"]==known_parent["childWorkspace"]):
                raise ValueError("CPU child shares a worker/workspace or uses a different materialization")
            wires=[json.loads(l) for l in witness.read_text().splitlines()]
            if not 1<=len(wires)==len(attempts)<=binding[3]:
                raise ValueError("CPU physical requests disagree with the bounded ledger")
            for event,(attempt,digest,model_name,endpoint,state,inp,out,pricing) in zip(wires,attempts):
                body=base64.b64decode(event["body"],validate=True)
                decoded=json.loads(body)
                messages=json.dumps(decoded["messages"])
                if (event["attemptID"]!=attempt or hashlib.sha256(body).hexdigest()!=digest or decoded["model"]!=MODEL
                        or model_name!=MODEL or endpoint!=model.url or state!="settled" or not inp or not out
                        or pricing!="local-open-weight-v1" or org_branch.MARK not in messages or org_branch.ARCHIVE_ONLY in messages):
                    raise ValueError("scoped CPU wire, pricing, context or executed weight/model identity mismatch")
            parent=do(op="view",branch="alt",root="work",scope="self")
            if next(e["model"] for e in parent["entities"] if e["key"]=="work")!="inert-alt":
                raise ValueError("CPU fork altered its source model")
            return {"sourceModel":"inert-alt","sourceOrder":known_parent["childOrder"],"sharedPoint":earlier,
                    "childModel":MODEL,"childOrder":order,"nativeSession":binding[1],"providerInstance":provider,
                    "runtimeAndWeightSha256":PINS,"attemptIds":[r[0] for r in attempts],"wireSha256":[r[1] for r in attempts],
                    "inputTokens":sum(r[5] for r in attempts),"outputTokens":sum(r[6] for r in attempts),
                    "sourceWorkerId":parent_binding[0],"childWorkerId":cpu_binding[0],"generation":cpu_binding[1],
                    "sourceWorkspaceId":known_parent["childWorkspace"],"childWorkspaceId":space["id"],
                    "workspaceTree":tree,"workspaceContentDigest":materialized["contentDigest"],
                    "pricingProfile":"local-open-weight-v1","endpointClass":"numeric-loopback","settled":len(attempts),
                    "physicalContextChecked":True,"externalInference":False,"productActions":effects}
        finally:
            stop(owner)
