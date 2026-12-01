"""Independently verify redacted raw-wire control exchanges and the installed writer's per-POST wallet."""
from collections import Counter
import hashlib
import json
import re
from urllib.parse import urlsplit

CASES = {"ordinary": 1, "tampered": 0, "missing": 0, "denied": 0, "non200": 0,
         "malformed": 0, "mismatch": 0, "two-steps": 2, "second-denied": 1,
         "retry": 2, "settle-failed": 1, "subagent": None}
TOKEN = re.compile(r"[a-f0-9]{64}\Z")
IDENTITY = ("attemptID", "logicalID", "bodyDigest", "turnAttempt")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def loopback(url):
    parsed = urlsplit(url)
    return (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1") and parsed.port
            and parsed.username is None and parsed.password is None and not parsed.query and not parsed.fragment)


def expected_ack(case, request):
    body = {key: request[key] for key in IDENTITY}
    body.update(allowed=True, workOrderId=case["workOrderId"], generation=case["generation"])
    return body


def response_kind(case, req, result):
    expected = expected_ack(case, req)
    actual = result["ack"]
    # Reconstruct source-defined ACK bytes in the same key order as the
    # receiver's HTTP serialization. This also validates the retained digest.
    if actual == expected:
        wire = json.dumps(expected).encode()
        category = "ok"
    elif isinstance(actual, dict) and actual == {**expected, "bodyDigest": "0" * 64}:
        wire = json.dumps({**expected, "bodyDigest": "0" * 64}).encode()
        category = "mismatch"
    elif actual == {"allowed": False}:
        wire, category = b'{"allowed":false}', "denied"
    elif actual == {}:
        wire, category = b'{}', "non200"
    elif actual is None:
        wire, category = b'{', "malformed"
    else:
        raise ValueError("unrecognized admission response bytes")
    require(sha(wire) == result["bodySha256"] and result["jsonObject"] is isinstance(actual, dict)
            and result["matchesExpected"] is (category == "ok"), "ACK shape/digest diagnostics disagree")
    require(result["httpStatus"] == (503 if category == "non200" else 200), "wrong ACK HTTP status")
    return category


def trace(case, usage):
    name = case["case"]
    require(name in CASES and case["workOrderId"] == "work-" + name and case["nativeWaitCompleted"] is True and case["generation"] == 1, "incomplete physical case")
    root, child = case["rootSession"], case["exercisedSession"]
    require(isinstance(root, str) and root and isinstance(child, str) and child and (root != child) == (name == "subagent"), "wrong native ancestry")
    reserves, posts, settlements = {}, [], []
    pending, per_post, control = [], {}, []
    for step in case["events"]:
        action = step["action"]
        if action == "post":
            digest = step["digest"]
            require(TOKEN.fullmatch(digest) and type(step["wireBytes"]) is int and step["wireBytes"] > 0, "missing observed provider bytes")
            http = step["response"]
            expected_status = 429 if name == "retry" and not posts else 200
            require(http["httpStatus"] == expected_status, "wrong actual provider outcome")
            raw_usage = http["usage"]
            if expected_status == 200:
                require(raw_usage and [raw_usage["prompt_tokens"], raw_usage["completion_tokens"], raw_usage["total_tokens"]] ==
                        [*usage, sum(usage)], "external provider usage")
            else:
                require(raw_usage is None, "retry invented usage")
            if name != "ordinary":
                candidates = [aid for aid in pending if reserves[aid]["bodyDigest"] == digest]
                require(len(candidates) == 1, "physical send needs exactly one unmatched earlier accepted ACK")
                aid = candidates[0]
                pending.remove(aid)
                per_post[aid] = None if raw_usage is None else usage
            posts.append(digest)
            continue
        require(action in ("reserve", "settle"), "unknown wire event")
        req = step["request"]
        aid = req["attemptID"]
        require(isinstance(aid, str) and aid and isinstance(req["logicalID"], str) and req["logicalID"]
                and req["turnAttempt"] == "attempt-" + name and req["rootSession"] == root
                and TOKEN.fullmatch(req["bodyDigest"]) and loopback(req["endpoint"]), "unbound transport identity")
        require(isinstance(req["sessionID"],str) and req["sessionID"] in (root,child) and isinstance(req["model"],str) and req["model"] and isinstance(req["requestKind"],str) and req["requestKind"], "unattributed native session, model or request kind")
        require(all(type(req[k]) is int and req[k] > 0 for k in ("maxInputTokens", "maxOutputTokens", "maxWallMs")),
                "missing physical request ceilings")
        kind = response_kind(case, req, step["response"])
        control.append((action, kind))
        if action == "reserve":
            require(aid not in reserves, "reused physical attempt")
            reserves[aid] = req
            if kind == "ok":
                pending.append(aid)
        else:
            require(aid in per_post and per_post[aid] is not None, "settlement for unobserved or unpriced attempt")
            require({k:v for k,v in req.items() if k not in ("inputTokens","outputTokens")} == reserves[aid],
                    "settlement changed the admitted request")
            require([req["inputTokens"], req["outputTokens"]] == per_post[aid], "normalized usage belongs to a different POST")
            settlements.append(aid)
    require(posts == case["posts"] and list(reserves) == case["reserves"] and settlements == case["settlements"], "retained summary differs from chronology")
    expected_posts = CASES[name]
    require((len(posts) == expected_posts if expected_posts is not None else bool(posts)) and not pending, "wrong physical count or dangling approved admission")
    if name in ("ordinary", "tampered", "missing"):
        require(not control, "ordinary or invalid marker reached admission channel")
    elif name in ("denied", "non200", "malformed", "mismatch"):
        require(control == [("reserve", name)], "negative case lacks its specific failed ACK")
    elif name == "second-denied":
        require(control == [("reserve","ok"),("settle","ok"),("reserve","denied")], "second request did not stop at its own guard")
    elif name == "settle-failed":
        require(control == [("reserve","ok"),("settle","non200"),("settle","non200")]
                and len(set(settlements)) == 1, "settlement failure retried dispatch or another settlement")
    else:
        require(all(outcome == "ok" for _, outcome in control), "unexpected synthetic rejection")
        require(Counter(settlements) == Counter(a for a, value in per_post.items() if value),
                "missing successful settlement or usage assigned to a rejected provider response")
        if name == "retry":
            first, second = list(reserves.values())
            retry_scope = ("rootSession","sessionID","model","endpoint","requestKind","turnAttempt",
                           "maxInputTokens","maxOutputTokens","maxWallMs")
            require(posts[0] == posts[1] and all(first[k] == second[k] for k in retry_scope)
                    and per_post[first["attemptID"]] is None and settlements == [second["attemptID"]],
                    "429 retry changed wire bytes or native scope, or settled the failed first attempt")
        if name == "two-steps":
            require(len(set(posts)) == 2, "native tool-continuation bodies did not differ")
        if name == "subagent":
            require(any(reserves[aid]["sessionID"] == child for aid in settlements), "no independently observed child settlement")
    return {"case":name,"physicalPosts":len(posts),"reserves":len(reserves),"settlements":len(settlements)}


def change_retry(case, field, value):
    """Change only the repeated POST's identity, keeping its local echoes and summaries consistent."""
    changed = False
    ordinal = 0
    for event in case["events"]:
        if event["action"] == "reserve":
            ordinal += 1
        if ordinal != 2:
            continue
        if event["action"] == "post":
            if field == "bodyDigest":
                event["digest"] = value
            continue
        request = event["request"]
        changed |= request[field] != value
        request[field] = value
        ack = expected_ack(case, request)
        event["response"].update(ack=ack, bodySha256=sha(json.dumps(ack).encode()))
    require(changed, "inert altered retry")
    case["reserves"] = [e["request"]["attemptID"] for e in case["events"] if e["action"] == "reserve"]
    case["settlements"] = [e["request"]["attemptID"] for e in case["events"] if e["action"] == "settle"]
    case["posts"] = [e["digest"] for e in case["events"] if e["action"] == "post"]


def verify_transport(record, elf, generation, archive, fixture):
    require(record["format"] == "sobol.installed-native-physical.v1" and record["status"] == "PASS"
            and record["generationSha256"] == generation and record["runtimeTarSha256"] == archive
            and record["executableSha256"] == elf and "activeCase" not in record and "activeTranscript" not in record,
            "incomplete or different installed physical receiver")
    require(isinstance(record.get("fixtureSeed"), str) and re.fullmatch(r"[0-9a-f]{32}",record["fixtureSeed"]) and
            all(TOKEN.fullmatch(record[k]) for k in ("harnessSha256","fixtureSha256")), "unanchored receiver challenge or test bytes")
    cases = record["cases"]
    require(record["caseOrder"] == [c["case"] for c in cases], "wrong retained schedule")
    require(Counter(c["case"] for c in cases) == Counter(CASES.keys()), "incomplete or duplicate twelve-case campaign")
    usage = fixture["provider"]["defaultUsage"]
    return [trace(c, [usage["inputTokens"],usage["outputTokens"]]) for c in cases]


def verify_wallet(events, fixture, alias="inert", require_settled=True):
    price = fixture["pricing"]
    rates = price["ratesPerToken"][alias]
    caps = price["perAttemptReservation"]
    cap_input, cap_output = caps["maxInputTokens"], caps["maxOutputTokens"]
    default = fixture["provider"]["defaultUsage"]
    usage = [default["inputTokens"],default["outputTokens"]]
    def amount(i, o):
        return {"money":{"currency":price["currency"],"minorUnits":i*rates["inputMinorUnits"]+o*rates["outputMinorUnits"]},
                "tokens":i+o,"wallTimeMs":None}
    require(events and len({e["ordinal"] for e in events}) == len(events) and
            [e["ordinal"] for e in events] == sorted(e["ordinal"] for e in events), "reordered or missing native wire samples")
    rows = []
    for event in events:
        require(event["phase"] == "installed-wire-reservation" and TOKEN.fullmatch(event["bodySha256"])
                and len(event["committedReserves"]) == 1, "wire body lacked a uniquely observed pre-existing wallet liability")
        row = event["committedReserves"][0]
        registered = "t3." + sha(json.dumps(["opencode",row["model"]],separators=(",",":"),ensure_ascii=False).encode())
        require(row["body_digest"] == event["bodySha256"] and row["model_id"] == registered and (row["input_rate"],row["output_rate"]) == (rates["inputMinorUnits"],rates["outputMinorUnits"])
                and (row["max_input"],row["max_output"]) == (cap_input,cap_output) and row["settlement"] is None
                and json.loads(row["amount"]) == amount(cap_input,cap_output) and loopback(row["endpoint"]) and all(row[k] for k in
                ("attempt","logical_id","session_id","branch","generation","rev")), "wrong priced native reserve at first provider byte")
        if require_settled or event.get("outcome") == "settled":
            require(event["outcome"] == "settled" and event["settledUsage"] == usage and event["settledAmount"] == amount(*usage)
                    and event["settledRevision"] > row["rev"], "wrong individual native terminal charge")
        else:
            require(event["outcome"] == "reserved" and event["outstandingHold"] == amount(cap_input,cap_output),
                    "already-admitted unresolved request lost or invented money")
        rows.append(row)
    require(len({r["attempt"] for r in rows}) == len(rows), "wallet shared a physical attempt ID")
    return rows


def office_entries(record):
    if record["schema"] in ("sobol.h2.installed-probe.v1", "sobol.h2.installed-repair.v1"):
        return record["verified"]
    require(record["schema"] == "sobol.h2.receiver-counterexample.v1" and record["disposition"] == "hold",
            "unknown installed Office receiver")
    return record["completed"]


def verify_repair_wallet_source(record, generation, archive, definition):
    require(record["schema"] in ("sobol.h2.receiver-counterexample.v1", "sobol.h2.installed-repair.v1"),
            "expected the original installed repair receiver")
    rows = office_entries(record)
    def one(name):
        matches = [r for r in rows if r.get("phase") == name]
        require(len(matches) == 1, "missing or ambiguous Office receiver row: " + name)
        return matches[0]
    world = one("scenario-variant-world")
    require(world["schema"] == "sobol.h2.scenario-variant-world.v1" and world["variant"] == "office"
            and world["scenarioId"] == "E2E-01" and world["role"] == "standalone" and world["fixtureSha256"] == definition
            and world["generation"] == record["generation"] == generation
            and world["runtimeSha256"] == record["runtimeSha256"] == archive
            and TOKEN.fullmatch(world["bootSha256"]) and TOKEN.fullmatch(world["installationSha256"]),
            "repair wallet belongs to a different world, scenario or release")
    turn = one("installed-native-wallet-summary")
    producer = one("E2E-01.S11")
    settled = producer["settlement"]
    require(producer["physicalRequestSha256"] == turn["physicalRequestSha256"] and producer["orderId"] == turn["workOrderId"]
            and settled["settled"] == 1 and settled["run_status"] == settled["attempt_status"] == "completed"
            and all(settled[a] == turn[b] for a,b in (("attempt", "attemptId"), ("run", "runId"),
                ("native_session", "nativeSessionId"), ("provider_session", "providerSessionId"))),
            "repair wallet is not the observed first native turn")
    return {"variant": world["variant"], "installationSha256": world["installationSha256"], "phase": producer["phase"]}


def verify_office(record, generation, archive, fixture):
    require(record["generation"] == generation and record["runtimeSha256"] == archive, "different installed Office receiver")
    verified = office_entries(record)
    wire = [v for v in verified if v.get("phase") == "installed-wire-reservation"]
    # There can be other legitimately funded turns in the same Office dossier.
    # Use the actor-bound native summary to select only this turn’s wire bytes.
    scoped = [v for v in verified if v.get("phase") == "installed-native-wallet-summary"]
    require(len(scoped) == 1, "missing native actor, model and public wallet projection")
    turn = scoped[0]
    bodies = turn["physicalRequestSha256"]
    require(len(bodies) >= 2 and len(bodies) == len(set(bodies)), "managed scripted turn lacks distinct physical continuation bodies")
    events = [v for v in wire if v["bodySha256"] in bodies]
    require([v["bodySha256"] for v in events] == bodies, "wallets do not match actual native provider sends")
    rows = verify_wallet(events, fixture)
    model = rows[0]["model"]
    require(all(row["session_id"] == turn["nativeSessionId"] and row["model"] == model
                and row["work_order_id"] == turn["workOrderId"] and row["run_id"] == turn["runId"]
                and row["turn_attempt"] == turn["attemptId"] for row in rows)
            and all(turn[k] for k in ("runtimeId","runId","attemptId","providerSessionId","workOrderId")), "unbound managed runner")
    require([turn["inputTokens"],turn["outputTokens"]] == [sum(e["settledUsage"][i] for e in events) for i in range(2)]
            and turn["settledMoney"] == {"currency":fixture["pricing"]["currency"],
                                        "minorUnits":sum(e["settledAmount"]["money"]["minorUnits"] for e in events)}, "public wallet total differs from physical ledger")
    require(turn["reservedMoney"] == {"currency":fixture["pricing"]["currency"],"minorUnits":0}
            and turn["account"]["spent"] == turn["settledMoney"] and turn["account"]["reserved"] == turn["reservedMoney"]
            and turn["wireReservations"] == events, "public native summary differs from wallet or wire records")
    return {"attempts":len(rows),"physicalBodyDigests":bodies,"model":model,"amount":turn["settledMoney"]}


def verify_pause(record, generation, archive, elf, fixture):
    require(record["format"]=="sobol.model02.installed.pause.v1" and record["status"]=="observed"
            and record["generation"]==generation and record["archiveSha256"]==archive and record["stockElf"]==elf,
            "different or incomplete installed fence observation")
    cases = record["cases"]
    require([c["mode"] for c in cases]==["continue","pause"] and cases[0]["scope"]["branchId"]!=cases[1]["scope"]["branchId"],
            "need independent ordinary and fenced organizations")
    for c in cases:
        paused = c["mode"]=="pause"
        rows = verify_wallet(c["wire"],fixture,require_settled=not paused)
        ids = [r["attempt"] for r in rows]
        require(len(rows)==(1 if paused else 2) and [e["bodySha256"] for e in c["wire"]] == c["providerBodyDigests"] ==
                [x["body_digest"] for x in c["lastJournal"]["attempts"]], "wrong admitted or observed post-fence data")
        require([x["attempt"] for x in c["lastJournal"]["attempts"]]==ids and len(c["lastJournal"]["turns"])==1,
                "runtime history differs from provider rows")
        turn=c["lastJournal"]["turns"][0]
        require(all(turn[k] for k in ("thread","run","attempt","native_session")) and all(r["session_id"]==turn["native_session"] and r["run_id"]==turn["run"] and r["turn_attempt"]==turn["attempt"] and r["work_order_id"]==c["workOrder"] for r in rows),"missing native run identity")
        order=["submit","first-enter",*(["fence-committed"] if paused else []),"first-release",*([] if paused else ["next-enter"]),"terminal"]
        clock=c["boundaries"]
        require([x["phase"] for x in clock]==order and all(i["ns"]<j["ns"] for i,j in zip(clock,clock[1:])),"missing causal fence")
        require(turn["runStatus"] in ("completed","cancelled","interrupted","failed") and turn["attemptStatus"] in ("completed","cancelled","interrupted","failed"),"unbounded live attempt")
        if paused:
            require(c["fence"]["commit"]>c["bootstrapCommit"] and c["fence"]["expected"]["activationGeneration"]>0
                    and turn["activation"]=="cancelled" and [v["attempt"] for v in c["prePause"]["attempts"]]==ids==
                    [v["attempt"] for v in c["atFence"]["attempts"]],"late provider bytes or missing fence identity")
        else:
            require(turn["runStatus"]==turn["attemptStatus"]=="completed","positive tool continuation incomplete")
            expected={"currency":fixture["pricing"]["currency"],"minorUnits":sum(e["settledAmount"]["money"]["minorUnits"] for e in c["wire"])}
            require(c["resources"]["spent"]==expected and c["resources"]["reserved"]=={**expected,"minorUnits":0},
                    "independent public Office resources disagree with physical settlements")
    return {"nativeOrganizations":2,"physicalCalls":[len(c["wire"]) for c in cases]}
