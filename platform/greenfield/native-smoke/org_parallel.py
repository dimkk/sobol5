"""Two independent real native T3 provider instances, each with a scoped grant and worker."""
import concurrent.futures
import json
import os
import sqlite3
import subprocess
import threading
import uuid

from grant import issue
from fixture import BUILD_CMD, LocalModel
import worker_probe

def private_file(path, data):
    with open(path, "x", opener=lambda name,flags: os.open(name,flags,0o600)) as stream:
        json.dump(data,stream)

class Pair:
    def __init__(self, cleanup, control, origin_worker, child_worker, intent, child_model, env, cli, settings, home=None):
        self.control = control
        self.home = home
        if home:
            child_model.home_observer = home.observe
            env["SOBOL_HOME_ROUTE_POLICY"] = str(home.policy_path)
        self.source = LocalModel(build=True)
        cleanup.enter_context(self.source)
        threading.Thread(target=self.source.serve_forever,daemon=True).start()
        cleanup.callback(self.source.shutdown)
        self.barrier = threading.Barrier(2)
        self.source.ready_barrier = child_model.ready_barrier = self.barrier
        self.source.model_name = "inert"
        self.source.required_context = origin_worker[1]
        child_model.required_context = child_worker[1]
        self.source.build_command = BUILD_CMD + " && printf source > branch.txt"
        child_model.build_command = BUILD_CMD + " && printf child > branch.txt"
        self.source_intent = {**intent,"commandId":str(uuid.uuid4()),"providerInstanceId":"sobol-source",
                "threadId":str(uuid.uuid4()),"fixtureUrl":self.source.url, "workOrderId":origin_worker[1],
                "workerId":origin_worker[0],"allowedCommands":[self.source.build_command]}
        intent["maxModelAttempts"] += 1  # reserve one within the original grant for the post-seal run
        intent.update(providerInstanceId="sobol-alternative",allowedCommands=[child_model.build_command])
        self.source_worker = origin_worker
        self.child_worker = child_worker
        self.source_project = control / "source-project"
        self.source_project.mkdir()
        subprocess.run(["git","init","-q",str(self.source_project)],check=True)
        directory = control / "provider-grants"
        directory.mkdir(mode=0o700)
        for key in ("SOBOL_A1_INTENT","SOBOL_WORK_ORDER_ID","SOBOL_WORKER_TOKEN","SOBOL_GENERATION","SOBOL_ORG_WORKSPACE_RECEIPT"):
            env.pop(key,None)
        env["SOBOL_ORG_GRANTS_DIR"] = str(directory)
        native_settings = {"opencode":{"driver":"opencode","enabled":False,"config":{"binaryPath":str(cli)}}}
        for name,grant,model in (("source",self.source_intent,self.source), ("child",intent,child_model)):
            provider = grant["providerInstanceId"]
            fresh = {k:v for k,v in grant.items() if k != "credentialDigest"}
            issue(directory, model.model_name, fresh, json.loads((control/(name+".receipt")).read_bytes()),
                  home_delivery=home.delivery(name,fresh,model.model_name) if home else None)
            native_settings[provider]={"driver":"opencode","enabled":True,"config":{"binaryPath":str(cli)}}
        tmp_settings = control / "provider-settings.json"
        private_file(tmp_settings, {"providerInstances":native_settings})
        os.replace(tmp_settings,settings)

    def run(self, node, rpc, origin, cwd, env, bearer, child_project, child_intent, child_result):
        self.source_result = self.control/"source-result.json"
        def dispatch(project,intent,model,result):
            return subprocess.run([node,str(rpc),origin,str(project),intent["threadId"],str(result),
                       "SOBOL_A1_FIXTURE: build the scoped product.",model,intent["providerInstanceId"],str(self.control)],
                       cwd=cwd,env=env,input=bearer,capture_output=True,timeout=170)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            src=pool.submit(dispatch,self.source_project,self.source_intent,"inert",self.source_result)
            dst=pool.submit(dispatch,child_project,child_intent,"inert-alt",child_result)
            self.source_rpc = src.result()
            child=dst.result()
        if self.source_rpc.returncode:
            raise ValueError("source native turn failed: "+str(self.source.last_error or "no matching native completion"))
        return child

    def evidence(self, base, child_model, child_proof, verify):
        source_proof=verify(base,self.source_intent,json.loads(self.source_result.read_text()),self.source)
        a,b=self.source.first_request,child_model.first_request
        if not a or not b or not max(a[0],b[0]) <= min(a[1],b[1]):
            raise ValueError("physical model requests never overlapped")
        if source_proof["binding"]["native_session_id"]==child_proof["binding"]["native_session_id"]:
            raise ValueError("two branches reused a native session")
        for binding, expected in ((self.source_worker,"source"),(self.child_worker,"child")):
            if worker_probe.cli("exec",*binding,"--","cat","branch.txt")!=expected:
                raise ValueError("native product wrote into another branch's workspace")
        return {"sourceBinding":source_proof["binding"],"childBinding":child_proof["binding"],
                "sourceModel":self.source.model_name,"sourcePhysicalRequests":len(self.source.bodies),
                "childModel":child_model.model_name,"childPhysicalRequests":len(child_model.bodies),
                "sourceFirstRequestNs":a,"childFirstRequestNs":b,
                "maxObservedConcurrentPhysicalRequests":2, "writerProcessesDuringBothTurns":1,
                "sourceProduct":"source","childProduct":"child","sharedAuthority":False}

    def continue_sealed(self, node, rpc, origin, cwd, env, bearer, base, git_dir, project, child, model, binding):
        from org_branch import request
        from seal import resume
        def do(cmd):
            if cmd["op"]=="resume":
                other=request(origin,bearer,{"op":"view","branch":"alt"})
                request(origin,bearer,{"op":"put","branch":"alt","request":"independent-order-before-resume","expected":other["at"],
                                       "entity":{"kind":"order","key":"sibling-order","state":"working"}})
            return request(origin,bearer,cmd)
        resumed=resume(do,git_dir,self.control/"seals","alt","work","native-seal")
        if resumed.get("paused") is not False:
            raise ValueError("native order remained paused")
        model.expected_attempts+=1
        model.resume_ready=True
        result=self.control/"resumed-turn.json"
        turn=subprocess.run([node,str(rpc),origin,str(project),child["threadId"],str(result),
            "SOBOL_CONTINUE_EXISTING: verify the sealed result.", "inert-alt", child["providerInstanceId"],"",binding["run_id"]],
            cwd=cwd,env=env,input=bearer,capture_output=True,timeout=170)
        if turn.returncode or not getattr(model,"resume_observed",False):
            raise ValueError("resumed native turn did not reach its physical model: "+str(model.last_error or "no qualifying model reply"))
        new=json.loads(result.read_bytes())
        with sqlite3.connect((base/"userdata/statev2.sqlite").as_uri()+"?mode=ro",uri=True) as db:
            orders=db.execute("SELECT max_model_attempts,native_session_id FROM sobol_bindings WHERE work_order_id=?", (child["workOrderId"],)).fetchall()
            row=db.execute("SELECT count(*),count(DISTINCT session_id) FROM sobol_model_attempts WHERE work_order_id=? AND state='settled'", (child["workOrderId"],)).fetchone()
            subsequent=db.execute("SELECT count(*) FROM orchestration_command_receipts WHERE aggregate_id=? AND command_type='sobol.continue' AND status='accepted'", (new["runId"],)).fetchone()[0]
        if new["runId"]==binding["run_id"] or orders!=[(child["maxModelAttempts"],binding["native_session_id"])] or row!=(model.expected_attempts,1) or subsequent!=1:
            raise ValueError("continuation lost its original session, grant or cumulative budget")
        return {"previousRun":binding["run_id"],"newRun":new["runId"],"nativeSession":binding["native_session_id"],
                "physicalRequestsAcrossRuns":row[0],"originalMaxAttempts":child["maxModelAttempts"],"sameWorker":child["workerId"]}
