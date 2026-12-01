"""Recompute the four installed read and advertised-capability cases from their original journals."""
import ast
import base64
from datetime import datetime
import json
import math
import re

from assess import canonical, require
from review_mcp_routes import Checks

TOOL = "mcp.tools/call"
ORG = "sobol_organization_get"
TABLES = {
    "sobol_org_events", "sobol_org_branches", "sobol_org_versions", "sobol_org_receipts",
    "sobol_control_commits", "sobol_model_attempts", "sobol_tool_reservations", "sobol_control_declared_effects",
    "orchestration_v2_effect_outbox", "orchestration_v2_projection_run_attempts",
    "orchestration_v2_projection_runtime_requests", "orchestration_v2_projection_turn_items",
}


def digest(value):
    return isinstance(value,str) and re.fullmatch(r"[a-f0-9]{64}",value) is not None


def same(a, b):
    """Compare JSON values without equating booleans and numbers."""
    return canonical(a) == canonical(b)


def actions(rows):
    return [r["action"] for r in rows]


def args(row, name):
    require(row["action"]==TOOL and row["request"]["name"]==name, "different native MCP operation")
    return row["request"]["arguments"]


def answered(row):
    require("error" not in row and isinstance(row.get("response"),dict), "missing successful MCP response")
    return row["response"]


def refused(row, code, rpc_code=None):
    require("response" not in row and row["error"]["type"]=="ProtocolFailure","required protocol refusal absent")
    message = row["error"]["message"]
    if rpc_code:
        return message == f"MCP {rpc_code}: {code}"
    name = row["request"]["name"]
    prefix = f"{name} rejected a valid qualification call: "
    if not message.startswith(prefix) or len(message)>16384:
        return False
    try:
        parts = ast.literal_eval(message[len(prefix):])
        if not isinstance(parts,list) or len(parts)!=1 or parts[0]["type"]!="text":
            return False
        envelope = json.loads(parts[0]["text"])
        return envelope["schemaVersion"]=="sobol.office-mcp.v1" and envelope["error"]["code"]==code
    except (ValueError,SyntaxError,KeyError,TypeError):
        return False


def query(scope, point=None, filters=None):
    return {"scope":scope, "args":filters or {}, "readPoint":point or {"mode":"live"}}


def uri(scope, point):
    desc = {"kind":"state","subjectId":None,"scope":scope,"readPoint":point}
    raw = json.dumps(desc,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    return "sobol://v1/state/" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def replay(rows):
    c = Checks()
    c.check(actions(rows)==["receiver.standard-native-turn","receiver.replay-witness"]+[TOOL]*12+["receiver.replay-witness"],
            "unbounded replay or unexpected activity")
    positive = answered(rows[0])
    c.check(rows[0]["request"]=={"modelBoundary":"loopback-deterministic"} and positive["scope"]=="ordinary-T3-thread"
            and type(positive["physicalRequests"]) is int and positive["physicalRequests"]==1 and all(positive[k] for k in ("nativeProject","nativeThread","nativeRun","providerModel"))
            and digest(positive["requestSha256"]) and digest(positive["responseSha256"]), "no physical model positive control")
    before, after = rows[1], rows[-1]
    c.check(type(before["physicalModelRequests"]) is int and type(after["physicalModelRequests"]) is int and
            before["physicalModelRequests"]==after["physicalModelRequests"]==1 and
            before["physicalRequestDigests"]==after["physicalRequestDigests"]==[positive["requestSha256"]], "physical request count changed")
    c.check(set(before["tables"])==TABLES and set(after["tables"])==TABLES, "missing canonical, tool, attempt or effect table")
    for name in sorted(TABLES):
        a,b = before["tables"][name],after["tables"][name]
        d = a["rowDigests"]
        c.check(isinstance(d,list) and type(a["rows"]) is int and a["rows"]==len(d) and sorted(d)==d
                and all(digest(x) for x in d) and same(a,b), "row count or content changed across read-only replay: "+name)
    c.check(all(before["tables"][k]["rows"]>0 for k in ("sobol_org_events","sobol_org_versions","sobol_control_commits",
                                                         "orchestration_v2_projection_run_attempts")), "unexercised canonical state")
    live = answered(rows[2])
    scope = args(rows[2],ORG)["scope"]
    point = live["readPoint"]
    c.check(args(rows[2],ORG)==query(scope) and point["branchId"]==scope["branchId"] and type(point["commitSeq"]) is int
            and point["commitSeq"]>0 and live["data"]["organizationId"]==scope["organizationId"] and live["data"]["entities"],
            "missing live canonical cut")
    cut = {"mode":"at","branchId":scope["branchId"],"commitSeq":point["commitSeq"]}
    for i,op in enumerate(("organization_get","branches_list","resources_get","work_orders_list","events_read")):
        a,b = rows[3+i*2:5+i*2]
        q = query(scope,cut,{"afterCommitSeq":0} if op=="events_read" else {})
        c.check(args(a,"sobol_"+op)==args(b,"sobol_"+op)==q and same(answered(a),answered(b))
                and answered(a)["readPoint"]==point and isinstance(answered(a)["data"],dict),
                "fixed read, repeated operation or canonical result differs")
    c.check(args(rows[-2],ORG)==query(scope) and same(answered(rows[-2]),live) and same(answered(rows[3])["data"],live["data"]),
            "live canonical state changed")
    return c.count


def history(rows):
    c = Checks()
    c.check(actions(rows)==["native.owner-http.organization"]*3+["receiver.native-writes-finished"]+
            ["native.owner-rpc"]*2+["native.owner-http.grant"]+[TOOL]*3,"incomplete native history sequence")
    init,root,child=(r["request"] for r in rows[:3])
    start=answered(rows[0])
    branch = init["branch"]
    c.check(init["op"]=="init" and start["branch"]==branch and start["at"]==0 and
            root["request"]!=child["request"] and root["entity"]["parent"] is None
            and child["entity"]["parent"]==root["entity"]["key"], "native setup did not build two related revisions")
    for i,(command,row) in enumerate(((root,rows[1]),(child,rows[2])),1):
        res=answered(row)
        c.check(command["op"]=="put" and command["branch"]==res["branch"]==branch and command["expected"]==i-1 and
                command["entity"]["key"]==res["key"] and res["at"]==i,"wrong original native write")
    first_reply=answered(rows[4])
    scope=rows[4]["request"]["payload"]["input"]["scope"]
    first=first_reply["value"]
    point=first["readPoint"]
    joined=point["commitSeq"]
    c.check(scope["branchId"]==branch and scope["organizationId"]==answered(rows[1])["id"]
            and rows[4]["request"]=={"tag":"sobol.officeQuery","payload":{"operation":"organization.get","input":query(scope)}}
            and first_reply["_tag"]=="Success" and rows[3]["throughRevision"]==point["branchRevision"]==2
            and point["branchId"]==branch,"ordinal writes not joined to the first public read")
    coverage=first["coverage"]
    c.check(coverage["history"]["timeMapping"]=="partial" and coverage["history"]["ordinalOnlyThroughCommitSeq"]==joined
            and any(g["layer"]=="timestamps" and g["untilCommitSeq"]==joined for g in coverage["gaps"]),
            "native timestamp gap not acknowledged")
    listing=answered(rows[5])
    grant=answered(rows[6])
    c.check(rows[5]["request"]=={"tag":"sobol.officeQuery","payload":{"operation":"branches.list","input":query(scope)}}
            and listing["_tag"]=="Success" and any(b["id"]==branch and b["policyRevision"]<grant["policyRevision"]
                                                   for b in listing["value"]["data"]["items"])
            and rows[6]["request"]=={"scope":scope,"permissions":["sobol:read","sobol:history:read"]}
            and grant["commitSeq"]>joined,"different latest grant or branch")
    events=answered(rows[7])["data"]["events"]
    c.check(args(rows[7],"sobol_events_read")==query(scope,filters={"afterCommitSeq":0})
            and [(e["observation"],e["type"],e["commitSeq"]) for e in events]==
                [("native","coverage.changed",joined),("domain","coverage.changed",grant["commitSeq"])]
            and all(e["branchId"]==branch and e["sourceOccurredAt"] is None for e in events),
            "invented native events or source times")
    timestamp=lambda value:datetime.fromisoformat(value.replace("Z","+00:00"))
    unknown,known=rows[3]["wallTime"],events[0]["recordedAt"]
    c.check(timestamp(unknown).utcoffset() is not None and timestamp(known)>timestamp(unknown), "publication did not follow ordinal writes")
    for row,clock in ((rows[8],unknown),(rows[9],known)):
        c.check(args(row,ORG)==query(scope,{"mode":"time","branchId":branch,"recordedAt":clock,"resolution":"at_or_before"}),
                "different timestamp, scope or resolution")
    c.check(refused(rows[8],"HISTORY_TIME_UNAVAILABLE") and answered(rows[9])["readPoint"]==point
            and same(answered(rows[9])["data"],first["data"]),"gap or actual publication did not resolve as required")
    return c.count


def paging(rows):
    c=Checks()
    require(len(rows)>=16, "incomplete pagination journal")
    c.check(actions(rows[:5])==[TOOL]*5 and actions(rows[-11:])==[TOOL]*4+["mcp.resources/read",TOOL]*2+
            ["receiver.elapsed-since-cursor",TOOL,TOOL],"incomplete native pagination controls")
    scope=args(rows[0],ORG)["scope"]
    live={"mode":"live"}
    base=answered(rows[0])
    entities=base["data"]["entities"]
    point=base["readPoint"]
    at={"mode":"at","branchId":scope["branchId"],"commitSeq":point["commitSeq"]}
    first=answered(rows[1])
    start_cursor=first["page"]["nextCursor"]
    def page(cursor=None, target=scope, filters=None, limit=1):
        return {**query(target,filters=filters),"page":{"limit":limit,**({"cursor":cursor} if cursor is not None else {})}}
    c.check(args(rows[0],ORG)==query(scope) and args(rows[1],ORG)==page() and first["readPoint"]==point
            and point["branchId"]==scope["branchId"] and bool(start_cursor)
            and base["page"]["hasMore"] is False and len(entities)>1,"missing fixed-cut complete baseline")
    c.check(args(rows[2],"sobol_branches_list")==query(scope) and args(rows[3],ORG)==query(scope)
            and answered(rows[3])["readPoint"]==point,"mutation preflight used another scope")
    mutation=answered(rows[4])
    cmd=args(rows[4],"sobol_work_order_create")
    c.check(cmd["scope"]==scope and cmd["requestId"]==mutation["requestId"] and mutation["status"]=="succeeded"
            and mutation["audit"]["operation"]=="workOrder.create" and mutation["audit"]["channel"]=="mcp"
            and mutation["resultRef"]["kind"]=="workOrder" and mutation["commitSeq"]>point["commitSeq"],
            "no intervening committed native write")
    pages=[first]
    for row in rows[5:-11]:
        last=pages[-1]["page"]
        c.check(last["hasMore"] is True and isinstance(last["nextCursor"],str) and bool(last["nextCursor"])
                and args(row,ORG)==page(last["nextCursor"]), "broken original cursor chain")
        pages.append(answered(row))
    c.check(all(p["readPoint"]==point and type(p["page"]["returned"]) is int
                and p["page"]["returned"]==len(p["data"]["entities"])==1 for p in pages)
            and pages[-1]["page"]["hasMore"] is False and pages[-1]["page"]["nextCursor"] is None and
            same([e for p in pages for e in p["data"]["entities"]],entities) and len({e["id"] for e in entities})==len(entities),
            "continuations moved cut or changed the baseline rows")
    malformed,filtered,foreign,over,live_desc,live_query,fixed_desc,fixed_query,elapsed,expired,fresh=rows[-11:]
    invalid=args(malformed,ORG)["page"]["cursor"]
    c.check(invalid=="not-a-receiver-cursor" and invalid!=start_cursor and args(malformed,ORG)==page(invalid)
            and refused(malformed,"CURSOR_EXPIRED"),"malformed cursor not refused")
    c.check(args(filtered,ORG)==page(start_cursor,filters={"includeInactive":False}) and refused(filtered,"CURSOR_EXPIRED"),
            "filter substitution not refused")
    other={**scope,"rootId":entities[0]["id"]}
    c.check(other!=scope and args(foreign,ORG)==page(start_cursor,target=other) and refused(foreign,"CURSOR_EXPIRED"),
            "foreign-scope cursor not refused")
    c.check(args(over,ORG)==page(limit=201) and refused(over,"INVALID_ARGUMENT",rpc_code=-32602),"oversized page was not refused")
    for desc,q,selector in ((live_desc,live_query,live),(fixed_desc,fixed_query,at)):
        c.check(desc["request"]=={"uri":uri(scope,selector)} and args(q,ORG)==query(scope,selector)
                and same(answered(desc),answered(q)) and answered(desc)["readPoint"]["branchId"]==scope["branchId"],
                "resource descriptor and actual query disagree")
    c.check(same(answered(fixed_desc)["data"],base["data"]) and answered(fixed_desc)["readPoint"]==point
            and answered(live_desc)["readPoint"]["commitSeq"]>=mutation["commitSeq"]
            and mutation["resultRef"]["id"] in {e["id"] for e in answered(live_desc)["data"]["entities"]}-
                                              {e["id"] for e in entities}, "live and fixed resource failed to distinguish the write")
    seconds=elapsed["seconds"]
    c.check(type(seconds) in (float,int) and math.isfinite(seconds) and seconds>=300 and args(expired,ORG)==page(start_cursor)
            and refused(expired,"CURSOR_EXPIRED") and args(fresh,ORG)==page() and bool(answered(fresh)["page"]["nextCursor"])
            and answered(fresh)["readPoint"]["commitSeq"]>point["commitSeq"], "expiry or fresh positive control missing")
    return c.count


def no_push(rows):
    c=Checks()
    c.check(actions(rows)==["mcp.initialize","mcp.resources/subscribe","receiver.push-profile"],
            "polling, unexpected action or missing notification control")
    initial=answered(rows[0])
    c.check(rows[0]["request"]=={"protocolVersion":"2025-06-18"} and initial["protocolVersion"]=="2025-06-18"
            and initial["capabilities"]["resources"]["subscribe"] is False,"push did not negotiate the absent legacy capability")
    resource=rows[1]["request"]["uri"]
    prefix="sobol://v1/state/"
    require(isinstance(resource,str) and resource.startswith(prefix) and len(resource)<=8192,"unexpected subscription resource")
    token=resource[len(prefix):]
    desc=json.loads(base64.b64decode(token+"="*(-len(token)%4),altchars=b"-_",validate=True))
    c.check(desc["kind"]=="state" and desc["subjectId"] is None and desc["readPoint"]=={"mode":"live"}
            and all(desc["scope"].get(k) for k in ("branchId","organizationId")) and resource==uri(desc["scope"],desc["readPoint"])
            and refused(rows[1],"UNSUPPORTED_CAPABILITY",rpc_code=-32601),"other resource or unrelated subscription denial")
    profile=rows[2]
    c.check(profile["protocol"]==initial["protocolVersion"] and profile["capability"] is False and
            profile["push"]=="NOT_QUALIFIED" and type(profile["pollRequests"]) is int and profile["pollRequests"]==0,
            "legacy profile credited polling or push")
    return c.count


READS = {"MC-12":replay,"MC-13":history,"MC-14":paging,"MC-18":no_push}
