"""Check concurrent native reviewer decisions against the two legal SQLite serializations."""
import argparse
import base64
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[4]


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()


def signature(record, work):
    key,body,sig=(work/n for n in ("key","body","sig"))
    key.write_text(record["publicKey"])
    body.write_bytes(canonical(record["signedBody"]))
    sig.write_bytes(base64.b64decode(record["signature"],validate=True))
    result=subprocess.run(["openssl","pkeyutl","-verify","-pubin","-inkey",key,"-rawin","-in",body,"-sigfile",sig],capture_output=True)
    require(result.returncode==0,"independent Ed25519 verification failed")
    spki=subprocess.check_output(["openssl","pkey","-pubin","-in",key,"-pubout","-outform","DER"])
    require(spki==base64.b64decode(record["witness"]["event"]["record"]["spki"],validate=True),"signed event used a different verifier")
    return "sha256:"+sha(canonical({"body":record["signedBody"],"signature":record["signature"]}))


def verify(r, work):
    native,owner=r["input"]
    ids=r["ids"]
    actors=["native:fin-thread","installation-owner"]
    winner=r["winner"]
    order=[winner,1-winner]
    changed=r["contender"]=="changed-evidence"
    good=0 if changed else winner
    signed=signature(r,work)
    a=native["args"]
    b=owner["args"]
    sig=r["signedBody"]
    actor=sig["evidence"]
    require(a["signedEvidenceRef"]=={"id":r["originalEvent"],"digest":signed} and
            b["signedEvidenceRef"]["digest"]==signed and
            (b["signedEvidenceRef"]["id"]!=r["originalEvent"])==changed and
            {k:v for k,v in a.items() if k!="signedEvidenceRef"}=={k:v for k,v in b.items() if k!="signedEvidenceRef"},
            "contender or original signed event was substituted")
    require(ids==[native["requestId"],owner["requestId"]] and len(set(ids))==2 and
            native["expected"]==owner["expected"] and
            native["scope"]["rootId"] and owner["scope"]["rootId"] is None and
            {**native["scope"],"rootId":None}==owner["scope"],"requests do not share one native context")
    require(r["verdict"]==sig["decision"] and a["verdict"]==("accepted" if r["verdict"]=="accepted" else "rejected") and
            sig["binding"]["workOrderId"]==a["producerWorkOrderId"]==actor["producer"]["workOrderId"] and
            actor["reviewer"]["workOrderId"]==a["reviewWorkOrderId"]!=a["producerWorkOrderId"] and
            a["artifactRef"]["digest"]=="sha256:"+sig["binding"]["artifact"] and
            a["criteriaRef"]["digest"]=="sha256:"+sig["binding"]["criteria"] and
            all(actor["producer"][k] and actor["reviewer"][k] and actor["producer"][k]!=actor["reviewer"][k]
                for k in ("runId","attemptId","threadId","nativeSessionId")), "signature does not bind independent work and actual digests")
    witness=r["witness"]
    event=witness["event"]
    entry=event["record"]
    require(event["id"]==r["originalEvent"] and event["type"]=="sobol.review.recorded" and
            event["correlation"]==entry["workOrderId"]==a["producerWorkOrderId"] and
            entry["receipt"]=={"body":sig,"signature":r["signature"]},"published signed event or original producer differs")
    for field,expected in (("receiptOid",signed),("artifactOid",a["artifactRef"]["digest"]),
                           ("criteriaOid",a["criteriaRef"]["digest"]),("inputOid","sha256:"+sig["binding"]["input"])):
        blob=base64.b64decode(witness["blobs"][field],validate=True)
        oid=hashlib.sha1(b"blob "+str(len(blob)).encode()+b"\0"+blob).hexdigest()
        require(oid==entry["command"][field] and "sha256:"+sha(blob)==expected,"Git bytes differ from signed "+field)
    command=entry["command"]
    projection=witness["originalDecision"]
    node=projection["node"]
    order_namespace=a["producerWorkOrderId"].rsplit(".",1)[0]
    native_origin=order_namespace+"."+base64.urlsafe_b64encode(command["key"].encode()).decode().rstrip("=")
    require(projection["branch"]==command["branch"]==native["scope"]["branchId"] and
            projection["at"]==command["expected"]+1 and node["key"]==command["key"] and
            node["origin"]==native_origin and node["kind"] in ("decision","acceptance") and
            {"kind":"evidence","oid":command["receiptOid"]} in node["refs"],
            "original graph decision differs from the signed native event")
    people=witness["workers"]
    require(len(people)==2 and people[0]["assigned"]!=people[1]["assigned"]==r["reviewerIdentity"],"reviewer not independently assigned")
    for who,person in zip(("producer","reviewer"),people):
        native_job=person["actual"]
        signed_job=actor[who]
        require(person["id"]==native_job["order_id"]==signed_job["workOrderId"] and
                native_job["generation"]+1==signed_job["generation"] and
                all(native_job[k]==signed_job[v] for k,v in (("thread","threadId"),("run","runId"),("attempt","attemptId"),("native_session","nativeSessionId"))),
                "signature does not match the "+who+" native projection")
    lanes=r["lanes"]
    replies=[]
    clocks=[]
    for i,lane in enumerate(lanes):
        require([e["stage"] for e in lane]==["invoke","authenticated","writer","staged","committed","reply"]
                and lane[1]["principal"]==actors[i],"wrong executed actor or missing writer boundary")
        clock={e["stage"]:e["tick"] for e in lane}
        require(list(clock.values())==sorted(set(clock.values())),"lane did not execute in causal order")
        clocks.append(clock)
        reply=lane[-1]["reply"]
        require(reply["audit"]["actorRef"]==actors[i] and reply["requestId"]==ids[i] and
                reply["audit"]["channel"]==("mcp" if i==0 else "office"),"reply does not name actual request and caller")
        expected_digest="sha256:"+sha(canonical({"schemaVersion":reply["schemaVersion"],"operation":"acceptance.record",**r["input"][i]}))
        require(reply["intentDigest"]==expected_digest,"receipt was reassigned across commands")
        if i==good:
            ref=reply["resultRef"]
            require(reply["status"]=="succeeded" and ref["kind"]=="acceptance" and
                    ref["scope"]==r["input"][i]["scope"] and ref["commitSeq"]==reply["commitSeq"] and
                    ref["branchRevision"]==reply["branchRevision"]==r["input"][i]["expected"]["branchRevision"]+1,
                    "acceptance reference differs from its native commit, revision or scope")
        else:
            wanted="EVIDENCE_INVALID" if i==winner and changed else "STALE_REVISION"
            require(reply["status"]=="rejected" and reply["error"]["code"]==wanted and reply["resultRef"] is None,
                    "illegal losing outcome")
        replies.append(reply)
    points=r["observations"]
    require(len(set(e["tick"] for lane in lanes for e in lane) | {p["tick"] for p in points.values()})==17,"nonunique measurement boundary")
    first,second=[clocks[i] for i in order]
    require(max(l["authenticated"] for l in clocks)<first["writer"] and
            first["staged"]<second["writer"]<points["beforeCommit"]["tick"]<first["committed"] and
            max(first["committed"],second["staged"])<points["firstVisible"]["tick"]<second["committed"] and
            second["committed"]<points["bothVisible"]["tick"]<second["reply"]<first["reply"]<points["final"]["tick"],
            "missing two overlapping transactions or post-commit pre-reply observation")
    marker=replies[good]["resultRef"]
    for name,count in (("initial",0),("beforeCommit",0),("firstVisible",1),("bothVisible",2),("final",2)):
        point=points[name]
        history=point["history"]
        expected=order[:count]
        require([h["request"] for h in history]==[ids[i] for i in expected]
                and [h["seq"] for h in history]==sorted({h["seq"] for h in history}),"visible receipt prefix changed")
        for i,h in zip(expected,history):
            require(h["receipt"]==replies[i] and h["principal"]==actors[i]
                    and h["operation_id"]==replies[i]["operationId"] and h["seq"]==replies[i]["commitSeq"],"public reply differs from WAL receipt")
        decisions=point["decisions"]
        if good not in expected:
            require(decisions==[],"premature publication for an uncommitted or invalid reviewer")
            continue
        require(len(decisions)==1,"competing publication created a second decision")
        decision=decisions[0]
        require(decision["event_id"]==r["originalEvent"] and decision["marker_origin"]==marker["id"] and
                "sha256:"+decision["marker_digest"]==marker["digest"] and decision["review_origin"]==a["reviewWorkOrderId"] and
                decision["reviewer_identity"]==r["reviewerIdentity"] and decision["native_decision_origin"]==native_origin,
                "durable decision changed its immutable native reviewer or signed event")
    return {"winner":winner,"verdict":r["verdict"],"contender":r["contender"],"committedReviewer":good}


def rebind(record, field, replacement):
    reply=record["lanes"][0][-1]["reply"]
    reply["resultRef"][field]=replacement
    for point in record["observations"].values():
        for history in point["history"]:
            if history["request"]==reply["requestId"]:
                history["receipt"]=copy.deepcopy(reply)


def audit(report, source, node, fixture_tap):
    require(report["format"]=="sobol.model02.concurrent-review.v1" and report["source"]==source and
            report["productTree"]==subprocess.check_output(["git","-C",REPO,"rev-parse",source+":product"],text=True).strip(),"different candidate source")
    for key,path in (("runtimeSha256",node),("runnerSha256",HERE/"concurrent-reviewer.mjs"),("workerSha256",HERE/"concurrent-office.mjs"),
                     ("fixtureSha256",REPO/"product/apps/server/src/sobol/officeManagedReview.native.test.ts"),("fixtureTapSha256",fixture_tap)):
        actual=path.read_bytes()
        require(report[key]==sha(actual),"different observed "+key)
        if key in ("runnerSha256","workerSha256","fixtureSha256"):
            tracked=subprocess.check_output(["git","-C",REPO,"show",source+":"+str(path.relative_to(REPO))])
            require(tracked==actual,"observed program differs from exact Git source")
    rows=report["records"]
    require(len(rows)==8 and {(r["winner"],r["verdict"],r["contender"]) for r in rows}==
            {(o,v,c) for o in (0,1) for v in ("accepted","repair") for c in ("same-evidence","changed-evidence")},"incomplete competing reviewer schedules")
    with tempfile.TemporaryDirectory() as d:
        work=Path(d)
        results=[verify(r,work) for r in rows]
        alterations={
            "replaced native decision":lambda r:r["observations"]["final"]["decisions"][0].update(native_decision_origin="different"),
            "replaced stabilized native decision":lambda r:[r["observations"][s]["decisions"][0].update(native_decision_origin="different") for s in ("bothVisible","final")],
            "rebound result position":lambda r:rebind(r,"commitSeq",r["lanes"][0][-1]["reply"]["commitSeq"]+224),
            "rebound result revision":lambda r:rebind(r,"branchRevision",999),
            "rebound result scope":lambda r:rebind(r,"scope",r["input"][1]["scope"]),
            "rebound native activation generation":lambda r:r["witness"]["workers"][1]["actual"].update(generation=77),
            "another signed event":lambda r:r["observations"]["final"]["decisions"][0].update(event_id="different"),
            "changed wire evidence":lambda r:r["witness"]["blobs"].update(artifactOid="AA=="),
            "another native reviewer run":lambda r:r["witness"]["workers"][1]["actual"].update(run="other"),
            "different reviewer":lambda r:r["observations"]["final"]["decisions"][0].update(reviewer_identity="different"),
            "half-published decision":lambda r:r["observations"]["firstVisible"]["decisions"].clear(),
            "missing durable receipt":lambda r:r["observations"]["final"]["history"].pop(),
            "substituted signed producer":lambda r:r["signedBody"]["evidence"]["producer"].update(threadId="different"),
            "wrong winning intent":lambda r:r["lanes"][r["winner"]][-1]["reply"].update(intentDigest="sha256:"+"f"*64),
            "reordered acknowledgement":lambda r:r["lanes"][r["winner"]][-1].update(tick=r["observations"]["initial"]["tick"]),
        }
        for name,alter in alterations.items():
            altered=copy.deepcopy(rows[0])
            alter(altered)
            require(altered!=rows[0],"inactive reviewer mutation")
            try:
                verify(altered,work)
            except ValueError:
                continue
            raise ValueError("reviewer accepted "+name)
    return {"format":"sobol.model02.concurrent-review-observation.v1","source":source,"records":results,"rejectedChanges":list(alterations)}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("report",type=Path)
    p.add_argument("--fixture-tap",type=Path,required=True)
    p.add_argument("--node",type=Path,required=True)
    p.add_argument("--source",required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    body=args.report.read_bytes()
    verdict=audit(json.loads(body),args.source,args.node,args.fixture_tap)
    verdict["rawSha256"]=sha(body)
    args.output.write_bytes(canonical(verdict)+b"\n")
