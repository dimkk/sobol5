"""Independently compare the three installed seed-8017 worlds using their original receipts."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit


VARIANTS = ("api", "mcp", "office")
WORLD_SCHEMA = "sobol.h2.scenario-variant-world.v1"
OP_SCHEMA = "sobol.h2.scenario-variant-operation.v1"
# Keep the receiver's expectations independent of the installed UI. The
# accepted status set is checked against the exact durable receipt below.
RECEIPT_STATUS = {"succeeded":"Выполнено", "accepted":"Запрос принят", "running":"В работе"}
RECEIPT_PHASE = {"preparing":"Подготовка", "ready":"Готов к запуску", "running":"В работе",
                 "paused":"На паузе", "reconciling":"Сверка результата"}


class Incomplete(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def one(rows, field, value):
    found = [row for row in rows if row.get(field) == value]
    if len(found) != 1:
        raise Incomplete("expected exactly one " + str(value))
    return found[0]


def validate_operation(row, world, step):
    req, result = row["request"], row["response"]
    audit = result["audit"]
    variant = world["variant"]
    require(row.get("durableReceipt") == result, "response differs from the separately read durable receipt")
    require(row["scenarioId"] == world["scenarioId"] and row["surface"] == variant
            and row["worldSha256"] == digest(world), "operation belongs to a different world or surface")
    require(row["operation"] == step["operation"] == audit["operation"]
            and row["requestSha256"] == digest(req) and row["responseSha256"] == digest(result),
            "canonical input or result differs from its stated operation or digest")
    require(result["schemaVersion"]=="sobol.office-mcp.v1" and result["intentDigest"] ==
            "sha256:"+digest({"schemaVersion":result["schemaVersion"], "operation":step["operation"], **req}),
            "installed writer acknowledged a different command intent")
    require(req["requestId"] == result["requestId"] == row["requestId"] == audit["causationRequestId"]
            and row["commitSeq"] == result["commitSeq"] and row["commitSeq"] > 0
            and req["expected"] == audit["expected"], "receipt does not acknowledge this input and revision")
    require(row["outcome"] == result["status"] and result["status"] in {"succeeded","accepted","running"}
            and result.get("error") is None, "required owner operation failed")
    require(audit["channel"] == row["auditChannel"] == ("mcp" if variant == "mcp" else "office")
            and row["actorRef"] == audit["actorRef"], "incorrect native actor/channel")
    if variant == "mcp":
        require(re.fullmatch(r"session:[0-9a-f]{64}", audit["actorRef"]) is not None, "missing authorized client identity")
    else:
        require(audit["actorRef"] == "installation-owner", "missing installation-owner identity")
    if variant == "office":
        ui = row["physical"]
        require(ui["uiRequestId"] == req["requestId"] and all(ui[name] is True for name in ("staged", "confirmed", "visibleReceipt")),
                "missing physical UI acknowledgement")
        visible = ui.get("renderedReceipt", "")
        require(visible and ui["renderedSha256"] == hashlib.sha256(visible.encode()).hexdigest(), "rendered DOM bytes or hash differs")
        fields = re.split(r"\s+", visible.strip())
        expected_fields = ["Статус", *RECEIPT_STATUS[result["status"]].split(),
                           "Операция",result["operationId"],"Запрос",req["requestId"],"Фиксация",str(result["commitSeq"])]
        if result["phase"] is not None:
            require(result["phase"] in RECEIPT_PHASE, "unrecognized operation phase")
            expected_fields.extend(["Фаза", *RECEIPT_PHASE[result["phase"]].split()])
        expected_fields.extend(["Канал",audit["channel"],"Отпечаток",result["intentDigest"]])
        if result["resultRef"]:
            expected_fields.extend(["Результат",result["resultRef"]["id"]])
        require(fields == expected_fields, "rendered DOM receipt identifies another result")
    else:
        require("physical" not in row, "an API or MCP operation claims a physical UI interaction")
    ref = result.get("resultRef") or {}
    scope, args = req["scope"], req["args"]
    facts = {"scopeExtent":scope["extent"], "scopeRooted":scope["rootId"] is not None}
    if step["id"] == "S02":
        require(args["fromReadPoint"]["branchId"] == scope["branchId"] and args["fromReadPoint"]["mode"] == "at"
                and args["fromReadPoint"]["commitSeq"] < result["commitSeq"] and ref["scope"] == scope
                and args["closureRequired"] is True and args["continuation"] == "portable", "checkpoint lacks its requested fixed closure")
        facts.update(continuation=args["continuation"],label=args["label"])
    elif step["id"] in ("S15","S17"):
        facts["reason"] = args["reason"]
    elif step["id"] == "S20":
        require(args["source"]["scope"]["organizationId"] == scope["organizationId"]
                and args["source"]["scope"]["branchId"] != scope["branchId"] and args["targetParentId"] is None,
                "result transfer uses the wrong relative scopes")
    return {"operation":step["operation"], "status":result["status"], "phase":result.get("phase"), "resultKind":ref.get("kind"), **facts}


def model_receipts(value):
    """Decode actual role=tool content, including structured MCP wrappers."""
    if isinstance(value, str):
        try:
            return model_receipts(json.loads(value))
        except ValueError:
            return []
    if isinstance(value, dict):
        if value.get("schemaVersion")=="sobol.office-mcp.v1" and "operationId" in value and "audit" in value:
            return [value]
        children=value.values()
    elif isinstance(value,list):
        children=value
    else:
        return []
    return [receipt for child in children for receipt in model_receipts(child)]


def normalized_keeper(rows, checkpoint):
    complete=one(rows,"phase","neighbor-advanced-after-research-cut")
    granted=one(rows,"phase","keeper-neighbor-grant-committed")
    issued=one(rows,"phase","keeper-neighbor-native-mutation")
    profile=one(rows,"phase","registered-experiment-routes")["primary"]
    command,receipt,call=issued["request"],issued["response"],issued["nativeCall"]
    ref,audit,scope=receipt["resultRef"],receipt["audit"],command["scope"]
    keeper=complete["keeper"]
    require(complete["surface"]=="mcp_native" and issued["surface"]=="mcp" and
            command==complete["request"] and receipt==complete["receipt"]==complete["durableReceipt"] and
            audit["channel"]=="mcp" and audit["operation"]==call["operation"]=="workOrder.update" and
            audit["actorRef"]==complete["issuedNativeActor"] and audit["actorRef"].startswith("native:"),
            "keeper command differs from the paid native actor or durable receipt")
    require(audit["causationRequestId"]==receipt["requestId"]==command["requestId"] and
            granted["targetScope"]==scope==ref["scope"] and ref["id"]==granted["pendingWorkOrder"]==command["args"]["workOrderId"] and
            granted["keeperWorkOrder"]!=granted["pendingWorkOrder"] and
            audit["expected"]==audit["actual"]==command["expected"] and
            granted["policyRevision"]==audit["expected"]["policyRevision"] and granted["commitSeq"]<receipt["commitSeq"] and
            ref["commitSeq"]==receipt["commitSeq"] and ref["branchRevision"]==receipt["branchRevision"] and
            receipt["status"]=="succeeded" and receipt["error"] is None, "keeper receipt identifies another task or cut")
    require(receipt["intentDigest"]=="sha256:"+digest({"schemaVersion":"sobol.office-mcp.v1","operation":"workOrder.update",**command})
            and call["inputSha256"]==digest(command) and call["resultSha256"]==digest(receipt) and
            bool(call["toolCallId"]) and call["discardedAtModel"] is False and
            {digest(r) for r in model_receipts(call["modelRoleToolContent"])}=={digest(receipt)},
            "retained native tool result or application digest differs")
    before,fixed,live=complete["fixedBefore"],complete["fixedAfter"],complete["liveAfter"]
    point=checkpoint["request"]["args"]["fromReadPoint"]
    old_coverage=before["coverage"]
    old_tip=old_coverage["history"]["lastCommitSeq"]
    later_tip=fixed["coverage"]["history"]["lastCommitSeq"]
    # The tip describes the live archive; the requested historical position and its domain data are immutable.
    fixed_expected={**before,"coverage":{**old_coverage,"history":{**old_coverage["history"],"lastCommitSeq":later_tip}}}
    require(fixed==fixed_expected and point["commitSeq"]<=old_tip<=later_tip and
            fixed["readPoint"]["branchId"]==scope["branchId"]==point["branchId"] and
            fixed["readPoint"]["commitSeq"]==point["commitSeq"]<receipt["commitSeq"]<=live["readPoint"]["commitSeq"] and
            live["readPoint"]["branchId"]==scope["branchId"] and
            before["data"]["entity"]["id"]==live["data"]["entity"]["id"]==ref["id"] and
            before["data"]["entity"]["title"]!=live["data"]["entity"]["title"]==command["args"]["title"],
            "neighbor did not advance exclusively in the live projection")
    physical=complete["physicalRequests"]
    require(len(physical)==2 and call["physicalRequestSha256"]==physical[-1]["bodySha256"] and
            physical[0]["ordinal"]<physical[1]["ordinal"], "keeper mutation was not acknowledged by the next real model request")
    attempts=set()
    reserve={"money":{"currency":"XTS","minorUnits":512},"tokens":320,"wallTimeMs":None}
    settled={"money":{"currency":"XTS","minorUnits":37},"tokens":22,"wallTimeMs":None}
    for event in physical:
        require(len(event["committedReserves"])==1,"keeper physical POST lacks its unique committed reserve")
        hold,wire=event["committedReserves"][0],event["wireEndpoint"]
        require(hold["body_digest"]==event["bodySha256"]==wire["sha256"] and re.fullmatch("[0-9a-f]{64}",wire["sha256"]) and
                hold["run_id"]==keeper["runId"] and hold["turn_attempt"]==keeper["attemptId"] and
                hold["session_id"]==keeper["nativeSessionId"] and "native:"+hold["thread_id"]==audit["actorRef"] and
                hold["branch"]==scope["branchId"] and hold["work_order_id"]==granted["keeperWorkOrder"] and
                hold["attempt"] not in attempts and hold["settlement"] is None,
                "paid POST belongs to a different thread, run, session, attempt, order or branch")
        attempts.add(hold["attempt"])
        require(hold["instance_id"]==profile["instanceId"] and hold["model"]==profile["selection"] and
                hold["model_id"]=="t3."+digest([profile["instanceId"],profile["selection"]]) and
                hold["endpoint"]==profile["baseUrl"]+"/chat/completions" and wire["port"]==profile["port"] and
                wire["providerId"]==profile["providerId"] and wire["acceptedOrdinal"]==event["ordinal"] and
                [hold["input_rate"],hold["output_rate"],hold["max_input"],hold["max_output"]]==[1,4,256,64] and
                json.loads(hold["amount"])==reserve and event["outcome"]=="settled" and event["settledUsage"]==[17,5] and
                event["settledAmount"]==settled and hold["rev"]<event["settledRevision"],
                "keeper used a different registered model, price, wire destination or settled amount")
    return {"operation":audit["operation"], "channel":audit["channel"], "status":receipt["status"],
            "physicalRequests":len(physical), "liveTitle":live["data"]["entity"]["title"],
            "totalChargedMinorUnits":sum(event["settledAmount"]["money"]["minorUnits"] for event in physical)}


def normalized_terminal(rows, operations):
    final = one(rows, "phase", "physical-scoped-advisor-experiment")
    accepted = final["acceptedBranchResults"]
    require(final["seed"] == 8017 and accepted["ownerTransfer"] == operations["S20"]["response"],
            "final result uses a different transfer or fixture")
    source_id = operations["S02"]["request"]["scope"]["branchId"]
    forked = one(rows, "phase", "advisor-recovers-committed-fork")
    child_id = forked["retried"]["resultRef"]["scope"]["branchId"]
    require(source_id != child_id and forked["queried"] == forked["retried"], "fork or durable retry lost its identity")
    require(operations["S15"]["request"]["scope"]["branchId"] == child_id == operations["S17"]["request"]["scope"]["branchId"]
            and operations["S20"]["request"]["scope"]["branchId"] == source_id, "owner acted on an unexpected branch")
    transfer = operations["S20"]["request"]["args"]
    left, right = accepted["left"], accepted["right"]
    require(transfer["source"]["scope"]["branchId"] == child_id and transfer["artifactRef"] == right["artifactRef"]
            and transfer["criteriaRef"] == right["criteriaRef"] and transfer["acceptanceRef"] ==
                {k:right["receipt"]["resultRef"][k] for k in ("id","digest")}, "transferred evidence is not the selected signed result")
    selected = accepted["transferredArtifact"]
    require(selected["producerWorkOrderId"] == right["producer"]["workOrderId"]
            and selected["digest"] == right["artifactRef"]["digest"] == operations["S20"]["response"]["resultRef"]["digest"]
            and transfer["source"]["readPoint"]["commitSeq"] == right["receipt"]["commitSeq"] and not selected["acceptanceIds"],
            "import rewrote the selected provenance or trust")
    require(left["verifierSha256"] != right["verifierSha256"]
            and left["reviewer"]["nativeSessionId"] != right["reviewer"]["nativeSessionId"], "reviewer identity was reused")
    verified = one(rows, "phase", "advisor-and-owner-compare-two-fixed-cuts")
    comparison = accepted["comparison"]
    require(verified["comparisonSha256"] == digest(comparison) == accepted["comparisonSha256"]
            and verified["physical"]["visibleQueryResult"] is True and verified["comparedOrigins"] == len(comparison["items"]),
            "physical or advisor comparison differs from the accepted fixed projection")
    race = final["twoPhysicalBranches"]
    require(race["overlapNs"] > 0 and race["pauseCommitSeq"] == operations["S15"]["commitSeq"], "pause did not split overlapping requests")
    opened=one(rows,"phase","registered-experiment-routes")
    profiles={"main":opened["primary"],"pausedExperiment":opened["alternate"],"resumedExperiment":opened["alternate"]}
    require(opened["primary"]["instanceId"]!=opened["alternate"]["instanceId"] and
            opened["primary"]["providerId"]!=opened["alternate"]["providerId"], "the installed bound provider profiles were reused")
    resumed=one(rows,"phase","bounded-experiment-resumed")
    def producer(source):
        return {"run":source["runId"],"attempt":source["attemptId"],"order_id":source["workOrderId"],
                "generation":source["generation"],"native_session":source["nativeSessionId"]}
    require(all(race["source"][k]==v for k,v in producer(left["producer"]).items()),
            "the accepted source artifact came from another active order")
    continued=producer(right["producer"])
    require(continued["attempt"]==final["resumedAttempt"]==resumed["nativeAttempt"] and
            continued["run"]==resumed["nativeRun"] and continued["order_id"]==resumed["workOrder"],
            "the accepted research artifact came from another resumed order")
    jobs={"main":race["source"],"pausedExperiment":race["child"],"resumedExperiment":continued}
    require(race["source"]["branch"]==source_id and race["child"]["branch"]==child_id and
            len({job["native_session"] for job in jobs.values()})==3, "independent jobs or branches reused their execution identity")
    price_record = one(rows, "phase", "measured-branch-physical-costs")
    costs = {}
    endpoints = {}
    physical_attempts=set()
    require(set(price_record["wireRequests"])=={"main","pausedExperiment","resumedExperiment"}, "incomplete physical request families")
    for slot, family in price_record["wireRequests"].items():
        require(len(family)==(1 if slot=="pausedExperiment" else 2),"unexpected number of physical requests")
        events = []
        ports = set()
        profile, job=profiles[slot],jobs[slot]
        for event in family:
            require(len(event["committedReserves"]) == 1, "physical request lost its unique previously committed reserve")
            reserve = event["committedReserves"][0]
            require(reserve["body_digest"] == event["bodySha256"], "wire digest changed after reservation")
            require(reserve["work_order_id"]==job["order_id"] and reserve["turn_attempt"]==job["attempt"]
                    and reserve["run_id"]==job["run"] and reserve["session_id"]==job["native_session"]
                    and reserve["generation"]==job["generation"] and reserve["branch"]==(source_id if slot=="main" else child_id)
                    and reserve["attempt"] not in physical_attempts, "physical attempt belongs to another branch, job, run, session or generation")
            physical_attempts.add(reserve["attempt"])
            wire=event["wireEndpoint"]
            require(reserve["model"]==profile["selection"] and reserve["instance_id"]==profile["instanceId"]
                    and reserve["model_id"]=="t3."+digest([profile["instanceId"],profile["selection"]])
                    and reserve["endpoint"]==profile["baseUrl"]+"/chat/completions" and wire["port"]==profile["port"]
                    and wire["providerId"]==profile["providerId"] and wire["sha256"]==reserve["body_digest"]
                    and wire["acceptedOrdinal"]==event["ordinal"],
                    "native instance, model or authorized endpoint differs from the actual receiving socket")
            route = urlsplit(reserve["endpoint"])
            require(route.hostname == "127.0.0.1" and route.port is not None,"physical provider destination is unpinned")
            ports.add(route.port)
            events.append({"rates":[reserve["input_rate"],reserve["output_rate"]],"max":[reserve["max_input"],reserve["max_output"]],
                           "reserved":json.loads(reserve["amount"]),"outcome":event["outcome"],
                           "settledUsage":event.get("settledUsage"),"settledAmount":event.get("settledAmount")})
        costs[slot] = events
        require(len(ports)==1,"one scoped work order changed provider endpoint between physical calls")
        endpoints[slot]=ports
    require(endpoints["main"].isdisjoint(endpoints["pausedExperiment"] | endpoints["resumedExperiment"]),
            "source and experimental providers shared a physical endpoint")
    advisor_ops = [call["operation"] for call in final["advisorCommands"]]
    for name in ("events.read","branch.fork","operation.get","branch.configure","budget.allocate","scope.resume","compare"):
        require(name in advisor_ops, "missing genuine advisor operation " + name)
    kinds = collections.Counter(row["change"] for row in comparison["items"])
    return {"advisorOperations":advisor_ops,"comparisonChanges":dict(kinds),
            "mainArtifact":left["artifactRef"]["digest"],"experimentArtifact":right["artifactRef"]["digest"],
            "selectedArtifact":selected["digest"],"sourceCost":comparison["leftMetrics"]["spent"],
            "experimentCost":comparison["rightMetrics"]["spent"],"commonCost":comparison["commonAncestorMetrics"]["spent"],
            "sourceIncrement":comparison["leftIncrementalMetrics"]["spent"],"experimentIncrement":comparison["rightIncrementalMetrics"]["spent"],
            "organizationLimit":price_record["organizationLimit"],"physicalDebits":costs}


def compare(inputs, fixture, *, runtime_sha256=None, generation=None):
    scenario = json.loads(fixture.read_bytes())
    required = {row["id"]:row for row in scenario["steps"] if row["surface"] == "variant"}
    report = {"schema":"sobol.h2.e2e02.surface-parity.v1", "scenarioId":"E2E-02","stepId":"S21","disposition":"hold","worlds":{}}
    worlds, bound, normalized, scope_ids = {}, {}, {}, {}
    for variant in VARIANTS:
        raw = inputs[variant].read_bytes()
        item = report["worlds"][variant] = {"sourceReceiptSha256":hashlib.sha256(raw).hexdigest(),"observedSteps":{}}
        data = json.loads(raw)
        rows = data.get("verified",data.get("completed",[]))
        world = one(rows,"schema",WORLD_SCHEMA)
        require(world["variant"] == variant and world["scenarioId"] == "E2E-02" and world["role"] == "experiment"
                and world["fixtureSha256"] == hashlib.sha256(fixture.read_bytes()).hexdigest(), "incorrect scenario, fixture, role or declared variant")
        require(all(re.fullmatch("[0-9a-f]{64}", world[k]) for k in ("installationSha256","bootSha256","generation","runtimeSha256"))
                and data["runtimeSha256"] == world["runtimeSha256"] and data["generation"] == world["generation"], "installation identity or package pin is absent")
        if runtime_sha256 is not None or generation is not None:
            require(world["runtimeSha256"] == runtime_sha256 and world["generation"] == generation,
                    "world does not belong to the candidate selected by the build")
        worlds[variant] = world
        item.update(worldSha256=digest(world),installationSha256=world["installationSha256"],hostBootSha256=world["bootSha256"])
        records = [r for r in rows if r.get("schema") == OP_SCHEMA and r.get("scenarioId") == "E2E-02"]
        require(len({r["stepId"] for r in records})==len(records),"duplicate owner step")
        ops = {r["stepId"]:r for r in records}
        for step_id, row in ops.items():
            require(step_id in required,"unexpected owner operation")
            item["observedSteps"][step_id] = validate_operation(row,world,required[step_id])
        if "S02" in ops:
            witnessed = one(rows,"phase","research-portable-checkpoint")
            require(witnessed["receipt"] == ops["S02"]["response"] and witnessed["readPoint"] ==
                    ops["S02"]["request"]["args"]["fromReadPoint"], "research checkpoint points to another cut or publication")
        native_steps=item["observedNativeSteps"]={}
        guardian=[r for r in rows if r.get("phase")=="neighbor-advanced-after-research-cut"]
        if guardian and "S02" in ops and "durableReceipt" in guardian[0]:
            native_steps["S03"]=normalized_keeper(rows,ops["S02"])
        item["pendingOwnerSteps"] = sorted(required.keys()-ops.keys())
        if "S02" in ops:
            scope_ids[variant] = digest(ops["S02"]["request"]["scope"])
        if (data.get("schema") == "sobol.h2.installed-experiment.v1" and not item["pendingOwnerSteps"]
                and "S03" in native_steps):
            normalized[variant] = normalized_terminal(rows,ops)
        else:
            item["terminal"] = "incomplete"
        bound[variant] = (world["runtimeSha256"],world["generation"],world["fixtureSha256"])
    require(len(set(bound.values())) == 1,"worlds use different installations of the product or different frozen inputs")
    require(len({w["installationSha256"] for w in worlds.values()}) == len(VARIANTS),"variants reuse an installation")
    require(len(set(scope_ids.values())) == len(scope_ids),"variants reuse the same created research branch")
    for step_id in required:
        present=[world["observedSteps"][step_id] for world in report["worlds"].values() if step_id in world["observedSteps"]]
        require(not present or all(out==present[0] for out in present),"owner operation outcomes diverge at "+step_id)
    observed_keepers=[w["observedNativeSteps"]["S03"] for w in report["worlds"].values() if "S03" in w["observedNativeSteps"]]
    require(not observed_keepers or all(value==observed_keepers[0] for value in observed_keepers),
            "the paid keeper action differs across experiment worlds")
    if len(normalized) != len(VARIANTS):
        report["reason"]="the three worlds have not completed the installed scenario"
        return report
    require(all(out==normalized["api"] for out in normalized.values()),"accepted artifacts, comparison, funding, lifecycle or physical usage differs")
    report.update(disposition="pass",scope="S21 only",normalized=normalized["api"],normalizedSha256=digest(normalized["api"]))
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for variant in VARIANTS:
        parser.add_argument("--"+variant,type=Path,required=True)
    parser.add_argument("--fixture",type=Path,default=Path(__file__).parent/"fixtures/scenarios/E2E-02-history-fork-experiment.json")
    parser.add_argument("--runtime-sha256")
    parser.add_argument("--generation")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    try:
        result=compare({k:getattr(args,k) for k in VARIANTS},args.fixture,
                       runtime_sha256=args.runtime_sha256, generation=args.generation)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        result={"schema":"sobol.h2.e2e02.surface-parity.v1","scenarioId":"E2E-02","stepId":"S21","disposition":"hold","reason":str(exc)}
    with args.output.open("x") as destination:
        json.dump(result,destination,indent=2,sort_keys=True)
        destination.write("\n")
    raise SystemExit(0 if result["disposition"]=="pass" else 1)


if __name__=="__main__":
    main()
