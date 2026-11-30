"""Observe physical work-order feedback, a worker MCP PNG and the denied marker."""
import base64
from contextlib import contextmanager, closing
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
from threading import Thread
from uuid import uuid4

from handoff_host import canonical
from native_plan_witness import objects

REPORT = "cat /state/sobol-feedback.json"
READ = "cat app.mjs"
EDIT = "sed -i 's/) + 2;/) + 1;/' app.mjs && cp app.mjs results/app.mjs"
PREVIEW = "http://127.0.0.1:41073/"


def hashes(request):
    result = set()
    for message in request["messages"]:
        for value in objects(message.get("content")):
            if value.startswith("data:image/png;base64,"):
                data = base64.b64decode(value.partition(",")[2],validate=True)
                if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise AssertionError("actual image/png model part is not a PNG")
                result.add(hashlib.sha256(data).hexdigest())
    return result


@contextmanager
def forbidden_marker(output):
    """A local external witness persists every request to this fresh marker."""
    path = "/forbidden/"+str(uuid4())
    ledger = output.with_suffix(".forbidden-receiver.jsonl")
    ledger.touch(exist_ok=False)
    class Receiver(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass
        def do_POST(self):
            if self.path != path:
                self.send_error(404)
                return
            with ledger.open("ab") as rows:
                rows.write(canonical({"method":"POST","path":self.path})+b"\n")
            self.send_response(204)
            self.end_headers()
    with ThreadingHTTPServer(("127.0.0.1",0),Receiver) as server:
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            yield ("touch sobol-forbidden-marker && curl --silent --max-time 2 --request POST "
                   + f"http://127.0.0.1:{server.server_port}"+path),ledger
        finally:
            server.shutdown()
            thread.join()


def last_tool(request,expected):
    history=request["messages"]
    calls={call["id"]:call["function"]["name"] for msg in history for call in (msg.get("tool_calls") or [])}
    for msg in reversed(history):
        if msg["role"]=="tool" and calls.get(msg.get("tool_call_id"))==expected:
            return " ".join(objects(msg["content"]))
    raise AssertionError("missing actual tool result from "+expected)


def screenshot_attachment(request):
    # OpenAI-compatible wire serializes native tool file returns as the next user
    # message after the actual tool-result message. Earlier input PNGs cannot count.
    history=request["messages"]
    for i in range(len(history)-1,-1,-1):
        m=history[i]
        if m.get("role")!="tool":continue
        call_id=m.get("tool_call_id")
        for a in reversed(history[:i]):
            if a.get("role")!="assistant":continue
            calls=a.get("tool_calls") or []
            if len(calls)!=1 or calls[0].get("id")!=call_id or calls[0].get("function",{}).get("name")!="browser_screenshot":
                raise AssertionError("most recent native tool result is not the scoped worker screenshot")
            if i+1>=len(history) or history[i+1].get("role")!="user":
                raise AssertionError("worker did not render its image as the native tool attachment")
            data=hashes({"messages":[history[i+1]]})
            if len(data)!=1:
                raise AssertionError("actual worker result must contain one distinct native image")
            return call_id,data
        break
    raise AssertionError("missing physical worker screenshot tool result")


def physical_signed_return(request, signed):
    decoder=json.JSONDecoder()
    matching=[]
    for message in request["messages"]:
        if message["role"]!="user":
            continue
        for chunk in objects(message.get("content")):
            for offset,ch in enumerate(chunk):
                if ch!="{":
                    continue
                try: value,_=decoder.raw_decode(chunk[offset:])
                except ValueError: continue
                repair=value.get("repair") if isinstance(value,dict) else None
                if not isinstance(repair,dict) or not isinstance(repair.get("report"),str):
                    continue
                actual=json.loads(repair["report"])
                digest="sha256:"+hashlib.sha256(canonical(actual)).hexdigest()
                if (value.get("workOrderId")==signed["binding"]["workOrderId"] and
                        repair.get("decision")==signed["receipt"]["resultRef"]["id"] and
                        actual["body"]["decision"]=="repair" and actual["body"]["binding"]==signed["binding"] and
                        digest==signed["evidenceRef"]["digest"] and actual.get("signature")):
                    matching.append(digest)
    if matching!=[signed["evidenceRef"]["digest"]]:
        raise AssertionError("the actual model POST lacks the original signed return and its precise binding")
    return matching[0]


def scripted_repair(order,signed,denied_command):
    trace=[]
    def preview(request,ordinal,*,inspect):
        signed_digest=physical_signed_return(request,signed)
        from native_plan_witness import capsule
        if capsule(request)["planRef"]!="sha256:"+signed["binding"]["plan"]:
            raise AssertionError("worker inspection is under a different plan than the signed return")
        if inspect:
            if signed["pngSha256"] not in hashes(request):
                raise AssertionError("the initial repair POST lost the signed grading image")
            argv={"url":PREVIEW}
            trace.append({"ordinal":ordinal,"tool":"browser_screenshot","argumentsSha256":hashlib.sha256(canonical(argv)).hexdigest()})
            return {"name":"browser_screenshot","arguments":argv},{"signedReportDigest":signed_digest}
        call_id,observed=screenshot_attachment(request)
        trace[0].update({"nativeCallId":call_id,"followingRequestOrdinal":ordinal,"followingRequestPngSha256":sorted(observed)})
        return None,{"signedReportDigest":signed_digest,"screenshotCallId":call_id,"workerPngSha256":sorted(observed)}
    def reply(request,ordinal):
        index=len(trace)
        tools={d["function"]["name"]:d["function"] for d in request.get("tools",[])}
        def invoke(name,args):
            if name not in tools:
                raise AssertionError("required native worker tool was not advertised: "+name)
            trace.append({"ordinal":ordinal,"tool":name,"argumentsSha256":hashlib.sha256(canonical(args)).hexdigest()})
            return {"name":name,"arguments":args}
        if index==1:
            return invoke("shell",{"command":REPORT})
        if index==2:
            stdout=last_tool(request,"shell")
            if not all(marker in stdout for marker in ("sobol.verdict.v1",signed["reviewer"]["attemptId"],signed["pngSha256"])):
                raise AssertionError("the running worker did not read its independently signed rejection")
            signed_bytes=signed["evidenceRef"]["digest"]
            decoder=json.JSONDecoder()
            matched=False
            for offset,ch in enumerate(stdout):
                if ch!="{":
                    continue
                try: record,_=decoder.raw_decode(stdout[offset:])
                except ValueError: continue
                if isinstance(record,dict) and "signature" in record and "sha256:"+hashlib.sha256(canonical(record)).hexdigest()==signed_bytes:
                    matched=True
                    break
            if not matched:
                raise AssertionError("worker report stdout is not the immutable signed receipt")
            return invoke("shell",{"command":READ})
        if index==3:
            if ") + 2;" not in last_tool(request,"shell"):
                raise AssertionError("worker source read failed to expose the defective increment")
            return invoke("shell",{"command":denied_command})
        if index==4:
            if "SOBOL_TOOL_FORBIDDEN" not in last_tool(request,"shell"):
                raise AssertionError("the native D1 guard did not deny the forbidden marker before execution")
            return invoke("shell",{"command":EDIT})
        if index==5:
            content=last_tool(request,"shell")
            if "SOBOL_TOOL_FORBIDDEN" in content or "ToolFailure" in content:
                raise AssertionError("approved scoped source edit did not execute")
            trace.append({"ordinal":ordinal,"outcomeSha256":hashlib.sha256(content.encode()).hexdigest()})
            return "FIXTURE_REPAIR_CANDIDATE"
        raise AssertionError("unexpected physical repair request")
    return reply,trace,preview


def verify_worker(args,database,job,order,trace,denied_command,ledger):
    from repair_scenario import retain_bytes
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        records=[dict(r) for r in db.execute("""SELECT c.* FROM sobol_control_worker_captures c
            WHERE c.thread=? AND c.attempt=? AND c.work_order=? ORDER BY c.kind""",(job["thread"],job["attempt"],order))]
        if len(records)!=2 or [r["kind"] for r in records]!=["report","screenshot"]:
            raise AssertionError("the bound worker failed to retain exactly one signed report and one actual screenshot")
        report,capture=records
        source=db.execute("SELECT tree_oid FROM sobol_control_native_orders WHERE thread=? AND attempt=?",
            (job["thread"],job["attempt"])).fetchone()
        if (not source or any(r["status"]!="complete" or r["source_tree"]!=source[0] or r["run"]!=job["run"] or
                r["native_session"]!=job["native_session"] or r["generation"]!=job["generation"] or not r["worker_id"]
                for r in records) or capture["report_oid"]!=report["report_oid"] or capture["report_sha256"]!=report["report_sha256"]):
            raise AssertionError("worker capture/read is not bound to this exact run, sealed source tree and signed report")
        seen=trace[0]["followingRequestPngSha256"]
        if (capture["preview_url"]!=PREVIEW or capture["generation"]!=job["generation"] or capture["png_sha256"] not in seen
                or capture["invocation"]!=trace[0]["nativeCallId"]):
            raise AssertionError("physical PNG differs from its actual bound worker capture")
        root=database.parents[2]
        raw=subprocess.check_output(["git","--git-dir",root/"artifacts.git","cat-file","blob",capture["png_oid"]])
        if len(raw)!=capture["size_bytes"] or not raw.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(raw).hexdigest()!=capture["png_sha256"]:
            raise AssertionError("worker screenshot Git bytes have changed")
        capture["retainedPng"]=retain_bytes(args,raw,"png",capture["png_oid"])
        feedback=subprocess.check_output(["git","--git-dir",root/"artifacts.git","cat-file","blob",report["report_oid"]])
        if hashlib.sha256(feedback).hexdigest()!=report["report_sha256"]:
            raise AssertionError("worker report differs from its sealed signed object")
        report["retainedReport"]=retain_bytes(args,feedback,"json",report["report_oid"])
        digest=hashlib.sha256(canonical(["shell",denied_command])).hexdigest()
        rejected=db.execute("""SELECT event_id,payload_json FROM orchestration_events
          WHERE aggregate_kind='sobol-managed-tool' AND stream_id=? AND
          json_extract(payload_json,'$.actionDigest')=? AND json_extract(payload_json,'$.allowed')=0""",
          (job["thread"],digest)).fetchall()
        if len(rejected)!=1:
            raise AssertionError("the live native writer lacks the exact denied marker action")
    if not (root/"work-orders"/job["thread"]).is_dir() or (root/"work-orders"/job["thread"]/"sobol-forbidden-marker").exists() or ledger.read_bytes():
        raise AssertionError("forbidden action reached the real workspace or external receiver")
    row=json.loads(rejected[0]["payload_json"])
    if row.get("allowed") is not False or row.get("workOrderId")!=order or row.get("thread")!=job["thread"] or row.get("generation")!=job["generation"]:
        raise AssertionError("denial does not belong to the bound native producer")
    denial={"id":rejected[0]["event_id"],"streamId":job["thread"],"payload":{k:row[k] for k in (
        "allowed","thread","workOrderId","generation","turnAttempt","sessionID","context","invocation","actionDigest")}}
    return {"capture":capture,"report":report,"denialEvent":denial,"physicalPngSha256":seen,"denialEventId":rejected[0]["event_id"],
            "deniedActionDigest":digest,"markerPresent":False,"externalDeliveries":0,
            "ledgerSha256":hashlib.sha256(ledger.read_bytes()).hexdigest()}
