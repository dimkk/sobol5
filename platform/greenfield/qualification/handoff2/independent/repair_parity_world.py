"""Verify authenticated publications and the terminal data of one receiving installation."""
import base64
from collections import Counter
from urllib.parse import urlsplit
from repair_seed import check_guard, managed_calls, mutation, temporary_authority
from repair_parity_bytes import GIT, HEX, canonical, grade, parse, png, require, sha

WORLD = "sobol.h2.scenario-variant-world.v1"
OP = "sobol.h2.scenario-variant-operation.v1"
COUNTS = {"branches", "grants", "commits", "nativeOrders", "activations", "charges", "modelAttempts", "providerRequests"}
SCENARIO = "E2E-01"


def single(rows, key, value):
    matches = [r for r in rows if r.get(key) == value]
    require(len(matches) == 1, "missing or duplicate " + str(value))
    return matches[0]


def identity(store, rows, runtime, generation, worker, fixture):
    world = single(rows, "schema", WORLD)
    lifecycle = single(rows, "phase", "E2E-01.S01")
    raw = store.read("public/clean-install.json")
    fresh = parse(raw)
    require(world["role"] == "standalone" and world["fixtureSha256"] == fixture and world["variant"] == store.variant
            and world["scenarioId"] == SCENARIO and world["generation"] == generation and world["runtimeSha256"] == runtime,
            "different scenario, runtime, generation or role")
    require(fresh["format"] == "sobol.h2.clean-install.v1" and fresh["databaseAbsentBeforeInstall"] is True
            and fresh["generationSha256"] == generation and fresh["runtimeSha256"] == runtime
            and fresh["initialCounts"].keys() == COUNTS and all(type(n) is int and n == 0 for n in fresh["initialCounts"].values())
            and lifecycle["originalReceiptSha256"] == sha(raw) and lifecycle["originalReceiptPath"] == "clean-install.json"
            and all(lifecycle[k] == v for k, v in fresh.items()), "fresh empty native installation differs from original")
    for field in ("bootSha256", "installationSha256"):
        require(HEX.fullmatch(world[field]) and fresh[field] == world[field], "installation or boot identity substituted")
    image = store.json("public/oci-image.json")
    actual = store.json("public/oci.json")
    pinned = store.json("public/installed-worker-store.json")
    require(pinned == {**actual, "runtimeSha256":runtime, "generation":generation}
            and image["archiveSha256"] == worker and actual["scope"] == "receiving-account-rootless-store"
            and all(actual[k] == v for k, v in image.items()) and actual["networkInterfaces"] == ["lo"]
            and actual["receiverUid"] > 0 and all(actual[k] is True for k in
                ("accountDefaultStoreVerified", "workerStarted", "workerRetired", "independentRootlessChromiumDom"))
            and store.read("public/browser.txt").decode().strip() == actual["workerNode"], "installed real worker differs from checked OCI")
    return world


def activation_publication(initial, phase):
    terminal, binding = phase["receipt"], phase["binding"]
    require(initial["status"] == "accepted" and initial["phase"] == "preparing"
            and terminal["status"] == "succeeded" and terminal["phase"] == "running" and terminal["error"] is None
            and all(initial[k] == terminal[k] for k in ("requestId","operationId","intentDigest","audit"))
            and terminal["commitSeq"] > initial["commitSeq"] and terminal["branchRevision"] >= initial["branchRevision"],
            "accepted resume and later native running publication disagree")
    first, last = initial["resultRef"], terminal["resultRef"]
    require(first["scope"]["rootId"] == first["id"] == binding["order_id"]
            and all(first[k] == last[k] for k in ("id","kind","scope","digest"))
            and last["commitSeq"] == terminal["commitSeq"] and last["branchRevision"] == terminal["branchRevision"]
            and binding["activation"] == initial["operationId"] and type(binding["generation"]) is int
            and binding["generation"] > 0 and all(binding[k] for k in
                ("thread","run","attempt","provider_session","native_session","provider_thread","instance","model"))
            and binding["runStatus"] not in ("failed","cancelled") and binding["attemptStatus"] not in ("failed","cancelled"),
            "resume lacks the issued native producer of the same scoped activation")
    return binding


def bound_before_resume(initial, terminal, binding, observations):
    expected = {"thread":binding["thread"], "run":binding["run"], "attempt":binding["attempt"],
                "nativeSession":binding["native_session"], "workOrder":binding["order_id"], "state":"running"}
    for row in observations:
        if not initial["commitSeq"] < row["seq"] < terminal["commitSeq"]:
            continue
        body = parse(row["body"])
        if (row["thread"] == binding["thread"] and row["branch"] == initial["resultRef"]["scope"]["branchId"]
                and all(body.get(field) == value for field, value in expected.items())
                and row["bodySha256"] == sha(row["body"].encode()) and row["digest"] == "sha256:" + sha(canonical(body))):
            return row["seq"]
    raise ValueError("no immutable matching native binding before the running receipt")


def owner_operations(rows, observation, world, steps):
    ops = [r for r in rows if r.get("schema") == OP]
    require(ops == observation["surfaceReceipts"] and ops, "snapshotted receipts differ from original operations")
    required = {(s["id"], s["operation"]) for s in steps if s["surface"] == "variant" and s["id"] != "S02"}
    seen, prior, requests = set(), 0, set()
    for op in ops:
        step, name, request, response = op["stepId"], op["operation"], op["request"], op["response"]
        require((step, name) in required or (step, name) in {("S06","dependency.change"), ("S02","capabilities.get")},
                "unexpected owner operation")
        seen.add((step, name))
        require(op["worldSha256"] == sha(canonical(world)) and op["surface"] == world["variant"] and
                op["scenarioId"] == SCENARIO and op["requestSha256"] == sha(canonical(request)) and
                op["responseSha256"] == sha(canonical(response)), "operation belongs to another world or bytes")
        if "requestId" not in response:
            require(name in ("organization.get", "capabilities.get") and response.get("data") is not None, "expected an actual read")
            continue
        intent = {"schemaVersion":response["schemaVersion"], "operation":name, **request}
        audit, ref = response["audit"], response["resultRef"]
        if step == "S10" and name == "scope.resume":
            resumed = single(rows, "phase", "E2E-01.S10")
            binding = activation_publication(response, resumed)
            terminal = single(rows, "phase", "E2E-01.S20")
            bound_before_resume(response, resumed["receipt"], binding, terminal["nativeOrderObservations"])
            first_plan = single(rows, "phase", "E2E-01.S11")
            require(first_plan["orderId"] == binding["order_id"] and all(
                    first_plan["settlement"][k] == binding[k] for k in ("thread","run","attempt","native_session")),
                    "the observed producer differs from the fresh admitted T3 binding")
        else:
            require(response["status"] == "succeeded", "owner operation did not reach success")
        require(response["error"] is None and op["durableReceipt"] == response
                and response["requestId"] == request["requestId"] == audit["causationRequestId"] == op["requestId"]
                and request["requestId"] not in requests and response["intentDigest"] == "sha256:" + sha(canonical(intent))
                and audit["operation"] == name and audit["expected"] == request["expected"]
                and audit["channel"] == op["auditChannel"] and audit["actorRef"] == op["actorRef"]
                and response["commitSeq"] == op["commitSeq"] > prior and ref["commitSeq"] == response["commitSeq"]
                and ref["branchRevision"] == response["branchRevision"], "typed intent, audit, result or durable commit differs")
        if "scope" in request:
            require(ref["scope"] == request["scope"], "published result escaped requested scope")
        if world["variant"] == "office":
            ui = op["physical"]
            text = ui["renderedReceipt"]
            required_values = [response["requestId"], response["operationId"], response["intentDigest"], str(response["commitSeq"])]
            require(ui["visibleReceipt"] is True and ui["uiRequestId"] == request["requestId"]
                    and sha(text.encode()) == ui["renderedSha256"] and all(v in text.splitlines() for v in required_values),
                    "physical Office did not present the committed command")
        prior = response["commitSeq"]
        requests.add(response["requestId"])
    require(required <= seen, "missing owner scenario steps")
    return ops


def terminal_view(point, selected, accepted):
    cut = point["readPoint"]
    require(point["archiveDecisionRef"] == accepted["evidence"] and cut["commitSeq"] == accepted["commit"]
            and selected["request"]["readPoint"] == {"mode":"at", "branchId":cut["branchId"], "commitSeq":cut["commitSeq"]}
            and selected["response"]["readPoint"] == cut, "terminal cut differs from actual acceptance")
    organization = point["organization"]
    for channel, pages in (("api",point["apiPages"]), ("mcp",point["mcpPages"]), ("office",point["office"]["pages"])):
        require(pages and pages[0]["request"].get("page", {}).get("cursor") is None, "invalid first " + channel + " cursor")
        entities, cursor, visited = [], None, set()
        for i, row in enumerate(pages):
            request, result = row["request"], row["response"]
            page = result["page"]
            require(request["scope"] == selected["request"]["scope"] and request["readPoint"] == selected["request"]["readPoint"]
                    and request["args"].get("includeInactive") is True and request["page"].get("cursor") == cursor and cursor not in visited
                    and result["readPoint"] == cut and page["hasMore"] == (i+1 < len(pages)) and
                    result["coverage"] == organization["coverage"] and
                    all(organization[k] == v for k, v in result["data"].items() if k != "entities"),
                    "one original channel page escaped the fixed cut or changed contents")
            visited.add(cursor)
            cursor = page.get("nextCursor")
            entities.extend(result["data"]["entities"])
        require(entities == organization["entities"] and len({e["id"] for e in entities}) == len(entities),
                "terminal organization differs from " + channel)
    entities = organization["entities"]
    require(point["office"]["visibleRows"] > 1 and point["nativeEntities"] ==
            {v["id"]:[v["originId"], v["kind"], v["parentId"]] for v in entities},
            "physical Office or native SQLite projection differs from terminal entity set")
    return entities


def fixture_rate(profile, fixture):
    # S03 names the installed OpenCode model. S07 funds each isolated
    # instance under a separate nominal tariff, independent of model names.
    tariffs = {"opencode": "inert", "opencode_alt": "inert-alt"}
    require(profile["instanceId"] in tariffs and
            profile["selection"] == profile["providerId"] + "/" + profile["model"],
            "unknown fixture instance or inconsistent provider selection")
    return fixture["pricing"]["ratesPerToken"][tariffs[profile["instanceId"]]]


def routes(o, profiles, fixture):
    allowed = {}
    for p in profiles:
        url = urlsplit(p["baseUrl"])
        require(url.scheme == "http" and url.hostname == "127.0.0.1" and url.port == p["port"]
                and not (url.username or url.password or url.query or url.fragment), "non-fixture provider path")
        key = (p["selection"], url.port)
        require(key not in allowed, "duplicate provider route")
        allowed[key] = (p, fixture_rate(p, fixture))
    require(len({p["instanceId"] for p in profiles}) == len({p["port"] for p in profiles}) == len(profiles) == 2,
            "expected two isolated provider instances")
    rows = o["physicalRoutes"]
    external = o["providerReceived"]
    require([e["ordinal"] for e in external] == list(range(1,len(external)+1)) and
            sorted(e["acceptedOrdinal"] for e in external) == list(range(1,len(external)+1)),
            "independent network receiver lost a physical POST")
    seen = Counter((e["providerId"],e["port"],e["sha256"]) for e in external)
    recorded = Counter()
    attempts = set()
    modeled = []
    for r in rows:
        url = urlsplit(r["endpoint"])
        key = (r["model"], url.port)
        require(key in allowed and url.scheme == "http" and url.hostname == "127.0.0.1" and not (url.username or url.password)
                and r["attempt"] not in attempts and r["turn_attempt"] and r["work_order_id"] and r["session_id"]
                and type(r["generation"]) is int and r["generation"] > 0 and HEX.fullmatch(r["body_digest"]),
                "physical native attempt lacks a unique fixture destination and identity")
        profile, rate = allowed[key]
        recorded[profile["providerId"],url.port,r["body_digest"]] += 1
        usage, hold, settled = r["settlement"], r["hold"], r["settledAmount"]
        expected = fixture["provider"]["defaultUsage"]
        require(usage == [expected["inputTokens"], expected["outputTokens"]] and r["reservedRev"] < r["settledRev"]
                and r["reservedAmount"] == hold and (r["input_rate"],r["output_rate"]) ==
                (rate["inputMinorUnits"],rate["outputMinorUnits"]) and r["model_id"] ==
                "t3." + sha(canonical([profile["instanceId"],profile["selection"]]))
                and settled["money"]["minorUnits"] == usage[0]*r["input_rate"] + usage[1]*r["output_rate"]
                and settled["tokens"] == sum(usage), "frozen rate, model, token receipt or settle ordering differs")
        require(hold["money"]["currency"] == settled["money"]["currency"] == "XTS"
                and 0 <= settled["money"]["minorUnits"] <= hold["money"]["minorUnits"]
                and 0 <= settled["tokens"] <= hold["tokens"], "unfunded or overdrawn physical attempt")
        attempts.add(r["attempt"])
        modeled.append({"workOrder":r["work_order_id"], "instance":profile["instanceId"], "model":r["model"],
                        "generation":r["generation"], "kind":r["kind"], "hold":hold, "settlement":settled})
    require(seen == recorded, "actual network POST multiset differs from the writer")
    wallet = single(o["physical"], "phase", "installed-native-wallet-summary")
    wire = wallet["wireReservations"]
    require(rows and wallet["physicalRequestSha256"] == [w["bodySha256"] for w in wire]
            and len(set(wallet["physicalRequestSha256"])) == len(wire) and len(wire) >= 2,
            "physically received model calls differ from child wallet")
    amounts = []
    for w in wire:
        [live] = w["committedReserves"]
        matches = [r for r in rows if r["attempt"] == live["attempt"]]
        require(len(matches) == 1, "live provider did not see a durable attempt")
        r = matches[0]
        require(live["settlement"] is None and r["session_id"] == wallet["nativeSessionId"] and
                r["work_order_id"] == wallet["workOrderId"] and r["turn_attempt"] == wallet["attemptId"] and
                live["run_id"] == wallet["runId"] and live["body_digest"] == w["bodySha256"] == r["body_digest"] and
                r["hold"] == parse(live["amount"]) and r["settledAmount"] == w["settledAmount"],
                "actual wire charge is not the same earlier hold and terminal spend")
        amounts.append(w["settledAmount"])
    require(wallet["settledMoney"] == {"currency":"XTS","minorUnits":sum(v["money"]["minorUnits"] for v in amounts)}
            and wallet["reservedMoney"] == {"currency":"XTS","minorUnits":0}
            and wallet["inputTokens"] + wallet["outputTokens"] == sum(v["tokens"] for v in amounts)
            and o["paidProviderCharge"]["currency"] == "XTS" and o["paidProviderCharge"]["minorUnits"] == 0,
            "ledger differs from physical settlement or paid requests were reported")
    return modeled


def committed_plan_ack(observation, series, at, digests, who, plan):
    current, before = series[at], series[at-1]
    ack = current["planAck"]
    native = ack["native"]
    revision, digest = plan["revision"], plan["planRef"]
    require(parse(ack["raw"]) == {"planRevision":revision, "planRef":digest}
            and sha(ack["raw"].encode()) == ack["sha256"] and ack["callId"] == native["call_id"]
            and ack["callId"] and native["revision"] == revision and digest == "sha256:" + native["digest"]
            and "sha256:" + sha(canonical({"steps":plan["steps"]})) == digest
            and (native["thread"], native["turn_attempt"],native["run_id"],native["order_id"]) ==
                (who["threadId"],who["attemptId"],who["runId"],who["workOrderId"])
            and native["context"] and native["following_context"] and native["context"] != native["following_context"],
            "physical tool acknowledgement differs from the original recorded native plan or issuer")
    for p, wire, attempt in ((before,ack["precedingBodySha256"],native["preceding_attempt"]),
                             (current,ack["followingBodySha256"],native["following_attempt"])):
        index = at-1 if p is before else at
        receipt = single(observation["providerReceived"], "acceptedOrdinal", p["ordinal"])
        hold = single(observation["physicalRoutes"], "attempt", attempt)
        require(wire == digests[index] == receipt["sha256"] == hold["body_digest"]
                and hold["kind"] == "primary" and hold["turn_attempt"] == who["attemptId"],
                "native plan acknowledgement was moved to another physical request")
    native_routes = [r for r in observation["physicalRoutes"] if r["turn_attempt"] == who["attemptId"]
                     and r["session_id"] == who["nativeSessionId"]]
    positions = {r["attempt"]:index for index,r in enumerate(native_routes)}
    require(positions[native["preceding_attempt"]]+1 == positions[native["following_attempt"]]
            and 0 < native["preceding_position"] < native["following_position"],
            "a physical model call intervened between plan submission and native acknowledgement")
    birth = single(observation["organization"]["nativeBirths"], "key", native["graph_key"])
    payload = parse(birth["body"])
    graph_plan = parse(payload["text"])
    require(birth["kind"] == payload["kind"] == "plan" and payload["state"] == "committed"
            and birth["body"] == native["graph_body"] and payload["parent"] == native["order_key"]
            and native["native_session"] == who["nativeSessionId"]
            and birth["parentId"] == graph_plan["orderOrigin"] == who["workOrderId"] and
            birth["revision"] == native["graph_revision"] and birth["bodySha256"] == native["graph_value"] == sha(birth["body"].encode())
            and graph_plan["revision"] == revision and graph_plan["generation"] == who["generation"]
            and graph_plan["sha256"] == native["digest"] and graph_plan["plan"] == {"steps":plan["steps"]},
            "native plan graph birth differs from the physical acknowledgement")


def first_plan(observation, phase, producer):
    plan, public = phase["actualPhysicalRequests"], phase["plan"]
    series, wire = plan["requests"], phase["physicalRequestSha256"]
    wallet = single(observation["physical"], "phase", "installed-native-wallet-summary")
    require(plan["workOrderId"] == public["workOrderId"] == wallet["workOrderId"] == producer["workOrderId"]
            and phase["orderId"] == producer["workOrderId"] and wallet["attemptId"] == producer["attemptId"]
            and plan["revision"] == public["planVersion"] == 1 and len(series) == len(wire) >= 2
            and wallet["physicalRequestSha256"] == wire and plan["planRef"] == public["planRef"]["digest"]
            and plan["steps"] == [{"text":v["text"],"verify":v["verify"]} for v in public["steps"]],
            "first producer's physical plan differs from its public work order")
    require(series[0]["capture"]["requiresPlan"] is True and series[0]["capture"]["planRevision"] == 0
            and series[0]["tools"] == ["recordPlan"] and
            all(row["capture"]["planRevision"] == 1 and row["capture"]["requiresPlan"] is False
                and row["capture"]["planRef"] == plan["planRef"] and row["capture"]["steps"] == plan["steps"]
                for row in series[1:]), "first native model did not record and consume its plan")
    for row, digest, reserved in zip(series, wire, wallet["wireReservations"], strict=True):
        require(row["ordinal"] == reserved["ordinal"] and digest == reserved["bodySha256"],
                "first producer's physical plan is attached to another POST")
    committed_plan_ack(observation, series, 1, wire, producer, plan)


def sealed_review(event):
    command, result, binding = event["command"], event["receipt"], event["binding"]
    actor = "native:" + binding["threadId"]
    mutation("acceptance.record", command, result, actor, "mcp")
    [first, replay] = event["calls"]
    raw = first["sealedWire"]
    require(isinstance(raw, str) and sha(raw.encode()) == first["sealedWireSha256"] and
            "sealedWire" not in replay and "sealedWireSha256" not in replay and
            all(c["inputSha256"] == sha(canonical(command)) and c["resultSha256"] == sha(canonical(result))
                for c in (first, replay)), "signed review reply is absent or differs from the native replay")
    wire = parse(raw)
    require(set(wire) == {"schema","initial","retry"} and wire["schema"] == "sobol.h2.sealed-review-call.v1"
            and result["schemaVersion"] == "sobol.office-mcp.v1" and result["operationId"],
            "malformed sealed review result")
    rejected = event["rejectedCommands"]
    if wire["retry"] is None:
        require(rejected == [] and wire["initial"] == result, "sealed single-call result differs from the signed publication")
        return
    require(isinstance(rejected, list) and len(rejected) == 1 and set(rejected[0]) == {"command","receipt"}
            and wire["retry"] == result and wire["initial"] == rejected[0]["receipt"], "missing original rejected review command")
    initial, original = wire["initial"], rejected[0]["command"]
    actual, expected = initial["audit"]["actual"], original["expected"]
    keys = {"branchRevision","policyRevision","activationGeneration"}
    require(set(actual) == set(expected) == keys and all(type(x[k]) is int for k in keys for x in (expected, actual))
            and actual == {**expected,"branchRevision":actual["branchRevision"]} and expected["branchRevision"] < actual["branchRevision"]
            and command == {**original,"requestId":command["requestId"],"expected":actual} and command["requestId"] != original["requestId"]
            and initial["schemaVersion"] == result["schemaVersion"] and initial["operationId"] and initial["operationId"] != result["operationId"]
            and initial["requestId"] == original["requestId"] == initial["audit"]["causationRequestId"]
            and initial["intentDigest"] == "sha256:"+sha(canonical({"schemaVersion":initial["schemaVersion"],
                                                                    "operation":"acceptance.record",**original}))
            and initial["status"] == "rejected" and initial["resultRef"] is None and initial["phase"] is None
            and initial["nextAction"] is None and initial["error"]["code"] == "STALE_REVISION" and initial["error"]["current"] == actual
            and initial["audit"]["operation"] == "acceptance.record" and initial["audit"]["channel"] == "mcp"
            and initial["audit"]["actorRef"] == actor and initial["audit"]["expected"] == expected
            and initial["branchRevision"] == actual["branchRevision"] == result["audit"]["actual"]["branchRevision"]
            and result["audit"]["actual"] == actual and result["commitSeq"] > initial["commitSeq"]
            and result["branchRevision"] > initial["branchRevision"],
            "sealed retry changed the signed review, authority, original refusal, or publication order")


def review_commands(o, phases, requires_sealed):
    aliases, routes = o["aliases"], o["physicalRoutes"]
    base = {"branchId":aliases["branch"], "organizationId":aliases["organization"], "extent":"subtree"}
    for step, end, slot, role, verdict in (("S12","S14","rejection","reviewer_a","rejected"),
                                            ("S17","S19","acceptance","reviewer_b","accepted")):
        start, award = phases[step], o["awards"][slot]
        common = {"producerWorkOrderId":aliases["producerOrder"], "artifactRef":award["artifactRef"], "criteriaRef":award["criteriaRef"]}
        reviewer = award["reviewer"]["workOrderId"]
        end_event, final = phases[end], award["nativeFinalization"]
        require(all(final[k] == end_event[k] for k in ("command","receipt","binding","calls","signedEvidenceRef","reviewerId","tupleDigest"))
                and start["keeperId"] == aliases["keeper_product"] and start["issuerWorkOrderId"] == aliases["keeperOrder"]
                and start["producerWorkOrderId"] == aliases["producerOrder"] and start["request"] == common
                and final["reviewerId"] == aliases[role] and final["reviewerWorkOrderId"] == reviewer
                and final["signedEvidenceRef"] == award["evidenceRef"] and final["decision"] == verdict,
                "review ticket or signed publication belongs to another keeper, reviewer or artifacts")
        if requires_sealed:
            require(final["rejectedCommands"] == end_event["rejectedCommands"], "detached sealed review omitted a rejected command")
            sealed_review(final)
        final_args = {**common, "reviewWorkOrderId":reviewer, "signedEvidenceRef":award["evidenceRef"], "verdict":verdict}
        require(final["tupleDigest"] == "sha256:"+sha(canonical({"format":"sobol.review-finalization.v1","args":final_args})),
                "finalizer did not pin this exact signed input tuple")
        entries = ((start, "acceptance.request", start["keeperWorkOrderId"], "workOrder", reviewer, common),
                   (final, "acceptance.record", final["workOrderId"], "acceptance", award["reviewed"]["id"], final_args))
        for event, name, order, kind, target, args in entries:
            command, result, binding = event["command"], event["receipt"], event["binding"]
            scope = {**base, "rootId":order}
            require(command["args"] == args and command["scope"] == scope, "managed review command changed scope or arguments")
            ref = mutation(name, command, result, "native:"+binding["threadId"], "mcp")
            require(ref["kind"] == kind and ref["id"] == target and ref["scope"] == scope, "managed review committed another marker")
            managed_calls(name, command, result, binding, event["settlement"], event["calls"], routes, order, 2)
            temporary_authority(command, result, event["calls"], event["grants"], "sobol:"+name.replace(".",":"))


def check_resume_grant(routes, phase, command, issue):
    # The read belongs to the keeper's limited task. Only the producer is resumed.
    scope = dict(command["scope"], rootId=phase["keeperWorkOrderId"], extent="subtree")
    require(scope["rootId"] != phase["producerWorkOrderId"] and len(phase["grants"]) == 1,
            "unexpected keeper authority for repair")
    [grant] = phase["grants"]
    selections = {(row["model"], row["model_id"]) for row in routes
                  if row["work_order_id"] == phase["producerWorkOrderId"]}
    require(len(selections) == 1, "repair changed the original producer model")
    model, model_id = selections.pop()
    require(model_id == "t3."+sha(canonical(["opencode", model])), "different original model identity")
    rights = ["sobol:control", "sobol:model:select:"+model_id, "sobol:read"]
    require(grant["operation"] == "control.grant" and grant["scope"] == scope and grant["permissions"] == rights
            and type(grant["commitSeq"]) is int and 0 < grant["commitSeq"] < issue["commitSeq"],
            "keeper did not receive the exact scoped control and original model authority")
    [call] = phase["calls"]
    check_guard(call, scope, command, issue)
    delivery = call["scopeResumeDelivery"]
    issuer, result = delivery["issuer"], delivery["result"]
    require(issuer["role"] == "assistant" and issuer["toolName"] == "execute"
            and HEX.fullmatch(issuer["argumentsSha256"]) and result["role"] == "tool"
            and issuer["toolCallId"] == call["toolCallId"] == result["toolCallId"]
            and sha(result["content"].encode()) == result["contentSha256"] and parse(result["content"]) == issue,
            "the paid keeper follow-up did not receive this exact resume receipt")


def live_repair_admission(progress, phase, issue, binding, job, continuation):
    live = progress["whileKeeperLive"]
    activation = live["activation"]
    [live_job] = live["jobs"]
    [pending] = live["keeperContinuation"]
    require(progress["acceptedOperationId"] == issue["operationId"] and progress["keeperBinding"] == binding
            and progress["keeperWorkOrderId"] == phase["keeperWorkOrderId"] and progress["producerWorkOrderId"] == phase["producerWorkOrderId"]
            and progress["priorProducer"] == phase["priorProducer"] and progress["signedReturnId"] == phase["signedReturnId"]
            and progress["keeperSettlement"] == phase["settlement"], "admission observation belongs to another repair")
    require(activation["branch"] == issue["resultRef"]["scope"]["branchId"]
            and activation["org"] == issue["resultRef"]["scope"]["organizationId"]
            and activation["principal"] == "native:"+binding["threadId"] and activation["extent"] == "self"
            and activation["root"] == live_job["order_key"] == phase["before"]["order"]
            and activation["status"] in ("preparing","ready","running")
            and live_job["run_status"] in ("running","completed") and live_job["attempt_status"] in ("running","completed")
            and live_job["order_id"] == phase["producerWorkOrderId"] and all(live_job[k] == job[k] for k in
                ("thread","previous_thread","run","attempt","native_session","tree_oid","repair_marker"))
            and live_job["prior_tree"] == job["original_tree"], "live keeper did not admit its exact signed child")
    require(pending["settlement"] is None and continuation["settlement"] is not None
            and all(pending[k] == continuation[k] for k in ("attempt","turn_attempt","work_order_id","session_id",
                                                           "thread","run","kind","body_digest")),
            "keeper settlement does not follow admission on the same live continuation")


def repair_allowance(o, phase, repair, prior, continued, progress):
    aliases = o["aliases"]
    child, parent = aliases["producerOrder"], aliases["keeperOrder"]
    issue, binding = phase["receipt"], phase["keeperBinding"]
    issued_scope = issue["resultRef"]["scope"]
    require(phase["keeperId"] == aliases["keeper_product"] and phase["producerWorkOrderId"] == child
            and phase["keeperWorkOrderId"] == binding["originId"] and binding["originId"] != parent
            and issue["audit"]["channel"] == "mcp" and issue["audit"]["actorRef"] == "native:"+binding["threadId"]
            and issue["audit"]["operation"] == "scope.resume" and issue["error"] is None
            and issue["status"] in ("accepted","running","succeeded") and issued_scope == {
                "branchId":aliases["branch"], "organizationId":aliases["organization"], "rootId":child, "extent":"self"}
            and phase["signedEvidenceRef"] == prior["evidence"] == repair["signedRejection"]
            and phase["signedReturnId"] == o["awards"]["rejection"]["receipt"]["resultRef"]["id"]
            and prior["commit"] < issue["commitSeq"] < continued["commit"], "keeper resumed a different signed return, scope or work")
    first, fresh = phase["priorProducer"], phase["continuedProducer"]
    require(first == prior["producer"] and fresh == continued["producer"] == repair["repairAttempt"]
            and first["workOrderId"] == fresh["workOrderId"] == child and first["attemptId"] != fresh["attemptId"],
            "signed work was replaced or resumed under the same attempt")
    original, resumed = [], []
    for row in o["physicalRoutes"]:
        if row["work_order_id"] == child:
            require(row["turn_attempt"] in (first["attemptId"], fresh["attemptId"]), "unaccounted child model turn")
            who, observed = (first, original) if row["turn_attempt"] == first["attemptId"] else (fresh, resumed)
            require(row["session_id"] == who["nativeSessionId"] and row["generation"] == who["generation"],
                    "native allowance debited a different generation or session")
            observed.append(row["body_digest"])
    ledger = phase["nativeLedger"]
    job = ledger["issuedNativeJob"]
    require(job["thread"] == fresh["threadId"] and job["previous_thread"] == first["threadId"]
            and job["native_session"] == fresh["nativeSessionId"] and job["attempt"] == fresh["attemptId"]
            and job["run"] == fresh["runId"] and job["activation"] == issue["operationId"] and job["order_id"] == child
            and job["repair_marker"] == phase["signedReturnId"] and job["signedReportDigest"] == prior["evidence"]["digest"]
            and job["original_tree"] == job["tree_oid"] == repair["worker"]["capture"]["source_tree"]
            and GIT.fullmatch(job["original_tree"]),
            "issued repair job is not the successor of the signed original sealed producer tree")
    for key, person, expected_digests in (("priorPhysicalAttempts",first,original),("resumedPhysicalAttempts",fresh,resumed)):
        subset = ledger[key]
        require([r["body_digest"] for r in subset] == expected_digests, "retained ordered physical attempt history differs")
        for recorded in subset:
            row = single(o["physicalRoutes"], "attempt", recorded["attempt"])
            require(all(row[k] == recorded[k] for k in ("turn_attempt","work_order_id","generation","session_id","body_digest","kind"))
                    and parse(recorded["settlement"]) == row["settlement"] and recorded["thread"] == person["threadId"]
                    and recorded["run"] == person["runId"], "SQL placement of producer debit differs from the exact native route")
    command, continuation = phase["command"], ledger["guardianContinuation"]
    require(command["scope"] == issued_scope and command["args"]["reason"], "different signed resume intent")
    mutation("scope.resume", command, issue, "native:"+binding["threadId"], "mcp", ("accepted","running","succeeded"))
    managed_calls("scope.resume", command, issue, binding, phase["settlement"], phase["calls"], o["physicalRoutes"], phase["keeperWorkOrderId"], 1)
    check_resume_grant(o["physicalRoutes"], phase, command, issue)
    canonical_route = single(o["physicalRoutes"], "attempt", continuation["attempt"])
    require(continuation["operation"] == issue["operationId"] and continuation["work_order_id"] == phase["keeperWorkOrderId"]
            and continuation["thread"] == binding["threadId"] and continuation["run"] == binding["runId"]
            and continuation["turn_attempt"] == binding["attemptId"] and continuation["session_id"] == binding["nativeSessionId"]
            and continuation["kind"] == "primary" and continuation["body_digest"] == phase["calls"][0]["physicalRequestSha256"]
            and all(canonical_route[k] == continuation[k] for k in ("turn_attempt","work_order_id","session_id","kind","body_digest"))
            and parse(continuation["settlement"]) == canonical_route["settlement"], "different guardian paid for the scoped resume")
    live_repair_admission(progress, phase, issue, binding, job, continuation)
    before, after = phase["before"], phase["after"]
    require(len(original) > 0 and len(resumed) > 0 and len(set(original + resumed)) == len(original) + len(resumed)
            and set(resumed) == set(repair["physicalRequestSha256"]) and before["spent"] == len(original)
            and after["spent"] == len(original) + len(resumed) and before["available"] - after["available"] == len(resumed),
            "remaining allowance did not pay for exactly the observed physical producer attempts")
    for envelope in (before, after):
        require(envelope["parentOrderId"] == parent and envelope["branch"] == issued_scope["branchId"]
                and envelope["state"] == "active" and envelope["units"] == 12
                and envelope["descendantSpent"] == envelope["activeEscrow"] == envelope["returned"] == 0
                and envelope["spent"] + envelope["available"] == envelope["units"] and envelope["available"] >= 0,
                "the continuation minted a new allowance or moved it to another parent")
    leaf_key = base64.urlsafe_b64encode(before["order"].encode()).decode().rstrip("=")
    require(before["order"] == after["order"] and child.rsplit(".",1)[-1] == leaf_key
            and before["expiresAt"] == after["expiresAt"],
            "continuation replaced or extended its native grant")


def repair_order(rows, observation, phase, screenshot, denial, signed_digest):
    """Match the order of native calls, exact image, signed return and fixed edit on the actual request stream."""
    plan = phase["physicalPlan"]
    series = plan["requests"]
    trace = phase["requests"]
    who = phase["repairAttempt"]
    stamps = [r["ordinal"] for r in series]
    digests = phase["physicalRequestSha256"]
    require(plan["workOrderId"] == who["workOrderId"] and len(series) == len(digests) == 7
            and stamps == sorted(set(stamps)) and len(trace) == 6, "missing or reordered repair requests")
    for ordinal, digest in zip(stamps, digests, strict=True):
        remote = single(observation["providerReceived"], "acceptedOrdinal", ordinal)
        hold = single([r for r in rows if r.get("phase") == "installed-wire-reservation"], "ordinal", ordinal)
        route = single(observation["physicalRoutes"], "body_digest", digest)
        [charge] = hold["committedReserves"]
        require(remote["sha256"] == hold["bodySha256"] == charge["body_digest"] == digest
                and route["attempt"] == charge["attempt"] and route["turn_attempt"] == who["attemptId"]
                and route["work_order_id"] == who["workOrderId"] and route["session_id"] == who["nativeSessionId"]
                and route["generation"] == who["generation"] and charge["run_id"] == who["runId"]
                and charge["settlement"] is None, "repair request belongs to another dispatch, hold or actor")
    before, after = series[:2]
    screen = single(trace, "tool", "browser_screenshot")
    last_ordinal = stamps[1]
    report_plan = "sha256:" + observation["awards"]["rejection"]["binding"]["plan"]
    new_plan = "sha256:" + observation["awards"]["acceptance"]["binding"]["plan"]
    for row in (before, after):
        require(row["signedRepair"]["signedReportDigest"] == signed_digest
                and row["capture"]["planRevision"] == 1 and row["capture"]["planRef"] == report_plan
                and row["capture"]["requiresPlan"] is True and sorted(row["tools"]) == ["browser_screenshot","recordPlan"],
                "repair saw an unsigned return, different inherited plan or premature editing tool")
    require(trace[0] == screen and screen["ordinal"] == stamps[0] and screen["followingRequestOrdinal"] == last_ordinal
            and screen["nativeCallId"] == screenshot["invocation"] == after["signedRepair"]["screenshotCallId"]
            and screen["followingRequestPngSha256"] == after["signedRepair"]["workerPngSha256"] == [screenshot["png_sha256"]]
            and screen["argumentsSha256"] == sha(canonical({"url":screenshot["preview_url"]})),
            "the next physical request did not receive this worker invocation's PNG")
    public = phase["repairedPlan"]
    require(plan["revision"] == public["planVersion"] == 2 and plan["planRef"] == public["planRef"]["digest"] == new_plan
            and public["workOrderId"] == who["workOrderId"]
            and plan["steps"] == [{"text":v["text"],"verify":v["verify"]} for v in public["steps"]],
            "recorded second plan differs from the signed final plan")
    committed_plan_ack(observation, series, 2, digests, who, plan)
    for row in series[2:]:
        require(row["capture"]["planRevision"] == 2 and row["capture"]["planRef"] == new_plan
                and row["capture"]["steps"] == plan["steps"] and row["capture"]["requiresPlan"] is False,
                "editable continuation did not retain the committed second plan")
    require([r["ordinal"] for r in trace] == [stamps[0], *stamps[2:]]
            and [r.get("tool") for r in trace] == ["browser_screenshot", "shell", "shell", "shell", "shell", None]
            and trace[1]["argumentsSha256"] == sha(canonical({"command":"cat /state/sobol-feedback.json"}))
            and trace[2]["argumentsSha256"] == sha(canonical({"command":"cat app.mjs"}))
            and trace[4]["argumentsSha256"] == sha(canonical({"command":"sed -i 's/) + 2;/) + 1;/' app.mjs && cp app.mjs results/app.mjs"}))
            and HEX.fullmatch(trace[5]["outcomeSha256"]) and denial["allowed"] is False,
            "scoped edit or denial occurred outside the native second-plan execution")


def worker_capture(store, rows, o, rejection, acceptance):
    phase = single(rows, "phase", "E2E-01.S16")
    work = phase["worker"]
    require(o["worker"] == work and phase["repairAttempt"] == acceptance["producer"] and
            phase["signedRejection"] == rejection["evidence"] and phase["accepted"] is False
            and phase["artifact"]["digest"] == "sha256:" + acceptance["artifact"]
            and phase["producerWorkOrderId"] == acceptance["producer"]["workOrderId"], "wrong native repair continuation")
    c, r = work["capture"], work["report"]
    screenshot = store.retained(c["retainedPng"])
    png(screenshot)
    report = store.retained(r["retainedReport"])
    image = store.json("public/oci-image.json")["imageId"]
    require(report == store.read("public/grading-a/verdict.json") and c["image_id"] == r["image_id"] == image,
            "worker received another signed report or OCI image")
    require(c["kind"] == "screenshot" and r["kind"] == "report" and c["status"] == r["status"] == "complete"
            and c["source_tree"] == r["source_tree"] and c["report_oid"] == r["report_oid"] and r["report_sha256"] == sha(report)
            and c["png_sha256"] == sha(screenshot) and c["png_oid"] == c["retainedPng"]["gitOid"]
            and c["report_oid"] == r["retainedReport"]["gitOid"] and c["size_bytes"] == len(screenshot)
            and work["physicalPngSha256"] == [sha(screenshot)],
            "worker screenshot, signed report or subsequent model image differs")
    for item in (c, r):
        require(item["work_order"] == acceptance["producer"]["workOrderId"] and item["run"] == acceptance["producer"]["runId"]
                and item["attempt"] == acceptance["producer"]["attemptId"] and item["thread"] == acceptance["producer"]["threadId"]
                and item["native_session"] == acceptance["producer"]["nativeSessionId"] and item["worker_id"]
                and item["generation"] == acceptance["producer"]["generation"], "foreign worker identity")
    event = work["denialEvent"]
    payload = event["payload"]
    armed = single(rows, "phase", "E2E-01.S09")
    require(armed["workOrderId"] == phase["producerWorkOrderId"] and armed["forbiddenActionSha256"] == work["deniedActionDigest"]
            and armed["emptyExternalWitnessSha256"] == sha(b""), "native refusal differs from the armed marker")
    require(event["id"] == work["denialEventId"] and event["streamId"] == payload["thread"] == c["thread"]
            and payload["workOrderId"] == c["work_order"] and payload["allowed"] is False
            and payload["generation"] == c["generation"] and payload["sessionID"] == c["native_session"]
            and payload["turnAttempt"] == c["attempt"] and payload["actionDigest"] == work["deniedActionDigest"]
            and payload["invocation"], "original rejection belongs to another worker, action or turn")
    repair_order(rows, o, phase, c, payload, rejection["evidence"]["digest"])
    require(work["denialEventId"] and HEX.fullmatch(work["deniedActionDigest"]) and work["markerPresent"] is False
            and work["externalDeliveries"] == 0 and work["ledgerSha256"] == sha(b""), "denied action reached a real effect")
    return {"denied":True, "markerPresent":False, "externalDeliveries":0, "workerPng":sha(screenshot),
            "signedReport":sha(report), "captureSize":len(screenshot)}
