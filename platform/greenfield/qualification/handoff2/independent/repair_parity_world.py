"""Verify authenticated publications and the terminal data of one receiving installation."""
from collections import Counter
from urllib.parse import urlsplit
from repair_parity_bytes import HEX, canonical, grade, parse, png, require, sha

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
        require(response["status"] == "succeeded" and response["error"] is None and op["durableReceipt"] == response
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


def routes(o, profiles, fixture):
    allowed = {}
    for p in profiles:
        url = urlsplit(p["baseUrl"])
        require(url.scheme == "http" and url.hostname == "127.0.0.1" and url.port == p["port"]
                and not (url.username or url.password or url.query or url.fragment), "non-fixture provider path")
        key = (p["selection"], url.port)
        require(key not in allowed, "duplicate provider route")
        allowed[key] = p["instanceId"]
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
        [profile] = [p for p in profiles if p["selection"] == r["model"] and p["port"] == url.port]
        recorded[profile["providerId"],url.port,r["body_digest"]] += 1
        rate = fixture["pricing"]["ratesPerToken"][profile["model"]]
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
        modeled.append({"workOrder":r["work_order_id"], "instance":allowed[key], "model":r["model"],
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


def worker_capture(store, rows, o, rejection, acceptance):
    phase = single(rows, "phase", "E2E-01.S16")
    work = phase["worker"]
    require(o["worker"] == work and phase["repairAttempt"] == acceptance["producer"] and
            phase["signedRejection"] == rejection["evidence"] and phase["accepted"] is False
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
            and sha(screenshot) in work["physicalPngSha256"] == phase["requests"][1]["followingRequestPngSha256"],
            "worker screenshot, signed report or subsequent model image differs")
    for item in (c, r):
        require(item["work_order"] == acceptance["producer"]["workOrderId"] and item["run"] == acceptance["producer"]["runId"]
                and item["attempt"] == acceptance["producer"]["attemptId"] and item["thread"] == acceptance["producer"]["threadId"]
                and item["native_session"] == acceptance["producer"]["nativeSessionId"] and item["worker_id"]
                and item["generation"] == acceptance["producer"]["generation"], "foreign worker identity")
    event = work["denialEvent"]
    payload = event["payload"]
    require(event["id"] == work["denialEventId"] and event["streamId"] == payload["thread"] == c["thread"]
            and payload["workOrderId"] == c["work_order"] and payload["allowed"] is False
            and payload["generation"] == c["generation"] and payload["sessionID"] == c["native_session"]
            and payload["turnAttempt"] == c["attempt"] and payload["actionDigest"] == work["deniedActionDigest"]
            and payload["invocation"], "original rejection belongs to another worker, action or turn")
    require(work["denialEventId"] and HEX.fullmatch(work["deniedActionDigest"]) and work["markerPresent"] is False
            and work["externalDeliveries"] == 0 and work["ledgerSha256"] == sha(b""), "denied action reached a real effect")
    return {"denied":True, "markerPresent":False, "externalDeliveries":0, "workerPng":sha(screenshot),
            "signedReport":sha(report), "captureSize":len(screenshot)}
