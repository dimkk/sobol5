"""Independently interpret a retained UT-01 component observation using its public rows."""
import base64
import hashlib
import json
import re


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def require(value, reason):
    if not value:
        raise ValueError(reason)


COLUMNS = {"versions": ("digest", "body"), "events": ("branch", "rev", "kind", "subject", "value"),
           "receipts": ("request", "digest", "reply")}
TABLES = {"branches", "points", "imports", "approvals", *COLUMNS}
LABELS = """create-root create-team create-job edit-from-genesis edit-from-checkpoint genesis-checkpoint-tail
exact-retry same-request-other-command stale-revision dangling-parent cycle immutable-kind pause paused-write resume
unknown-native-effect reconcile-without-proof complete-effect-reconciliation canonical-resolution-retry
interrupted-reconciliation-prefixes damaged-history-refused""".split()
INVALID = {
    "same-request-other-command": "request id reused with different command", "stale-revision": "stale target revision",
    "dangling-parent": "missing parent", "cycle": "cyclic hierarchy", "immutable-kind": "origin kind is immutable",
    "paused-write": "scope paused", "reconcile-without-proof": "immutable reconciliation evidence required",
}


def one(rows, **fields):
    result = [row for row in rows if all(row[k] == v for k, v in fields.items())]
    require(len(result) == 1, "ambiguous or missing native row")
    return result[0]


def instance(namespace, key):
    def enc(raw):
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return "s5." + enc(bytes.fromhex(namespace)) + "." + enc(key.encode())


def history(db, branch, at, ancestry=()):
    require(branch not in ancestry and type(at) is int and at >= 0, "invalid historical ancestry or cut")
    record = one(db["branches"], branch=branch)
    namespace = record["namespace"]
    require(re.fullmatch(r"[a-f0-9]{32}", namespace) and record["imported"] is None, "foreign branch namespace")
    nodes, fences = {}, {}
    if record["base"]:
        cp = one(db["points"], digest=record["base"])
        parent = history(db, cp["branch"], cp["at"], ancestry + (branch,))
        snapshot = {"format":"sobol.org.snapshot.v1", "source":parent["branch"], "sourceId":parent["namespace"],
                    "at":parent["at"], "root":None, "scope":"subtree", "nativeCoverage":"unavailable", "entities":parent["entities"]}
        require(digest(snapshot) == cp["digest"] and cp["root"] is None and cp["scope"] == "subtree"
                and cp["coverage"] == "unavailable" and cp["observations"] == "[]", "foreign checkpoint or coverage")
        for ent in parent["entities"]:
            nodes[ent["key"]] = {**ent,"state":"reconcile"} if ent.get("state") == "unknown" and ent["kind"] == "effect" else ent
    events = [e for e in db["events"] if e["branch"] == branch and e["rev"] <= at]
    require([e["rev"] for e in events] == list(range(1, at+1)), "discontinuous event history")
    for e in events:
        if e["kind"] == "put":
            version = one(db["versions"], digest=e["value"])
            node = json.loads(version["body"])
            require(version["body"] == canonical(node).decode() and digest(node) == version["digest"]
                    and node["key"] == e["subject"], "unbound immutable version")
            nodes[node["key"]] = node
        else:
            fence = json.loads(e["value"])
            require(digest(fence) == e["subject"] and ("pause" == e["kind"] or e["kind"] == "resume" and e["subject"] in fences),
                    "unbound pause or resume")
            if e["kind"] == "pause":
                fences[e["subject"]] = fence
            else:
                del fences[e["subject"]]
    for node in nodes.values():
        seen = {node["key"]}
        parent = node["parent"]
        while parent is not None:
            require(parent in nodes and parent not in seen, "dangling or cyclic projection")
            seen.add(parent)
            parent = nodes[parent]["parent"]
    return {"branch":branch, "namespace":namespace, "at":at, "entities":[nodes[k] for k in sorted(nodes)], "fences":list(fences.values())}


def expected_invalid(label, command, db, current, effect_key):
    entity = command.get("entity", {})
    by_key = {ent["key"]:ent for ent in current["entities"]}
    if label == "same-request-other-command":
        return one(db["receipts"],request=command["request"])["digest"] != digest(command) and entity["text"] == "Other"
    if label == "stale-revision":
        return command["expected"] < current["at"] and entity["parent"] in by_key
    if label == "reconcile-without-proof":
        return command["op"] == "reconcile" and command["refs"] == [] and command["key"] == effect_key and by_key[effect_key]["state"] == "reconcile"
    if label == "paused-write":
        return command["expected"] == current["at"] and {"root":entity["parent"],"scope":"subtree"} in current["fences"]
    if command["expected"] != current["at"]:
        return False
    if label == "dangling-parent":
        return entity["parent"] not in by_key
    if label == "cycle":
        return by_key[entity["parent"]]["parent"] == entity["key"]
    return label == "immutable-kind" and entity["kind"] != by_key[entity["key"]]["kind"]


def audit(report):
    checks = 0
    def check(value, reason):
        nonlocal checks
        require(value, reason)
        checks += 1
    objects = report["objects"]
    check(report["format"] == "sobol.h2.org-transition-controls.v1" and report["component"] == "UT-01" and report["status"] == "observed",
          "different observation kind or outcome")
    check(len(objects) == 58 and all(digest(v) == k for k,v in objects.items()), "original object envelope differs")
    rows = report["cases"]
    check([r["label"] for r in rows] == LABELS and report["sequenceSha256"] == digest(
        [[r["label"],r.get("command", r.get("observation"))] for r in rows]), "incomplete or rearranged controls")
    f = report["fixture"]
    check(digest(f) == report["fixtureSha256"] == "935b98801c006b8a3b98fc28c1f071650cb0dbd667294cac3b34c621f13c8a2e", "different fixture")
    cases = {r["label"]: r for r in rows}
    initial = objects[cases["create-root"]["before"]]
    namespace = one(initial["branches"],branch="unit")["namespace"]
    check(len(initial["branches"]) == 1 and set(initial) == TABLES and all(not initial[k] for k in TABLES-{"branches"}),
          "initial protected state was not empty")
    def db(ref):
        state = objects[ref]
        check(set(state) == TABLES and not state["imports"] and not state["approvals"], "unaccounted protected effects")
        return state
    def declared_transition(row):
        before, after, plan = db(row["before"]),db(row["after"]),objects[row["plan"]]
        expected = {k:list(v) for k,v in before.items()}
        for entry in plan["writes"]:
            table, values = entry["table"],entry["params"]
            check(table in COLUMNS and len(values)==len(COLUMNS[table]), "invalid proposed DML")
            expected[table].append(dict(zip(COLUMNS[table],values)))
        check(expected == after, "partial, missing or additional protected database change")
        point = objects[row["point"]]
        check(point == history(after,point["branch"],point["at"]), "historical fold differs from retained snapshot")
        return plan, point
    def bridge(branch, label, prefix, source_cut):
        before, after = db(cases[label]["after"]), db(cases[prefix].get("pre") or cases[prefix]["before"])
        target = one(after["branches"],branch=branch)
        cp = one(after["points"],digest=target["base"])
        command = {"op":"checkpoint","branch":"unit","request":("effect" if branch=="recovered" else "unit")+"-checkpoint"}
        fork = {"op":"fork","branch":branch,"request":("effect" if branch=="recovered" else "unit")+"-fork","checkpoint":target["base"]}
        saved = history(before, "unit", source_cut)
        cp_receipt={"branch":"unit","at":source_cut,"checkpoint":cp["digest"],"entities":len(saved["entities"]),"nativeCoverage":"unavailable"}
        fork_receipt={"branch":branch,"namespace":target["namespace"],"at":0,"checkpoint":cp["digest"]}
        expected = {k:list(v) for k,v in before.items()}
        expected["branches"].append(target); expected["points"].append(cp)
        for cmd,reply in ((command,cp_receipt),(fork,fork_receipt)):
            expected["receipts"].append({"request":cmd["request"],"digest":digest(cmd),"reply":canonical(reply).decode()})
        check(expected==after and cp["branch"]=="unit" and cp["at"]==source_cut and target["namespace"]!=namespace,
              "hidden state change during checkpoint or fork")
        return history(after,branch,0)
    fork_point = bridge("tail","create-job","edit-from-genesis",3)
    recovery_point = bridge("recovered","unknown-native-effect","reconcile-without-proof",7)
    check(fork_point["namespace"] != recovery_point["namespace"], "fork identity reused")
    prior = cases["create-root"]["before"]
    effect_key = None
    for row in rows:
        label=row["label"]
        if label in ("genesis-checkpoint-tail","interrupted-reconciliation-prefixes","damaged-history-refused"):
            continue
        if label in ("edit-from-genesis","reconcile-without-proof"):
            prior=row.get("before") or row["pre"]
        check((row.get("before") or row.get("pre")) == prior, "sequence crossed an unobserved database change")
        if label in INVALID:
            cmd=objects[row["command"]]
            state=db(row["pre"])
            at=sum(e["branch"]==cmd["branch"] for e in state["events"])
            check(row["post"]==row["pre"] and row["reason"]==INVALID[label] and type(row["reads"]) is int and row["reads"]>0
                  and type(row["proposedWrites"]) is int and row["proposedWrites"]==0 and expected_invalid(label,cmd,state,history(state,cmd["branch"],at),effect_key),
                  "invalid command or protected-state refusal was not observed")
            continue
        plan,point=declared_transition(row)
        prior=row["after"]
        writes=plan["writes"]
        if label=="unknown-native-effect":
            obs=objects[row["observation"]]
            effect_key="n."+digest(["external",namespace,"job",obs["attemptId"],obs["turnItemId"]])[:38]
            effect=one(point["entities"],key=effect_key)
            check(obs=={"format":"sobol.native-tool-effect.v1","operationId":"test-operation","actionDigest":"sha256:"+hashlib.sha256(f["effectAction"].encode()).hexdigest(),
                        "workOrderId":instance(namespace,"job"),"threadId":"test-thread","runId":"test-run","attemptId":"test-attempt","generation":1,
                        "providerThreadId":"test-provider","turnItemId":"test-item","nativeItemId":None} and point["branch"]=="unit" and point["at"]==7
                  and effect=={"key":effect_key,"parent":"job","origin":instance(namespace,effect_key),"kind":"effect","state":"unknown",
                               "links":[],"refs":[],"text":canonical(obs).decode()} and [w["table"] for w in writes]==["versions","events"]
                  and plan["reply"] is None and row["lateWrites"]==0 and row["conflict"]=="conflicting native external effect", "unexpected effect identity or publication")
            continue
        cmd, reply = objects[row["command"]],plan["reply"]
        check(point["branch"]==reply["branch"]==cmd["branch"] and point["at"]==reply["at"], "receipt belongs to another point")
        if label in ("exact-retry","canonical-resolution-retry"):
            earlier=cases["edit-from-genesis" if label=="exact-retry" else "complete-effect-reconciliation"]
            check(row["command"]==earlier["command"] and reply==objects[earlier["plan"]]["reply"] and not writes and row["before"]==row["after"],
                  "retry changed command, receipt or database")
            continue
        cp=one(db(row["after"])["receipts"],request=cmd["request"])
        check(cp["digest"]==digest(cmd) and cp["reply"]==canonical(reply).decode(), "unbound committed command receipt")
        if cmd["op"] in ("pause","resume"):
            fence={"root":"team","scope":"subtree"}
            check(label==cmd["op"] and reply=={"branch":"unit","at":5 if label=="pause" else 6,**fence,"paused":label=="pause"}
                  and point["fences"]==([fence] if label=="pause" else []) and [w["table"] for w in writes]==["events","receipts"], "wrong fence")
        else:
            key=cmd["entity"]["key"] if cmd["op"]=="put" else cmd["key"]
            ent=one(point["entities"],key=key)
            check(reply=={"branch":cmd["branch"],"at":cmd["expected"]+1,"key":key,"id":instance(point["namespace"],key),"digest":digest(ent)}
                  and ent["origin"]==instance(namespace,key) and [w["table"] for w in writes]==(["events","receipts"] if label=="edit-from-checkpoint" else ["versions","events","receipts"]),
                  "wrong entity, original identity or immutable publication")
            if cmd["op"]=="put":
                expected={k:v for k,v in cmd["entity"].items()}
                check(all(ent[k]==v for k,v in expected.items()) and (key,ent["kind"],ent["parent"]) in map(tuple,f["entities"])
                      and (key!="job" or ent["text"]==(f["initialTitle"] if label=="create-job" else f["revisedTitle"])), "wrong declared entity")
    replay=cases["genesis-checkpoint-tail"]; state=db(cases["edit-from-checkpoint"]["after"])
    cold,fixed,tail,snapshot=[objects[replay[k]] for k in ("cold","fixed","tail","checkpoint")]
    check(cold==history(state,"unit",0) and fixed==history(state,"unit",4) and tail==history(state,"tail",1) and fixed["entities"]==tail["entities"]
          and snapshot["entities"]==fork_point["entities"]==history(state,"unit",3)["entities"]
          and snapshot["digest"]==digest({k:v for k,v in snapshot.items() if k!="digest"})==one(state["branches"],branch="tail")["base"], "genesis or checkpoint fold differs")
    fault=cases["interrupted-reconciliation-prefixes"]; success=cases["complete-effect-reconciliation"]
    original=objects[fault["effectBefore"]]; done=objects[fault["effectAfter"]]
    evidence=f["evidence"].encode()
    oid=hashlib.sha1(b"blob "+str(len(evidence)).encode()+b"\x00"+evidence).hexdigest()
    cmd=objects[fault["command"]]; plan=objects[success["plan"]]
    check(fault["pre"]==success["before"] and fault["whole"]==success["after"]==cases["canonical-resolution-retry"]["after"]
          and fault["command"]==success["command"] and objects[fault["receipt"]]==plan["reply"] and cmd["key"]==effect_key
          and cmd["state"]=="settled" and cmd["refs"]==[{"kind":"evidence","oid":oid}] and original==one(recovery_point["entities"],key=effect_key)
          and original["state"]=="reconcile" and done=={**original,"state":"settled","refs":cmd["refs"]} and digest(done)==plan["reply"]["digest"], "wrong reconciliation evidence")
    prefixes=fault["prefixEvidence"]
    check([p["afterWrite"] for p in prefixes]==[1,2,3], "missing interrupted write prefix")
    for cut,p in enumerate(prefixes,1):
        check(objects[p["seen"]]==plan["writes"][:cut] and p["post"]==fault["pre"] and objects[p["point"]]==recovery_point, "partial state survived interruption")
    damaged=cases["damaged-history-refused"]
    check(damaged=={"label":"damaged-history-refused","branch":"unit","cut":7,"reason":"event ordinal mismatch","before":prior,"after":prior},
          "damaged history was not refused at the original cut")
    return checks
