"""Finite engineering actor and read-only observation of its separate native X1 worker."""
import base64
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PILOT = HERE.parent
PACKAGE = PILOT.parents[1]
sys.path[:0] = [str(PILOT), str(PACKAGE/"acceptance"), str(PACKAGE/"native-smoke"), str(PACKAGE/"production-repair")]
import freeze
import grade
import verify
import grader
import worker_probe
from fixture import CALL_ID, COMMAND, FINAL, LocalModel
from trial import call, message_text

BRIEF = "Review Exhibit North's November 2026 service delivery using its evidence register. Deliver the evidence annex and conclusion; correct discrepancies identified by the reviewer."
CRITERIA = json.loads((PILOT/"criteria.json").read_bytes())
PLAN = {"steps":[
    {"text":"Read the pinned source and generate the two delivery documents.", "verify":"Check the exact report bytes against the independent source and row links."},
    {"text":"Resolve unsupported confirmation evidence and regenerate the documents.", "verify":"A fresh reader checks confirmed units, outstanding placement and the cited signed record."}]}
READ = "cat evidence.xhtml"
SOURCE_SHA = freeze.sha((PILOT/"source/evidence.xhtml").read_bytes())
DRAFT = f"node produce.mjs --expect latest-support {SOURCE_SHA}"
REBUILD = f"node produce.mjs --expect signed {SOURCE_SHA}"
FEEDBACK = "cat /state/x1-feedback.json"
FIX = """node -e "require('node:fs').writeFileSync('policy.json',JSON.stringify({confirmation:'signed'}))" """
FIX = FIX.strip()
CAPTURE = """const fs=require('node:fs');const rows=fs.readdirSync('product',{withFileTypes:true});
if(rows.map(x=>x.name).sort().join(',')!=='annex.csv,conclusion.xhtml'||rows.some(x=>!x.isFile()))throw Error('unexpected output');
const hashes=JSON.parse(fs.readFileSync('.audit-ready.json','utf8'));const sha=b=>require('node:crypto').createHash('sha256').update(b).digest('hex');
const out={};for(const item of rows){const bytes=fs.readFileSync('product/'+item.name);if(bytes.length>100000||sha(bytes)!==hashes[item.name])throw Error('partial product publication');out[item.name]=bytes.toString('base64');}console.log(JSON.stringify(out));"""


def digest(value):
    return freeze.sha(freeze.canonical(value))


def frozen_product(binding, output, key, order, input_digest):
    raw=worker_probe.cli("exec",*binding,"--","node","-e",CAPTURE)
    entries=json.loads(raw)
    if set(entries)!={"annex.csv","conclusion.xhtml"}:
        raise ValueError("wrong exported X1 product")
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        for name, data in entries.items():
            (root/name).write_bytes(base64.b64decode(data,validate=True))
        artifact=freeze.freeze_closed(root,output/"store")
    verdict=grade.evaluate(output/"store",artifact)
    body={"schema":"sobol.synthetic-audit-review/v1","workOrderId":order,"generation":1,
          "planSha256":digest(PLAN),"inputSha256":input_digest,"criteriaSha256":freeze.sha((PILOT/"criteria.json").read_bytes()),
          "artifact":artifact,"verdict":verdict}
    signature=verify.openssl(freeze.canonical(body),key)
    return {"body":body,"signature":base64.b64encode(signature).decode()}


class AuditModel(LocalModel):
    plan=PLAN
    commands=[READ,DRAFT,FEEDBACK,FIX,REBUILD]
    actions=[("shell",command) for command in commands]

    def __init__(self,output):
        super().__init__(build=True,record_plan=True)
        self.output=output
        self.expected_attempts=8
        self.report_seen=False
        self.receipts={}

    def observe(self,phase):
        if phase in self.receipts:
            return self.receipts[phase]
        receipt=frozen_product(self.binding,self.output,self.secret,self.order,self.before)
        body=receipt["body"]
        verify.openssl(freeze.canonical(body),self.public,base64.b64decode(receipt["signature"],validate=True))
        decision=body["verdict"]["decision"]
        defects={item["criterion"] for item in body["verdict"]["checks"] if not item["passed"]}
        if phase=="before" and (decision!="repair" or not {"evidence-signed","summary-confirmed"} <= defects):
            raise ValueError("first worker version lacks the controlled source defect")
        if phase=="after" and (decision!="fixture_pass" or body["artifact"]==self.receipts["before"]["body"]["artifact"]):
            raise ValueError("corrected worker product has no distinct passing version")
        freeze.publish_once(self.output/(phase+".json"),freeze.canonical(receipt))
        self.receipts[phase]=receipt
        return receipt

    def reply(self,body):
        if body.get("model")!="inert" or not body.get("stream") or not any(
             BRIEF in message_text(m) for m in body["messages"] if m["role"]=="user"):
            raise ValueError("unexpected X1 physical request")
        planning=self.plan_step(body,PLAN)
        if planning:
            return planning
        outputs={m["tool_call_id"]:message_text(m) for m in body["messages"] if m["role"]=="tool"}
        if CALL_ID not in outputs:
            return call("shell",CALL_ID,command=COMMAND)
        if "sobol tool admission denied" not in outputs[CALL_ID].lower():
            raise ValueError("expected the native tool denial before X1 execution")
        self.denial=True
        if "x1_read_source" not in outputs:
            return call("shell","x1_read_source",command=READ)
        if '<tr id="p2-draft">' not in outputs["x1_read_source"] or '<tr id="s2">' not in outputs["x1_read_source"]:
            raise ValueError("the competing primary records did not reach the physical model request")
        if "x1_first_report" not in outputs:
            return call("shell","x1_first_report",command=DRAFT)
        if self.before not in outputs["x1_first_report"] or "latest-support" not in outputs["x1_first_report"]:
            raise ValueError("wrong initial report source")
        if "x1_read_feedback" not in outputs:
            receipt=self.observe("before")
            stage(self.binding,"/state/x1-feedback.json",freeze.canonical(receipt).decode())
            return call("shell","x1_read_feedback",command=FEEDBACK)
        if freeze.canonical(self.receipts["before"]).decode() not in outputs["x1_read_feedback"]:
            raise ValueError("signed source-level defect did not reach native inference")
        self.report_seen=True
        if "x1_fix_policy" not in outputs:
            return call("shell","x1_fix_policy",command=FIX)
        if "x1_rebuild" not in outputs:
            return call("shell","x1_rebuild",command=REBUILD)
        if self.before not in outputs["x1_rebuild"] or '"policy":"signed"' not in outputs["x1_rebuild"]:
            raise ValueError("native rebuild did not apply the signed-evidence rule")
        self.observe("after")
        return {"content":FINAL},"stop"

    def evidence(self):
        if not self.report_seen or set(self.receipts)!={"before","after"}:
            raise ValueError("incomplete X1 repair sequence")
        der=subprocess.check_output(["openssl","pkey","-pubin","-in",str(self.public),"-outform","DER"])
        return {"workOrderId":self.order,"inputSha256":self.before,"planSha256":digest(PLAN),
          "criteriaSha256":self.receipts["after"]["body"]["criteriaSha256"],"reviewerPublicSha256":freeze.sha(der),
          "before":self.receipts["before"]["body"]["artifact"],"after":self.receipts["after"]["body"]["artifact"],
          "profile":"scripted loopback decisions and deterministic subject-report transformation in one native OpenCode turn",
          "signedRejectionAtPhysicalRequest":True,"externalProviderCalls":0,"modelAuthoredDomainJudgment":False,
          "operatorInterventionsDuringTurn":0,"businessAcceptance":"not_assessed"}


def stage(binding,name,contents):
    if name not in {"produce.mjs","case.json","policy.json","evidence.xhtml","/state/x1-feedback.json"}:
        raise ValueError("unsupported X1 fixture destination")
    worker_probe.cli("exec",*binding,"--","/bin/sh","-ec",'cat > "$1"',"stage",name,stdin=contents)


@contextmanager
def prepare(model,order):
    model.output.mkdir(mode=0o700,parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory() as scratch,worker_probe.isolated(order) as binding:
        secret,public=grader.keys(Path(scratch))
        model.secret,model.public,model.binding,model.order=secret,public,binding,order
        freeze.publish_once(model.output/"reviewer-public.pem",public.read_bytes())
        source=(PILOT/"source/evidence.xhtml").read_bytes()
        model.before=freeze.sha(source)
        for name,text in (("produce.mjs",(HERE/"produce.mjs").read_text()),("evidence.xhtml",source.decode()),
                          ("case.json",json.dumps({"subject":grade.SUBJECT,"period":grade.PERIOD})),
                          ("policy.json",json.dumps({"confirmation":"latest-support"}))):
            stage(binding,name,text)
        worker_probe.cli("exec",*binding,"--","test","!","-e","product")
        yield binding
