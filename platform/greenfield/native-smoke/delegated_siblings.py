"""Physical qualification of two sibling work orders under one native T3 writer."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import base64
import threading
import uuid

from fixture import LocalModel
from org_branch import request
from org_parallel import private_file
from grant import issue
from workspace import materialize
import worker_probe

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "acceptance"))
import freeze
import verify

BRANCH = "physical-studio"
JOBS = {"left": (5, "R"), "right": (7, "RRR")}
CRITERIA_FILE = PACKAGE / "acceptance/fixtures/criteria.json"
GENERATOR = b"""import fs from 'node:fs';
const width=Number(process.argv[2]);
if (![5,7].includes(width)) throw Error('unexpected synthetic width');
const wall='#'.repeat(width);
fs.mkdirSync('levels');
fs.writeFileSync('levels/first.xsb',[wall,'#@$'+' '.repeat(width-5)+'.#',wall,''].join('\\n'));
console.log('SOBOL_BUILD_OK');
"""


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def brief(width):
    return f"Generate a closed one-box corridor of width {width}, player at column 2, goal at the last interior cell."


class LevelModel(LocalModel):
    def __init__(self, key):
        super().__init__(build=True, record_plan=True)
        width = JOBS[key][0]
        self.build_command = f"node produce.mjs {width}"
        self.plan = {"steps": [{"text": brief(width), "verify": "Solve the exact frozen corridor and check its width."}]}

    def plan_step(self, body, ignored):
        return super().plan_step(body, self.plan)


class SiblingTrial:
    def __init__(self, control, output):
        self.control, self.output = control, output
        self.output.mkdir(mode=0o700)
        self.repo = control / "siblings.git"
        subprocess.run(["git", "init", "--bare", "-q", self.repo], check=True)
        self.secret, self.public = control/"reviewer.pem", output/"reviewer-public.pem"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",self.secret],check=True,capture_output=True)
        subprocess.run(["openssl","pkey","-in",self.secret,"-pubout","-out",self.public],check=True,capture_output=True)
        self.criteria = json.loads(CRITERIA_FILE.read_bytes())
        self.criteria_bytes = freeze.canonical(self.criteria)
        self.criteria_oid = self.blob(self.criteria_bytes)
        generator = self.blob(GENERATOR)
        self.tree = self.git("mktree", data=f"100644 blob {generator}\tproduce.mjs\n".encode())
        self.grants = control / "children-grants"
        self.orders = {}

    def git(self, *args, data):
        return subprocess.check_output(["git","--git-dir",self.repo,*args],input=data,text=False).decode().strip()

    def blob(self, data):
        return self.git("hash-object","-w","--stdin",data=data)

    def call(self, op, **kwargs):
        return request(self.origin, self.bearer, {"op":op,"branch":BRANCH,**kwargs})

    def change(self, op, label, **kwargs):
        return self.call(op, request=label, expected=self.call("view")["at"], **kwargs)

    def put(self, key, kind, parent, **attrs):
        return self.change("put","define-"+key,entity={"key":key,"kind":kind,"parent":parent,**attrs})

    def prepare(self, cleanup, origin, bearer, right, env, executable, settings):
        self.origin, self.bearer = origin, bearer
        self.call("init")
        self.put("advisor","matryoshka",None)
        parent = self.put("chief","order","advisor")
        self.parent_id = parent["id"]
        self.left = cleanup.enter_context(LevelModel("left"))
        threading.Thread(target=self.left.serve_forever,daemon=True).start()
        cleanup.callback(self.left.shutdown)
        self.models = {"left":self.left, "right":right}
        barrier = threading.Barrier(2)
        providers = {"opencode":{"driver":"opencode","enabled":False,"config":{"binaryPath":str(executable)}}}
        actions = {}
        for key, model in self.models.items():
            width = JOBS[key][0]
            source = brief(width).encode()
            source_oid = self.blob(source)
            keeper = key + "-keeper"
            self.put(keeper,"matryoshka","advisor")
            order = self.put(key,"order",keeper,refs=[{"kind":"input","oid":source_oid}],model="inert")
            oid = order["id"]
            self.put(key+"-criteria","criteria",key,refs=[{"kind":"criteria","oid":self.criteria_oid}])
            self.put(key+"-workspace","workspace",key,refs=[{"kind":"workspace-tree","oid":self.tree}])
            worker = cleanup.enter_context(worker_probe.isolated(oid))
            materialized = self.control / (key+"-workspace.json")
            materialize(self.repo,self.tree,worker[0],oid,1,materialized)
            model.ready_barrier = barrier
            provider = "keeper-"+key
            intent = {"workOrderId":oid,"providerInstanceId":provider,"generation":1,
                      "commandId":str(uuid.uuid4()),"threadId":str(uuid.uuid4()),"workerId":worker[0],
                      "criteriaDigest":freeze.sha(self.criteria_bytes),"artifactDigest":freeze.sha(source),
                      "fixtureUrl":model.url,"maxModelAttempts":model.expected_attempts,
                      "allowedCommands":[model.build_command],"planEnabled":True}
            issue(self.grants,model.model_name,intent,json.loads(materialized.read_bytes()))
            project = self.control / (provider+"-project")
            subprocess.run(["git","init","-q",project],check=True)
            self.orders[key] = {"intent":intent,"worker":worker,"project":project,"input":source_oid}
            actions[key] = freeze.sha(freeze.canonical(["shell",model.build_command]))
            providers[provider] = {"driver":"opencode","enabled":True,"config":{"binaryPath":str(executable)}}
        self.change("delegation.fund","fund-parent",order="chief",units=10,actions=sorted(actions.values()))
        for key in JOBS:
            self.change("delegation.allocate","allocate-"+key,parent="chief",order=key,units=5,actions=[actions[key]])
        for name in ("SOBOL_A1_INTENT","SOBOL_WORK_ORDER_ID","SOBOL_WORKER_TOKEN","SOBOL_GENERATION"):
            env.pop(name,None)
        env["SOBOL_ORG_GRANTS_DIR"] = str(self.grants)
        replacement = self.control / "sibling-settings.json"
        private_file(replacement,{"providerInstances":providers})
        os.replace(replacement,settings)

    def review(self, key, plan):
        slot = self.orders[key]
        intent = slot["intent"]
        worker, order = slot["worker"][0:2]
        artifact = freeze.freeze_worker(worker,order,"1",self.output/"store")
        binding = {"workOrderId":order,"generation":1,"input":intent["artifactDigest"],"plan":plan["digest"],
                   "criteria":intent["criteriaDigest"],"artifact":artifact}
        subject = self.output / (key+"-subject.json")
        subject.write_bytes(freeze.canonical(binding))
        receipt = self.output / (key+"-decision.json")
        decision = subprocess.check_output([sys.executable, str(PACKAGE/"acceptance/verify.py"),"issue",
            self.output/"store",subject,CRITERIA_FILE,self.secret,receipt],text=True).strip()
        require(decision=="accepted","frozen level failed independent verifier")
        signed = json.loads(receipt.read_bytes())
        require(verify.check(self.output/"store",binding,self.criteria,self.public,signed)=="accepted" and
                signed["body"]["evidence"][0]["moves"]==JOBS[key][1],"wrong frozen child solution")
        frozen = (self.output/"store"/(artifact+".json")).read_bytes()
        entries = json.loads(frozen)["entries"]
        board = base64.b64decode(entries["levels/first.xsb"]["base64"],validate=True).decode("ascii").splitlines()
        width = JOBS[key][0]
        require(set(entries)=={"produce.mjs","levels","levels/first.xsb"} and len(board)==3 and
                board==["#"*width,"#@$"+" "*(width-5)+".#","#"*width],"closed workspace differs from the delegated brief")
        result = self.blob(frozen)
        self.put(key+"-level","artifact",key,refs=[{"kind":"artifact","oid":result}])
        accepted = "accepted-"+key
        cmd = {"op":"review.submit","request":"independently-review-"+key,"expected":self.call("view")["at"],
               "order":key,"key":accepted,"result":key+"-level","criteria":key+"-criteria",
               "inputOid":slot["input"],"artifactOid":result,"criteriaOid":self.criteria_oid,"receiptOid":self.blob(receipt.read_bytes()),
               "expectedPlanRevision":plan["revision"],"generation":1}
        op = cmd.pop("op")
        ack = self.call(op,**cmd)
        require(ack["decision"]=="accepted" and self.call(op,**cmd)==ack, "child signed receipt replay differs")
        return {"decision":accepted,"artifactDigest":artifact,"resultOid":result,"reviewReceipt":ack["receiptRef"],
                "receiptOid":cmd["receiptOid"],"inputOid":slot["input"],"criteriaOid":self.criteria_oid,
                "solution":signed["body"]["evidence"][0]["moves"]}

    def execute(self, node, t3, base, env, entered, verify_db):
        def dispatch(key):
            entry, model = self.orders[key], self.models[key]
            intent = entry["intent"]
            path = self.control / (key+"-run.json")
            rpc = subprocess.run([node,self.control/"rpc.mjs",self.origin,entry["project"],intent["threadId"],path,
                "SOBOL_A1_FIXTURE: "+brief(JOBS[key][0]), model.model_name,intent["providerInstanceId"],self.control],
                cwd=t3,env=env,input=self.bearer,capture_output=True,timeout=170)
            require(rpc.returncode==0,f"{key} native turn failed: {model.last_error or rpc.returncode}")
            return verify_db(base,intent,json.loads(path.read_bytes()),model)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as runs:
            proofs = dict(zip(JOBS,runs.map(dispatch,JOBS)))
        intervals = [m.first_request for m in self.models.values()]
        require(all(intervals) and max(t[0] for t in intervals) < min(t[1] for t in intervals),"model requests did not overlap")
        for column in ("native_session_id","thread_id","run_id","attempt_id","provider_thread_id"):
            require(len({p["binding"][column] for p in proofs.values()})==2,"child reused native identity "+column)
        entries = [json.loads(line) for line in entered.read_text().splitlines()]
        allowed = [["exec",*slot["worker"],"--","/bin/sh","-c",self.models[k].build_command] for k,slot in self.orders.items()]
        require(sorted(entries)==sorted(allowed) and len({s["worker"][0] for s in self.orders.values()})==2,
                "worker command scope or identity mismatch")
        for key in JOBS:
            self.change("delegation.close","settle-"+key,order=key)
        self.change("delegation.close","settle-chief",order="chief")
        children, decisions = [], {}
        for key, proof in proofs.items():
            balance = self.call("delegation.inspect",order=key)
            count = len(proof["attempts"])
            require(balance["state"]=="closed" and not balance["admissible"] and balance["spent"]==count==4 and
                    balance["returned"]==1 and balance["parentOrderId"]==self.parent_id,"child escrow not settled")
            review = self.review(key,proof["plan"])
            decisions[key] = review["decision"]
            intent = self.orders[key]["intent"]
            children.append({"key":key,"workOrderId":intent["workOrderId"],"workerId":intent["workerId"],
                "providerInstanceId":intent["providerInstanceId"],"sessionId":proof["binding"]["native_session_id"],
                "generation":1,"modelAttemptCount":count,"physicalAttempts":proof["attempts"],"criteriaDigest":intent["criteriaDigest"],
                "nativePlan":proof["plan"],"nativeBinding":proof["binding"],"budget":balance,**review})
        parent = self.call("delegation.inspect",order="chief")
        require(parent["state"]=="closed" and not parent["admissible"] and parent["spent"]==0 and
                parent["descendantSpent"]==8 and parent["returned"]==2,"parent escrow does not balance")
        decision = {"request":"accept-both-children","expected":self.call("view")["at"],"order":"chief","decisions":decisions}
        agreed = self.call("delegation.agree",**decision)
        require(self.call("delegation.agree",**decision)==agreed,"parent agreement not idempotent")
        parent_decision = next(e for e in self.call("view")["entities"] if e["key"]==agreed["agreement"])
        descriptor = json.loads(parent_decision["text"])
        require(agreed["orderId"] == self.parent_id and parent_decision["kind"] == "decision" and
                parent_decision["state"] == "agreed" and parent_decision["parent"] == "chief" and
                descriptor["format"] == "sobol.parent-agreement.v1" and
                (descriptor["units"],descriptor["charged"],descriptor["returned"]) == (10,8,2),
                "parent agreement differs from the settled allocation")
        linked = {(link["rel"],link["to"]) for link in parent_decision["links"]}
        pins = {(ref["kind"],ref["oid"]) for ref in parent_decision["refs"]}
        expected_pins = set()
        require(linked == {("requires-accepted",d) for d in decisions.values()} and
                len(descriptor["children"]) == 2,"parent agreement references unexpected results")
        for child in children:
            key = child["key"]
            actual = next(c for c in descriptor["children"] if c["order"]==key)
            require((actual["workOrderId"],actual["decision"],actual["result"],actual["receipt"],
                     actual["units"],actual["charged"],actual["returned"]) ==
                    (child["workOrderId"],decisions[key],key+"-level",child["reviewReceipt"].removeprefix("sha256:"),5,4,1),
                    "parent agreement contains a different child or signature")
            for kind, field in (("artifact","resultOid"),("evidence","receiptOid"),("criteria","criteriaOid"),("input","inputOid")):
                expected_pins.add((kind,child[field]))
        require(pins == expected_pins,"parent agreement does not pin both complete signed child products")
        return {"format":"sobol.delegated-native-siblings.v1","branch":BRANCH,"parentKey":"chief","parentOrderId":self.parent_id,
                "parentBudget":parent,"children":children,"firstModelRequestNs":intervals,"writerProcesses":1,
                "overlappingNativeModelCalls":2,"parentAgreement":agreed,"parentDecision":parent_decision,"externalInference":False}
