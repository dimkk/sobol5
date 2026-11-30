"""Qualify a real loopback Qwen vision model on the two-client repair trial."""
import base64
import contextlib
import hashlib
import json
import os
import re
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import time
import urllib.request

import grader
from trial import BAD_LINE, message_text
import worker_probe
from contract import BRIEF, CRITERIA, READ_REPORT, READ_SOURCE, URL

MODEL = "qwen3-vl-2b-instruct-q4km"
PINS = {
    "runtime/llama-server": "40c8df2baabed052e31d8750bd3c266f1544ec3043e3e09314f68b5b0bb0a918",
    "Qwen3VL-2B-Instruct-Q4_K_M.gguf": "089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae",
    "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf": "f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82",
}
CHECK = "node /state/check-candidate.mjs"
CHECK_SOURCE = """import {spawn} from 'node:child_process';
import {randomUUID} from 'node:crypto';
import {once} from 'node:events';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
const tmp=await mkdtemp(join(tmpdir(),'tally-observe-'));
const app=spawn(process.execPath,['app.mjs',join(tmp,'state'), '0'],{stdio:['pipe','pipe','inherit']});
try {
  const port=Number(String((await once(app.stdout,'data'))[0]).trim());
  if(!Number.isInteger(port) || port<=0) throw Error('application did not start');
  const observations=[];
  for (let i=0;i<2;i++) {
    const response=await fetch('http://127.0.0.1:'+port+'/hit/'+randomUUID(),{method:'POST'});
    if(!response.ok) throw Error('application rejected interaction');
    observations.push(Object.values(await response.json()).reduce((a,b)=>a+b,0));
  }
  console.log(JSON.stringify({observedHitTotals:observations,expectedHitTotals:[1,2]}));
} finally {
  const done=once(app,'exit'); app.kill(); await done; await rm(tmp,{recursive:true,force:true});
}
"""
REPLACE = """import fs from 'node:fs';
const [oldLine, newLine] = process.argv.slice(2).map(s => Buffer.from(s,'base64url').toString('utf8'));
if ([oldLine,newLine].some(s => !s || /[\\n\\r\\0]/.test(s) || Buffer.byteLength(s)>300)) throw Error('invalid line');
const file = 'app.mjs', lines = fs.readFileSync(file,'utf8').split('\\n');
const matches = lines.map((s,i)=>s.trim()===oldLine?i:-1).filter(i=>i>=0);
if(matches.length !== 1 || oldLine===newLine) throw Error('original line changed or ambiguous');
const i=matches[0]; lines[i]=lines[i].slice(0,lines[i].indexOf(oldLine))+newLine;
fs.writeFileSync(file+'.new',lines.join('\\n'),{flag:'wx'}); fs.renameSync(file+'.new',file);
console.log('Replaced exactly one line in app.mjs.');
"""
PROMPT = (BRIEF + " Work in the bound worker. First use recordPlan for a short plan. "
          "Inspect the independent verifier's signed failure with shell command `cat /state/sobol-feedback.json`. "
          "Observe the failing shared application with browser_screenshot at " + URL + ". "
          "Inspect the application using shell command `cat app.mjs`, then use replaceLine with the complete "
          "old and revised source line to implement your repair. After a successful edit run exactly this approved check once: `node /state/check-candidate.mjs`. When the observed hit totals satisfy the brief, finish with a plain-text report. Each shell action has one permit.")


def sha(value):
    return hashlib.sha256(value).hexdigest()


def require(value, reason):
    if not value:
        raise ValueError(reason)


def line_command(old, new):
    encode = lambda line: base64.urlsafe_b64encode(line.strip().encode()).decode().rstrip("=")
    return "node /state/sobol-replace.mjs " + encode(old) + " " + encode(new)


class LocalInference:
    name = MODEL
    brief = PROMPT
    build = True
    browser_url = URL
    expected_attempts = 11

    def __init__(self, root, output):
        self.root = root.resolve()
        self.output = output
        self.bodies = []
        self.last_error = None
        self.commands = [READ_REPORT, READ_SOURCE, CHECK]
        self.process = None

    def __enter__(self):
        for filename, expected in PINS.items():
            with (self.root / filename).open("rb") as f:
                require(hashlib.file_digest(f, "sha256").hexdigest() == expected, "engine or weights digest mismatch")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        self.url = url + "/v1/chat/completions"
        binary, model, vision = [str(self.root / name) for name in PINS]
        self.log = tempfile.TemporaryFile()
        args = [binary, "--host", "127.0.0.1", "--port", str(port), "--model", model, "--mmproj", vision,
                "--alias", MODEL, "--threads", "3", "--threads-batch", "3", "--ctx-size", "16384", "--parallel", "1",
                "--jinja", "--seed", "4387", "--temp", "0", "--n-predict", "512"]
        self.start = time.monotonic()
        self.process = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT,
                                        env={"PATH":os.defpath, "LANG":"C"})
        http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            for _ in range(150):
                require(self.process.poll() is None, "llama-server stopped while opening local weights")
                try:
                    with http.open(url + "/health", timeout=2) as response:
                        if response.status == 200:
                            return self
                except OSError:
                    pass
                time.sleep(1)
            raise ValueError("llama-server startup deadline")
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def shutdown(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()

    def __exit__(self, *_):
        self.shutdown()
        self.log.close()

    def configure(self, config):
        provider = config["providers"].pop("sobol-fixture")
        provider["name"] = "Pinned CPU Qwen3-VL"
        profile = provider["models"].pop("inert")
        profile.update(name="Qwen3-VL-2B-Instruct Q4_K_M", modelID=MODEL, limit={"context":16384,"output":512})
        provider["models"][MODEL] = profile
        # The scoped transport discards all provider headers before dispatch.
        provider["settings"]["apiKey"] = "local-loopback-no-credential"
        config["providers"]["sobol-local"] = provider
        config["model"] = "sobol-local/" + MODEL
        config["policies"][-1]["resource"] = "sobol-local"
        config["permissions"].append({"action":"replaceLine","resource":"*","effect":"allow"})

    def stage(self, binding, source):
        # This finite scope is never shown to the model. Every allowed pair of
        # distinct coefficients is generated, independently of the grading key.
        lines = [BAD_LINE.replace("+ 2;", f"+ {n};") for n in range(5)]
        worker_probe.cli("exec", *binding, "--", "/bin/sh", "-ec", "cat > /state/check-candidate.mjs", stdin=CHECK_SOURCE)
        self.commands += [line_command(old,new) for old in lines for new in lines if old!=new]
        worker_probe.cli("exec", *binding, "--", "/bin/sh", "-ec", "cat > /state/sobol-replace.mjs", stdin=REPLACE)

    def diagnostic(self, base, control):
        # All inputs are synthetic. Persist only shape, counts and immutable
        # request digests when the model fails the trial or exhausts its grant.
        result = {"model":MODEL, "pins":PINS, "providerCharge":0, "attemptQuota":self.expected_attempts,
                  "modelTurns":[], "state":"incomplete"}
        def kind(command):
            for name,allowed in (("readSignedVerdict",READ_REPORT),("readSource",READ_SOURCE),("checkProduct",CHECK)):
                if command==allowed: return name
            return "replaceLine" if command in self.commands and command.startswith("node /state/sobol-replace.mjs ") else "other"
        entries=control/"worker-entries.jsonl"
        if entries.is_file():
            actions=[json.loads(x) for x in entries.read_text().splitlines()]
            result["workerActionKinds"]=[kind(row[-1]) if row[0]=="exec" else row[0] for row in actions]
        ledger = base / "userdata/statev2.sqlite"
        if ledger.is_file():
            with contextlib.closing(sqlite3.connect(ledger.as_uri()+"?mode=ro",uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name='sobol_plan_versions'").fetchone():
                    plan = db.execute("SELECT digest FROM sobol_plan_versions ORDER BY revision DESC LIMIT 1").fetchone()
                    if plan: self.plan_digest = result["planDigest"] = plan[0]
                if db.execute("SELECT 1 FROM sqlite_schema WHERE name='sobol_model_attempts'").fetchone():
                    result["nativeLedger"] = [dict(zip(["bodySha256","state","inputTokens","outputTokens"],row))
                        for row in db.execute("SELECT body_digest,state,input_tokens,output_tokens FROM sobol_model_attempts ORDER BY rowid")]
        witness = control / "inference-wire.jsonl"
        if witness.is_file():
            for line in witness.read_text().splitlines():
                raw = base64.b64decode(json.loads(line)["body"],validate=True)
                msgs = json.loads(raw)["messages"]
                calls = [call["function"]["name"] for m in msgs if m.get("role")=="assistant"
                         for call in (m.get("tool_calls") or [])]
                choices=[]
                for m in msgs:
                    if m.get("role")!="assistant": continue
                    for call in (m.get("tool_calls") or []):
                        fn=call["function"]
                        try: params=json.loads(fn["arguments"])
                        except (TypeError,ValueError): continue
                        if fn["name"]=="replaceLine" and all(isinstance(params.get(k),str) for k in ["oldLine","newLine"]):
                            old,new=params["oldLine"],params["newLine"]
                            choices.append({"tool":"replaceLine","oldMatchesSeed":old.strip()==BAD_LINE,
                                            "distinct":old.strip()!=new.strip(),"withinGrant":line_command(old,new) in self.commands})
                        elif fn["name"]=="shell" and isinstance(params.get("command"),str):
                            choices.append({"tool":"shell","action":kind(params["command"])})
                result["modelTurns"].append({"bodySha256":sha(raw),"toolHistory":calls,"scopedArguments":choices,
                      "hasImage":any(isinstance(m.get("content"),list) and any(
                          part.get("type")=="image_url" for part in m["content"]) for m in msgs)})
        self.output.mkdir(parents=True,exist_ok=True)
        (self.output / "incomplete.json").write_text(json.dumps(result,indent=2)+"\n")

    def evidence(self, base, control, intent, projected, worker):
        with contextlib.closing(sqlite3.connect((base/"userdata/statev2.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory = sqlite3.Row
            scope = (intent["workOrderId"], intent["generation"])
            def rows(query):
                return [dict(r) for r in db.execute(query,scope)]
            binding, = rows("SELECT thread_id, run_id, native_session_id, artifact_digest,criteria_digest FROM sobol_bindings WHERE work_order_id=? AND generation=?")
            attempts = rows("SELECT attempt_id,body_digest,model,endpoint,session_id,pricing_profile,state,input_tokens,output_tokens FROM sobol_model_attempts WHERE work_order_id=? AND generation=? ORDER BY rowid")
            plans = rows("""SELECT v.revision,v.digest,b.body,e.event_type,r.command_type FROM sobol_plan_versions v
              JOIN sobol_plan_blobs b ON b.digest=v.digest JOIN orchestration_command_receipts r ON r.command_id=v.native_command_id
              JOIN orchestration_events e ON e.sequence=r.result_sequence WHERE v.work_order_id=? AND v.generation=? ORDER BY revision""")
            reservations=rows("SELECT action_digest FROM sobol_tool_reservations WHERE work_order_id=? AND generation=?")
        require(binding["thread_id"]==projected["threadId"] and binding["run_id"]==projected["runId"], "projected thread differs")
        self.log.flush()
        self.log.seek(0)
        log=self.log.read().decode(errors="replace")
        wires=[json.loads(row) for row in (control/"inference-wire.jsonl").read_text().splitlines()]
        require(2<=len(wires)==len(attempts)<=self.expected_attempts, "physical attempts or quota differ")
        require(log.count("stop processing: n_tokens")==len(wires), "llama-server dispatch count differs")
        require(plans and all(p["event_type"]=="sobol.plan.committed" and p["command_type"]=="sobol.plan.record"
                and sha(p["body"].encode())==p["digest"] for p in plans), "model-authored canonical plan missing")
        self.plan_digest=plans[-1]["digest"]
        physical_images=set()
        report=grader.freeze.canonical(self.report).decode()
        seen_context=False
        seen_edit=False
        for wire,attempt in zip(wires,attempts,strict=True):
            raw=base64.b64decode(wire["body"],validate=True)
            require(attempt["attempt_id"]==wire["attemptID"] and sha(raw)==attempt["body_digest"]
                    and attempt["session_id"]==binding["native_session_id"] and attempt["endpoint"]==self.url
                    and attempt["input_tokens"]>0 and attempt["output_tokens"]>0 and attempt["state"]=="settled"
                    and attempt["model"]==MODEL and attempt["pricing_profile"]=="local-open-weight-v1", "physical attempt evidence mismatch")
            body=json.loads(raw)
            require(body["model"]==MODEL, "wrong wire model")
            msgs=body["messages"]
            tool_text=" ".join(message_text(m) for m in msgs if m["role"]=="tool")
            for m in msgs:
                if not isinstance(m.get("content"),list): continue
                for part in m["content"]:
                    if part.get("type")=="image_url":
                        image=part["image_url"]["url"]
                        require(image.startswith("data:image/png;base64,"), "non-PNG image input")
                        physical_images.add(sha(base64.b64decode(image.split(",",1)[1],validate=True)))
            # Tool results are from an earlier dispatch. The request immediately
            # preceding the model's edit must already carry the failing evidence.
            has_edit=any(call["function"]["name"]=="replaceLine" for m in msgs if m["role"]=="assistant" for call in (m.get("tool_calls") or []))
            if has_edit:
                require(seen_context, "edit requested before all product evidence was delivered")
                seen_edit=True
            if report in tool_text and BAD_LINE in tool_text and physical_images:
                seen_context=True
        observed=set((control/"mcp-sha256").read_text().splitlines())
        require(seen_edit and observed==physical_images and len(observed)==1,"observed and physical visual input differ")
        entries=[json.loads(r) for r in (control/"worker-entries.jsonl").read_text().splitlines()]
        actions=[]
        for entry in entries:
            if entry==["browser",*worker]:
                actions.append(["browser_screenshot",URL])
            else:
                require(entry[:7]==["exec",*worker,"--","/bin/sh","-c"] and len(entry)==8 and entry[-1] in self.commands,"unscoped worker entry")
                actions.append(["shell",entry[-1]])
        edits=[x for t,x in actions if t=="shell" and x.startswith("node /state/sobol-replace.mjs ")]
        require(len(edits)==1 and all(["shell",v] in actions for v in [READ_REPORT,READ_SOURCE]), "expected a single model edit and both reads")
        require(sorted(sha(json.dumps(a,separators=(",",":")).encode()) for a in actions)==sorted(x["action_digest"] for x in reservations),"native tool receipts differ")
        self.proof={"workOrderId":scope[0],"generation":scope[1],"signedFailureInNativeRequest":True,
                    "scope":"one complete line from 20 allowed integer-coefficient substitutions",
                    "modelAuthoredRepairProven":True,"operatorInterventionsDuringTurn":0}
        return {"binding":binding,"attempts":attempts,"repair":self.proof,"plan":{"digest":self.plan_digest,"receiptAndEvent":True},
                "browserImageAtModelBoundary":sorted(physical_images),"workerExecutions":len(entries),
                "inference":{"model":MODEL,"pins":PINS,"providerCharge":0,"modelAttempts":len(wires),
                "runtimePosts":len(wires),"elapsedSeconds":round(time.monotonic()-self.start,2),
                "totalInputTokens":sum(a["input_tokens"] for a in attempts),"totalOutputTokens":sum(a["output_tokens"] for a in attempts),
                "appliedActionDigest":sha(edits[0].encode())}}


def check_native(manifest,native,before,after,lock):
    repair=native["repair"]
    attempts=native["attempts"]
    info=native["inference"]
    require(len({a["attempt_id"] for a in attempts})==len(attempts)
            and len({a["endpoint"] for a in attempts})==1
            and all(re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/v1/chat/completions",a["endpoint"])
                    and re.fullmatch(r"[0-9a-f]{64}",a["body_digest"])
                    and a["session_id"]==native["binding"]["native_session_id"]
                    and type(a["input_tokens"]) is int and 0<a["input_tokens"]<=16384
                    and type(a["output_tokens"]) is int and 0<a["output_tokens"]<=512 for a in attempts)
            and info["totalInputTokens"]==sum(a["input_tokens"] for a in attempts)
            and info["totalOutputTokens"]==sum(a["output_tokens"] for a in attempts),
            "physical open-weight ledger identity, context or totals differ")
    require(native["status"]=="PASS" and native["scope"]=="native-open-weight-tally"
            and native["sources"]["candidateLockSHA256"]==lock and native["executables"]["opencode"]["type"]=="compiled-binary"
            and native["executables"]["t3"]["type"]=="node-bundle" and info["pins"]==PINS and info["model"]==MODEL
            and 2<=len(attempts)==info["modelAttempts"]==info["runtimePosts"]<=LocalInference.expected_attempts
            and info["providerCharge"]==0 and all(a["model"]==MODEL and a["state"]=="settled" and a["pricing_profile"]=="local-open-weight-v1" for a in attempts)
            and repair["modelAuthoredRepairProven"] and repair["signedFailureInNativeRequest"] and repair["generation"]==1
            and native["browserImageAtModelBoundary"] and native["plan"]["receiptAndEvent"] and after["binding"]["plan"]==native["plan"]["digest"]
            and manifest["format"]=="sobol.repair-trial.v1" and repair["workOrderId"]==manifest["workOrderId"]
            and repair["before"]==before and repair["after"]==after and manifest["before"]!=manifest["after"]
            and manifest["before"]==before["binding"]["artifact"]==native["binding"]["artifact_digest"]
            and manifest["after"]==after["binding"]["artifact"]==repair["acceptedArtifact"]
            and native["binding"]["criteria_digest"]==grader.freeze.sha(grader.freeze.canonical(CRITERIA)), "native open-weight output tuple differs")


def inspect_incomplete(bundle, output, native_path):
    native=json.loads(native_path.read_bytes())
    require(native.get("scope")=="native-open-weight-tally" and native.get("status")=="FAIL","expected a failed real native receipt")
    bound=native.get("incompleteEvidence",{})
    for filename in ("incomplete.json","incomplete-product.json"):
        require(bound.get(filename)==sha((bundle/filename).read_bytes()),"incomplete native receipt differs")
    diagnostic=json.loads((bundle/"incomplete.json").read_bytes())
    manifest=json.loads((bundle/"incomplete-product.json").read_bytes())
    require(diagnostic["model"]==MODEL and diagnostic["pins"]==PINS and diagnostic["providerCharge"]==0
            and diagnostic["attemptQuota"]==LocalInference.expected_attempts and manifest["format"]=="sobol.incomplete-product.v1",
            "incomplete open-weight model identity differs")
    attempts=diagnostic["nativeLedger"]
    require(len(attempts)<=LocalInference.expected_attempts
            and [t["bodySha256"] for t in diagnostic["modelTurns"]]==[a["bodySha256"] for a in attempts],
            "incomplete physical witness differs")
    output.mkdir(parents=True,mode=0o700,exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        key, public=grader.keys(Path(tmp))
        observations={}
        for name in ("before","after"):
            digest=manifest[name]
            plan=grader.PLAN_DIGEST if name=="before" else manifest["plan"]
            old=json.loads((bundle/(name+".json")).read_bytes())
            old_decision=grader.verify_receipt(old,bundle/"producer-grader-public.pem",manifest["workOrderId"],digest,plan)
            fresh=grader.grade(bundle/"store",digest,manifest["workOrderId"],key,plan)
            decision=grader.verify_receipt(fresh,public,manifest["workOrderId"],digest,plan)
            require(old_decision==decision and fresh["body"]==old["body"],"independent incomplete product observations differ")
            grader.freeze.publish_once(output/(name+".json"),grader.freeze.canonical(fresh))
            observations[name]=decision
        grader.freeze.publish_once(output/"independent-public.pem",public.read_bytes())
        report={"format":"sobol.open-weight.incomplete-review.v1","nativeTurn":"failed",
                "attempts":len(attempts),"inputTokens":sum((r["inputTokens"] or 0) for r in attempts),
                "outputTokens":sum((r["outputTokens"] or 0) for r in attempts),"providerCharge":0,
                "changed":manifest["before"]!=manifest["after"],"productDecisions":observations,
                "nativeReceiptSha256":sha(native_path.read_bytes())}
        grader.freeze.publish_once(output/"incomplete-review.json",grader.freeze.canonical(report))
