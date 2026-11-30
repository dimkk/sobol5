"""A synthetic private Git home used by the compiled restored-worker qualification."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "ops/home"))
import home_launch
import portable

ACCEPTED = "QUALIFIED-HOME-ACCEPTED-32841"
HISTORICAL = "QUALIFIED-HOME-WITHDRAWN-32842"
IRRELEVANT = "QUALIFIED-HOME-UNRELATED-32843"
DUTY = "finish-private-ledger"
RAW = "QUALIFIED-UNCLASSIFIED-T3-TEXT"

class HomeCase:
    def __init__(self, control, git_dir):
        self.git = git_dir
        self.control = control
        self.views = {}
        self.observed = False
        route = {"location":"local","contours":["public","internal","restricted"],
                 "capabilities":["tools"],"maxBytes":8192}
        self.policy = {"format":"sobol.home-policy.v1","routes":{"inert":route,"inert-alt":route}}
        self.policy_path = control / "home-policy.json"
        fd = os.open(self.policy_path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        with os.fdopen(fd,"wb") as f:
            f.write(portable.canonical(self.policy))
        repo = portable.Git(git_dir)
        def blob(x):
            b = x.encode() if isinstance(x,str) else portable.canonical(x)
            return repo.run("hash-object","-w","--stdin",data=b).decode().strip()
        def tree(entries):
            records = [f"{mode} {kind} {oid}\t{name}".encode()+b"\0" for name,mode,kind,oid in entries]
            return repo.run("mktree","-z",data=b"".join(records)).decode().strip()
        definition = {"format":"sobol.definition.v1","id":"reviewed-keeper","capabilities":["tools"]}
        def_oid = blob(definition)
        assets, files, decisions = [], [], []
        for name,text,state,topic in [
                ("chosen",ACCEPTED,"accepted","ledger"),("old",HISTORICAL,"withdrawn","ledger"),
                ("unrelated",IRRELEVANT,"accepted","other")]:
            oid = blob(text)
            proof = blob({"format":"sobol.home-decision.v1","asset":name,"oid":oid,"state":state,
                          "source":"synthetic-owner"})
            files.append((name,"100644","blob",oid))
            decisions.append((name,"100644","blob",proof))
            assets.append({"id":name,"kind":"knowledge","path":"materials/"+name,"oid":oid,"state":state,
                           "mustInclude":False,"tags":[topic],"contour":"restricted",
                           "decision":{"path":"decisions/"+name,"oid":proof}})
        self.selected = assets[0]
        manifest = {"format":"sobol.home.v1","contour":"internal","definition":{"id":definition["id"],"oid":def_oid},
                    "assets":assets}
        self.home = tree([("home.json","100644","blob",blob(manifest)),("definition.json","100644","blob",def_oid),
                          ("materials","040000","tree",tree(files)),("decisions","040000","tree",tree(decisions))])

    def enroll(self, do, order):
        keeper={"kind":"matryoshka","key":"keeper","refs":[{"kind":"home","oid":self.home}]}
        do(op="put",branch="base",request="home-owner",expected=4,entity=keeper)
        order["parent"]="keeper"
        do(op="put",branch="base",request="home-assignment",expected=5,entity=order)
        do(op="put",branch="base",request="open-duty",expected=6,
           entity={"kind":"obligation","key":DUTY,"parent":"work","state":"open","text":RAW})
        return "keeper"

    def restore(self, do, checkpoint):
        do(op="fork",branch="prepared-home",request="home-cow-fork",checkpoint=checkpoint)
        child_point=do(op="checkpoint",branch="prepared-home",request="home-fork-point",root="work")
        self.imported_checkpoint=child_point["checkpoint"]
        snap = do(op="export",checkpoint=self.imported_checkpoint)
        with tempfile.TemporaryDirectory(dir=self.control) as tmp:
            folder=Path(tmp)
            (folder/"point.json").write_bytes(portable.canonical(snap))
            receipt=portable.pack(folder/"point.json",self.git,folder/"bundle.json")
            # The anchor and T3 control path serve the receiving branch. Reinstall from the
            # wire format, whose contents are independently tested against a new bare store.
            portable.unpack(folder/"bundle.json",receipt["bundleSha256"],self.git,folder/"restored.json")
            do(op="restore",branch="alt",request="restore-home",snapshot=json.loads((folder/"restored.json").read_bytes()))
        self.views["source"]=do(op="view",branch="base")

    def delivery(self, which, fresh, model):
        return home_launch.prepare(self.views[which],fresh["workOrderId"],fresh["providerInstanceId"],
                                   fresh["generation"],model,self.git,self.policy,["ledger"])

    def observe(self, body):
        if self.observed:
            return
        wire=json.dumps(body.get("messages",[]))
        required=[ACCEPTED,self.home,self.selected["oid"],self.selected["decision"]["oid"],DUTY,"sobol.home-context.v1","sourceOwnerAtCheckpoint"]
        if any(s not in wire for s in required) or any(s in wire for s in (HISTORICAL,IRRELEVANT,RAW)):
            raise ValueError("physical restored OpenCode request differs from selected Git evidence")
        self.observed = True

    def physical(self):
        if not self.observed:
            raise ValueError("fresh restored provider did not receive reviewed Git home")
        return {"wireObserved":True,"sourceChatNeeded":False,"acceptedMaterials":1,
                "uncheckedHistoricalTextSent":False,"confirmedHomeTree":self.home,
                "restoredCheckpoint":self.imported_checkpoint,"confirmedAsset":self.selected["oid"],"unfinishedDuty":DUTY}
