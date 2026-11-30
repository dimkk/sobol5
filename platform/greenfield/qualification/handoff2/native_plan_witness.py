"""Observe the stock producer's actual recordPlan call and its next model request."""
from contextlib import closing
import hashlib
import sqlite3
import json


def objects(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)
    elif isinstance(value, str):
        yield value


def capsule(request):
    prefix = "[Sobol managed work plan] "
    values = [json.loads(part[len(prefix):]) for message in request["messages"] if message["role"] == "user"
              for part in objects(message.get("content")) if part.startswith(prefix)]
    if len(values) != 1:
        raise AssertionError("a physical managed request needs one native producer plan capsule")
    return values[0]


def acknowledgement(request, plan, revision, digest):
    history=request["messages"]
    last=next((i for i in range(len(history)-1,-1,-1) if history[i]["role"]=="tool"),None)
    if last is None or last<1 or history[last-1]["role"]!="assistant":
        raise AssertionError("recordPlan did not produce the immediately preceding tool result")
    result=history[last]
    calls=history[last-1].get("tool_calls") or []
    if (len(calls)!=1 or calls[0]["id"]!=result.get("tool_call_id") or
            calls[0]["function"]["name"]!="recordPlan" or json.loads(calls[0]["function"]["arguments"])!=plan):
        raise AssertionError("the plan acknowledgement refers to a different tool call or input")
    content=result["content"]
    if isinstance(content,list) and len(content)==1 and content[0]["type"]=="text":
        content=content[0]["text"]
    if (not isinstance(content,str) or len(content)>512 or
            json.loads(content)!={"planRevision":revision,"planRef":digest}):
        raise AssertionError("the physical plan tool result lacks its exact native acknowledgement")
    return {"callId":calls[0]["id"], "raw":content, "sha256":hashlib.sha256(content.encode()).hexdigest()}


def record_first(order, steps, revision, handler, *, preview=None):
    plan = {"steps": [{k: row[k] for k in ("text", "verify")} for row in steps]}
    encoded = json.dumps(plan, ensure_ascii=False, separators=(",", ":")).encode()
    expected = "sha256:" + hashlib.sha256(encoded).hexdigest()
    view = {"workOrderId": order, "revision": revision, "planRef": expected, "steps": plan["steps"], "requests": []}

    record_index=1 if preview else 0

    def reply(request, ordinal):
        snap = capsule(request)
        functions = [tool["function"]["name"] for tool in request.get("tools", [])]
        index=len(view["requests"])
        if index <= record_index:
            expected_tools={"recordPlan","browser_screenshot"} if preview else {"recordPlan"}
            if (snap["planRevision"]!=revision-1 or snap["requiresPlan"] is not True or
                    set(functions)!=expected_tools or len(functions)!=len(expected_tools)):
                raise AssertionError("unexpected pre-plan tool catalog or prior revision")
            entry={"ordinal":ordinal,"capture":snap,"tools":functions}
            view["requests"].append(entry)
            if preview:
                decision,physical=preview(request,ordinal,inspect=index==0)
                entry["signedRepair"]=physical
                if index==0:
                    return decision
            return {"name":"recordPlan","arguments":plan}
        if (snap["planRevision"], snap["planRef"], snap["steps"], snap["requiresPlan"]) != (revision, expected, plan["steps"], False):
            raise AssertionError("a later physical model request saw different committed plan bytes")
        entry={"ordinal":ordinal,"capture":snap}
        if len(view["requests"])==record_index+1:
            entry["planAck"]=acknowledgement(request,plan,revision,expected)
        view["requests"].append(entry)
        return handler(request, ordinal)
    return reply, view


def match_office(read, scope, order, witness, *, database, physical):
    public = read("plan.get", scope, arguments={"workOrderId": order})["data"]
    if (public["workOrderId"] != order or public["planVersion"] != witness["revision"]
            or public["planRef"]["digest"] != witness["planRef"] or len(witness["requests"]) < 2
            or [{"text": s["text"], "verify": s["verify"]} for s in public["steps"]] != witness["steps"]):
        raise AssertionError("Office and the physical native producer saw different committed plan versions")
    [index]=[i for i,entry in enumerate(witness["requests"]) if entry.get("planAck")]
    entry=witness["requests"][index]
    prior=witness["requests"][index-1]
    posts={row["ordinal"]:row["bodySha256"] for row in physical}
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=db.execute("""SELECT v.thread,v.context,v.call_id,v.order_id,v.revision,v.digest,v.graph_key,
            e.rev AS graph_revision,e.value AS graph_value,b.body AS graph_body,j.order_key,j.native_session,
            j.attempt AS turn_attempt,j.run AS run_id,
            source.attempt AS preceding_attempt,following.attempt AS following_attempt,
            source.rowid AS preceding_position,following.rowid AS following_position,t.context AS following_context
            FROM sobol_control_plan_versions v JOIN sobol_control_native_orders j ON j.thread=v.thread
            JOIN sobol_control_activations a ON a.id=j.activation
            JOIN sobol_control_native_plan_posts s ON s.thread=v.thread AND s.context=v.context
            JOIN sobol_control_native_physical source ON source.attempt=s.attempt AND source.turn_attempt=j.attempt
            JOIN sobol_control_native_physical following ON following.turn_attempt=j.attempt AND following.kind='primary'
            JOIN sobol_control_native_plan_posts t ON t.thread=j.thread AND t.attempt=following.attempt
            JOIN sobol_control_plan_snapshots snap ON snap.thread=t.thread AND snap.context=t.context
            JOIN sobol_org_events e ON e.branch=a.branch AND e.kind='put' AND e.subject=v.graph_key
            JOIN sobol_org_versions b ON b.digest=e.value
            WHERE source.kind='primary' AND source.body_digest=? AND following.body_digest=?
               AND source.session_id=j.native_session AND following.session_id=j.native_session
               AND source.work_order_id=v.order_id AND following.work_order_id=v.order_id
               AND source.rowid<following.rowid AND NOT EXISTS(
                 SELECT 1 FROM sobol_control_native_physical other
                 WHERE other.turn_attempt=j.attempt AND other.session_id=j.native_session AND other.kind='primary'
                     AND other.rowid>source.rowid AND other.rowid<following.rowid)
               AND v.order_id=? AND v.call_id=? AND v.revision=? AND snap.revision=v.revision AND snap.digest=v.digest""",
            (posts[prior["ordinal"]], posts[entry["ordinal"]], order,entry["planAck"]["callId"], witness["revision"])).fetchall()
    if len(rows)!=1 or rows[0]["digest"]!=witness["planRef"].removeprefix("sha256:"):
        raise AssertionError("native plan record is not the one joining its originating and acknowledging physical POSTs")
    issued = dict(rows[0])
    entity = json.loads(issued["graph_body"])
    committed = json.loads(entity["text"])
    if (hashlib.sha256(issued["graph_body"].encode()).hexdigest() != issued["graph_value"]
            or entity["key"] != issued["graph_key"] or entity["parent"] != issued["order_key"]
            or entity["kind"] != "plan" or entity["state"] != "committed"
            or committed["revision"] != issued["revision"] or committed["sha256"] != issued["digest"]
            or committed["plan"] != {"steps": witness["steps"]}):
        raise AssertionError("The immutable graph entity at that commit is not the issued native plan")
    entry["planAck"].update({"native":issued,"precedingBodySha256":posts[prior["ordinal"]],
                             "followingBodySha256":posts[entry["ordinal"]]})
    return public
