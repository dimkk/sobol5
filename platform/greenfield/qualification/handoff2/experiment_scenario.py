"""Installed H2 historical research and bounded parallel-branch experiment (seed 8017)."""
import base64
from contextlib import closing, contextmanager
import hashlib
import json
import re
import sqlite3
from pathlib import Path
import subprocess
import time
import urllib.error
import urllib.request

from advisor_scenario import native_office_actor
from branch_barrier import overlap_and_pause, rebind_main
from effect_scenario import lost_ack_witness
from execution_scenario import approve_bounded_command, output_artifact, producer_script
from experiment_results import build_result, compare_and_transfer, fixed_projection, grade_result
from handoff_host import branch_expected,canonical,verify_inactive_branch
from native_mcp import NoRedirect
from physical_request_witness import PhysicalRequestWitness
from office_mcp_scenario import administrative_token,change_grant,owner_browser,owner_command,receive,request_id
from rendezvous import owner_rpc, use_owner_rpc_channel
from scenario_surface import ScenarioSurface, physical_office
from scoped_office_call import applied_request
from signed_scenario import instance_key


def amount(n):
    return {"money":{"currency":"XTS","minorUnits":n},"tokens":n,"wallTimeMs":None}


def advisor_progress(db, actor, order, branch, at, record):
    """Observe the original turn only. Never copy session identifiers or failure text."""
    bound = actor.binding
    row = db.execute("""SELECT j.settled=0, a.status IN ('ready','running'),
        j.run=? AND j.attempt=? AND j.native_session=? AND j.provider_session=? AND j.instance=?,
        r.status='running' AND json_extract(r.payload_json,'$.activeAttemptId')=j.attempt,
        x.status='running' AND x.provider_thread_id=j.provider_thread,
        p.status='active' AND p.provider_session_id=j.provider_session AND p.owner_node_id IS NULL
          AND json_extract(p.payload_json,'$.nativeThreadRef.strength')='strong'
          AND json_extract(p.payload_json,'$.nativeThreadRef.nativeId')=j.native_session
          AND json_extract(p.payload_json,'$.providerInstanceId')=j.instance,
        t.active_provider_thread_id=j.provider_thread AND t.archived_at IS NULL AND t.deleted_at IS NULL,
        r.status='completed', r.status='failed', r.status IN ('cancelled','interrupted')
        FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
        LEFT JOIN orchestration_v2_projection_threads t ON t.thread_id=j.thread
        LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
        LEFT JOIN orchestration_v2_projection_run_attempts x ON x.thread_id=j.thread AND x.run_id=j.run AND x.attempt_id=j.attempt
        LEFT JOIN orchestration_v2_projection_provider_threads p ON p.thread_id=j.thread AND p.provider_thread_id=j.provider_thread
        WHERE j.thread=? AND j.order_id=? AND a.branch=?""",
        (bound["runId"],bound["attemptId"],bound["nativeSessionId"],bound["providerSessionId"],
         bound["providerInstanceId"],bound["threadId"],order,branch)).fetchone()
    flags = ("unsettled","activationLive","sameBinding","runLive","attemptLive","sessionLive","threadLive",
             "completed","failed","interrupted")
    live = bool(row and all(row[:7]) and actor.failure is None and not actor.ended.is_set())
    record({"phase":"advisor-progress","at":at,"present":row is not None,"live":live,
            "modelEnded":actor.ended.is_set(),"modelFailed":actor.failure is not None,
            **dict(zip(flags,map(bool,row or ())))})
    return live


def configure_experiment_child(surface, actor, child, rights, envelope, settings):
    # S15/S17 share one external MCP permission. Grant it first: it advances
    # the global revision without refreshing the native advisor's binding.
    surface.prepare_group(child, [("S15", "scope.pause"), ("S17", "scope.resume")])
    issued = actor.grant(child, rights)
    intent = envelope(child, settings)
    if intent["expected"]["policyRevision"] != issued["policyRevision"]:
        raise AssertionError("advisor policy changed before configuring the experiment")
    return actor.call("branch.configure", intent)


@contextmanager
def experiment_resume_selection(variant, study, child, settings, configuration, capabilities, change, record):
    """S17 is an owner operation. S10's native advisor grant belongs to a different principal."""
    ref = configuration["resultRef"]
    model = settings["modelId"]
    intent = {"schemaVersion":"sobol.office-mcp.v1", "operation":"branch.configure", "scope":child,
              "requestId":configuration["requestId"], "expected":configuration["audit"]["expected"], "args":settings}
    if (variant not in ("api", "office", "mcp") or study["organizationId"] != child["organizationId"]
            or study["branchId"] == child["branchId"] or child["rootId"] is not None
            or child["extent"] != "subtree" or ref["scope"] != child or ref["id"] != child["branchId"]
            or settings["targetBranchId"] != child["branchId"]
            or configuration["intentDigest"] != "sha256:"+hashlib.sha256(canonical(intent)).hexdigest()
            or configuration["status"] != "succeeded" or configuration["audit"]["operation"] != "branch.configure"
            or configuration["audit"]["channel"] != "mcp" or not configuration["audit"]["actorRef"].startswith("native:")
            or not re.fullmatch(r"t3\.[0-9a-f]{64}", model)):
        raise AssertionError("S17 requires the configured experimental child and its registered profile")
    client = variant == "mcp"
    def observe(scope):
        response = capabilities(scope)
        if response["readPoint"]["branchId"] != scope["branchId"]:
            raise AssertionError("capabilities returned another branch")
        return response["data"]
    source, before = observe(study), observe(child)
    if ("scope.resume" not in before["availableOperations"] or source["policyRevision"] != before["policyRevision"]
            or (client and before["allowedModelIds"] != [])
            or (not client and model not in before["allowedModelIds"])):
        raise AssertionError("unexpected authority before the experiment continuation")
    permission = "sobol:model:select:" + model
    witness = {"phase":"experiment-resume-profile", "scenarioId":"E2E-02", "stepId":"S17",
               "surface":variant, "scope":child, "profile":model, "configuration":configuration["operationId"], "intent":intent,
               "before":before, "sourceBefore":source}
    if client:
        witness["grant"] = change("control.grant", child, before["policyRevision"], [permission])
    try:
        active = witness["active"] = observe(child)
        if (active["availableOperations"] != before["availableOperations"]
                or active["allowedModelIds"] != ([model] if client else before["allowedModelIds"])
                or (client and active["policyRevision"] != witness["grant"]["policyRevision"])):
            raise AssertionError("S17 selection exceeded the preconfigured experimental profile")
        yield
    finally:
        if client:
            witness["revoke"] = change("control.revoke", child, witness["grant"]["policyRevision"], [permission])
        after = witness["after"] = observe(child)
        other = witness["sourceAfter"] = observe(study)
        if (any(after[k] != before[k] or other[k] != source[k]
                for k in ("allowedModelIds", "availableOperations", "bindingEpoch", "serverEpoch"))
                or (client and after["policyRevision"] != witness["revoke"]["policyRevision"])):
            raise AssertionError("the temporary experiment selection changed another permission")
        record(witness)


def exercise_experiment(args,origin,secret,session_id,mcp,database,witness,standard,specs,*,installation,providers):
    from repair_scenario import seed_organization_through_s10
    seed=seed_organization_through_s10(args,origin,secret,session_id,mcp,specs,database,standard,witness,
                                       installation=installation,providers=providers,seed=8017)
    with use_owner_rpc_channel(args,origin,secret), lost_ack_witness(scenario="E2E-02") as external:
        return _exercise_experiment(args,origin,secret,session_id,mcp,database,witness,specs,external,seed)


def _exercise_experiment(args,origin,secret,session_id,mcp,database,witness,specs,external,seed):
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    owner=administrative_token(origin,secret,http)
    def provision(command):
        try:
            return owner_command(origin,owner,http,command)
        except urllib.error.HTTPError as exc:
            try:
                code=json.loads(exc.read(1024)).get("error")
            except (ValueError,AttributeError):
                code=None
            if not isinstance(code,str) or not re.fullmatch(r"[A-Z_]{2,64}|owner_authorization_required|organization_command_rejected",code):
                code="unknown"
            raise AssertionError(f"owner operation {command['op']} returned HTTP {exc.code} ({code})") from exc
    primary_instance=witness.instance_id
    alternate_instance=witness.alternate_instance_id
    installed_profiles = {(row["instanceId"],row["selection"]):row for row in witness.profiles}
    primary_profile=installed_profiles[(primary_instance,witness.selection)]
    alternate_profile=installed_profiles[(alternate_instance,witness.alternate_selection)]
    if (primary_instance==alternate_instance or primary_profile["providerId"]==alternate_profile["providerId"]
            or primary_profile["port"]==alternate_profile["port"]):
        raise AssertionError("seed 8017 requires distinct installed native instances and physical model receivers")
    selections=["t3."+hashlib.sha256(canonical([row["instanceId"],row["selection"]])).hexdigest()
                for row in (primary_profile,alternate_profile)]
    args.verified.append({"phase":"registered-experiment-routes",
                          "primary":primary_profile,"alternate":alternate_profile})
    by_op={row["operation"]:row for row in specs}
    def domain(kind,op,payload):
        return owner_rpc(args,origin,secret,kind,op,payload)
    def read(op,scope,point=None,arguments=None,page=None):
        query={"scope":scope,"readPoint":point or {"mode":"live"},"args":arguments or {}}
        if page:
            query["page"]=page
        return domain("Query",op,query)
    def envelope(scope,arguments):
        return {"scope":scope,"requestId":request_id(),"expected":branch_expected(read,scope),"args":arguments}
    def write(op,scope,arguments):
        out=domain("Command",op,envelope(scope,arguments))
        if out.get("status") not in {"succeeded","accepted","running"}:
            raise AssertionError("canonical owner operation failed: "+op+" "+str((out.get("error") or {}).get("code")))
        return out
    def grant_surface(scope,permissions):
        policy=read("capabilities.get",scope)["data"]["policyRevision"]
        return change_grant(origin,owner,http,session_id,scope,policy,"control.grant",permissions)
    surface=ScenarioSurface(args,origin,secret,database,mcp,specs,domain,grant_mcp=grant_surface,scenario_id="E2E-02",role="experiment")
    def variant_write(step,op,scope,arguments):
        out=surface.invoke(step,op,envelope(scope,arguments))
        if out.get("status") not in {"succeeded","accepted","running"}:
            raise AssertionError(f"{step} did not commit the owner operation via {surface.variant}")
        return out
    criteria={"items":[{"id":"separate","description":"Retain the verified two-client tally.",
               "verification":{"kind":"test","instruction":"Verify two independent clients after a Node restart."},"required":True}]}
    def draft(scope,title,who,description,parent=None):
        return write("workOrder.create",scope,{"title":title,"description":witness.prompt+" "+description,
               "priority":"normal","assigneeId":who,"parentWorkOrderId":parent,"criteria":{"kind":"draft","draft":criteria}})["resultRef"]["id"]
    fixture=json.loads(Path(__file__).with_name("organization.fixture.v1.json").read_bytes())
    scope=seed["organizationScope"]
    ids=seed["aliases"]
    activation=seed["activation"]
    if (seed["seed"]!=8017 or activation["binding"]["order_id"]!=seed["workOrderId"]
            or activation["binding"]["activation"]!=activation["receipt"]["operationId"]
            or activation["receipt"]["phase"]!="running" or not activation["binding"]["native_session"]
            or set(record["alias"] for record in fixture["organization"]["nodes"])-ids.keys()):
        raise AssertionError("experiment setup did not reach S10 with the actual funded scoped producer and original topology")
    args.verified.append({"phase":"research-fixture-native-owner",**seed["topology"]})
    cap=read("capabilities.get",scope)["data"]
    if any(model not in cap["allowedModelIds"] for model in selections):
        raise AssertionError("T3 did not advertise the two installed deterministic experiment selections")
    study={**scope,"rootId":ids["research"]}
    advisor_order=draft(scope,"Coordinate authorized research fork",ids["advisor"],"Only use the specifically issued Office permissions.")
    pricing=fixture["pricing"]
    def tariff(alias):
        rates=pricing["ratesPerToken"][alias]
        return {"inputTokenMinorUnits":rates["inputMinorUnits"],"outputTokenMinorUnits":rates["outputMinorUnits"]}
    budget=seed["openingBudget"]
    original=budget["opening"]
    root_revision=budget["availableRevision"]
    if (budget["id"]!=original["budgetId"] or budget["current"]["modelRates"]!={
            selections[0]:tariff("inert"),selections[1]:tariff("inert-alt")} or budget["current"]["source"] is not None):
        raise AssertionError("the original bounded seed wallet did not retain both approved model prices")
    def allocate_root(target,units):
        nonlocal root_revision
        allocated=write("budget.allocate",scope,{"sourceScope":scope,"targetScope":target,"sourceBudgetId":original["budgetId"],
                "sourceBudgetRevision":root_revision,"targetExpected":branch_expected(read,target),"amount":amount(units)})
        root_revision+=1
        return allocated
    wallet=allocate_root(study,pricing["experimentAllocationMinorUnits"])
    product_scope={**scope,"rootId":ids["product"]}
    keeper_order=draft(product_scope,"Coordinate the independent product change",ids["keeper_product"],"Submit the authorized factual update.")
    keeper_scope={**product_scope,"rootId":keeper_order}
    product_work=draft(keeper_scope,"Advance the neighboring product module",None,
                       "Retain the pending product obligation while research is replayed.",parent=keeper_order)
    advisor_self={**scope,"rootId":advisor_order,"extent":"self"}
    keeper_self={**scope,"rootId":keeper_order,"extent":"self"}
    write("scope.pause",keeper_self,{"reason":"Keep this factual update isolated from the seeded product worker"})
    write("scope.pause",advisor_self,{"reason":"Start the advisor only after the owner completes the read-only replay"})
    write("scope.pause",{**scope,"rootId":product_work,"extent":"self"},{"reason":"Keep the factual neighboring work pending"})
    declared=external["declaration"]
    effect_bytes=canonical({"version":1,**declared,"target":external["endpoint"],"method":"POST","maxDeliveries":1})
    effect_input=provision({"op":"control.stageInput","scope":product_scope,"workOrderId":product_work,
        "requestId":request_id(),"expected":branch_expected(read,product_scope),"declaredEffects":[declared],
        "files":[{"path":"effect-intent.json","contentBase64":base64.b64encode(effect_bytes).decode(),"executable":False}]})
    if (effect_input["declaredEffects"]!=[declared] or effect_input["workOrderId"]!=product_work or
        [item["digest"] for item in effect_input["inputs"]]!=["sha256:"+hashlib.sha256(effect_bytes).hexdigest()]):
        raise AssertionError("the declared external replay witness is not bound to the paused product work")
    allocate_root({**scope,"rootId":advisor_order},20000)
    allocate_root({**scope,"rootId":keeper_order},4000)
    primary=draft(study,"Investigate the shared tally",ids["researcher_a"],"Study the retained application and its frozen behavior.")
    source_local={**scope,"rootId":primary,"extent":"self"}
    write("scope.pause",source_local,{"reason":"Prepare the isolated immutable research input"})
    allocate_root({**study,"rootId":primary},12000)
    source_bytes=Path(__file__).with_name("shared-canvas.mjs").read_bytes()
    staged=provision({"op":"control.stageInput","scope":study,"workOrderId":primary,
           "requestId":request_id(),"expected":branch_expected(read,study),"reviewInputPath":"app.mjs",
           "files":[{"path":"app.mjs","executable":False,"contentBase64":base64.b64encode(source_bytes).decode()}]})
    steps=[{"id":"independent-result","text":"Check the two-client application.","verify":"Use independent persisted identities after restart."}]
    authored=write("plan.set",study,{"workOrderId":primary,"basedOnPlanVersion":None,"steps":steps})
    def total_limit(projection):
        amounts=[group["limit"]["money"] for group in projection["data"]["groups"] if group["limit"]]
        if any(not value or value["currency"]!=pricing["currency"] for value in amounts):
            raise AssertionError("the scoped wallet has an unexpected currency or unknown measure")
        return sum(value["minorUnits"] for value in amounts)
    funded=read("resources.get",scope)
    total=total_limit(funded)
    if total!=pricing["rootBudgetMinorUnits"]:
        raise AssertionError("scoped research allowances changed the single opening authorization")
    args.verified.append({"phase":"seed-8017-scoped-funding","opening":original["budgetId"],"commitSeq":funded["readPoint"]["commitSeq"],
                          "currency":pricing["currency"],"totalLimits":total,"researchAllowance":wallet["resultRef"]["id"]})
    args.verified.append({"phase":"existing-seed-with-funded-research","scenarioId":"E2E-02","stepId":"S01",
        "surface":"harness","coverage":"operation_and_assertions","recipe":"E2E-01-through-S10","seed":seed["seed"],
        "nestedStepsSha256":hashlib.sha256(canonical(seed["steps"])).hexdigest(),"organization":scope,
        "workOrderId":seed["workOrderId"],"activation":activation,"keeperDelegation":seed["keeperDelegation"],
        "researchWorkOrder":primary,"reviewers":[ids["reviewer_a"],ids["reviewer_b"]],
        "openingAuthorization":original,"openingBudgetRevision":budget["availableRevision"],
        "researchAllocation":wallet,"scopedPlan":authored,"frozenWorkspaceTree":staged["tree"]})
    def begin_keeper():
        return write("scope.resume",keeper_self,{"reason":"Start the isolated product guardian while funded research remains paused"})
    keeper_wire=PhysicalRequestWitness(database,keeper_order,witness,[])
    with native_office_actor(args,origin,secret,database,witness,product_scope,"coordinator",physical_witness=keeper_wire,
            assignment={"scope":product_scope,"workOrderId":keeper_order,"start":begin_keeper}) as keeper:
        key=request_id()
        defined=provision({"op":"put","branch":scope["branchId"],"request":request_id(),
                     "expected":branch_expected(read,scope)["branchRevision"],"entity":{"key":key,"parent":instance_key(ids["research"]),
                     "kind":"instruction","text":"Retain both clients and their persisted identities when comparing the experiment.",
                     "links":[],"refs":[]}})
        surface.prepare("S02","checkpoint.create",study)
        current=read("organization.get",scope)
        point={"mode":"at","branchId":scope["branchId"],"commitSeq":current["readPoint"]["commitSeq"]}
        checkpoint=variant_write("S02","checkpoint.create",study,{"fromReadPoint":point,"label":"Seed 8017 research complete scope",
                              "continuation":"portable","closureRequired":True})
        ref={k:checkpoint["resultRef"][k] for k in ("id","digest")}
        args.verified.append({"phase":"research-portable-checkpoint","scenarioId":"E2E-02","stepId":"S02",
                              "surface":surface.variant,"coverage":"operation_and_assertions","readPoint":point,"receipt":checkpoint})
        checkpoint_projection=fixed_projection(read,study,point,include_graph=True)
        source_data=checkpoint_projection["entities"]
        before_neighbor=read("entity.get",product_scope,point,{"entityId":product_work})
        keeper_grant=keeper.grant(keeper_scope,[by_op[k]["neededPermission"] for k in ("capabilities.get","workOrder.update")])
        args.verified.append({"phase":"keeper-neighbor-grant-committed","scenarioId":"E2E-02","stepId":"S03",
                              "surface":"api","coverage":"partial","keeperWorkOrder":keeper_order,
                              "pendingWorkOrder":product_work,"targetScope":keeper_scope,
                              "requestId":keeper_grant["requestId"],"policyRevision":keeper_grant["policyRevision"],
                              "commitSeq":keeper_grant["commitSeq"]})
        new_title="Verify the saved product tally on two independent clients after the next restart"
        update,updated=keeper.call_fresh("workOrder.update",envelope(keeper_scope,{"workOrderId":product_work,"title":new_title}))
        args.verified.append({"phase":"keeper-neighbor-native-mutation","scenarioId":"E2E-02","stepId":"S03",
                              "surface":"mcp","coverage":"partial","operation":"workOrder.update",
                              "request":update,"response":updated,"nativeCall":keeper.calls[-1],"researchReadPoint":point})
        if updated["status"]!="succeeded" or updated["commitSeq"]<=point["commitSeq"]:
            code=(updated.get("error") or {}).get("code") or "NO_NEWER_COMMIT"
            raise AssertionError(f"native guardian workOrder.update did not advance the neighboring module ({code})")
    fixed_neighbor=read("entity.get",product_scope,point,{"entityId":product_work})
    live_neighbor=read("entity.get",product_scope,arguments={"entityId":product_work})
    if (fixed_neighbor["data"]!=before_neighbor["data"] or fixed_neighbor["readPoint"]!=before_neighbor["readPoint"] or
            before_neighbor["data"]["entity"]["title"]==new_title or
            live_neighbor["data"]["entity"]["title"]!=new_title):
        raise AssertionError("the neighboring module did not diverge from its immutable historical projection")
    physical=keeper_wire.verify(fixture,request_count=2,expected_model=witness.selection,
                                expected_instance=witness.instance_id)
    with keeper_wire.reader() as db:
        durable=db.execute("SELECT receipt FROM sobol_control_commits WHERE request=? AND operation='workOrder.update'",
                           (update["requestId"],)).fetchall()
        if len(durable)!=1 or json.loads(durable[0]["receipt"])!=updated:
            raise AssertionError("the keeper's delivered tool receipt differs from its sole native publication")
        actual_rows=db.execute("SELECT attempt FROM sobol_control_native_physical WHERE turn_attempt=? AND work_order_id=?",
                               (keeper.binding["attemptId"],keeper_order)).fetchall()
    paid={event["committedReserves"][0]["attempt"] for event in physical}
    if {row["attempt"] for row in actual_rows}!=paid or len(actual_rows)!=len(physical):
        raise AssertionError("the native keeper paid for physical traffic outside the two observed requests")
    args.verified.append({"phase":"neighbor-advanced-after-research-cut","scenarioId":"E2E-02","stepId":"S03",
                          "surface":"mcp_native","coverage":"operation_and_assertions","keeper":keeper.settlement,
                          "issuedNativeActor":"native:"+keeper.binding["threadId"],"request":update,"receipt":updated,
                          "durableReceipt":json.loads(durable[0]["receipt"]),"fixedBefore":before_neighbor,
                          "fixedAfter":fixed_neighbor,"liveAfter":live_neighbor,"physicalRequests":physical})
    history={"scope":study,"studyMember":ids["researcher_a"],"at":point["commitSeq"],"expectedNodes":source_data,"reportSelection":True}
    def exposed_routes():
        # Includes rejected physical traffic, which does not enter request_digests.
        return [{key:record[key] for key in ("providerId","port","ordinal","sha256")} for record in witness.received]
    before_replay=exposed_routes()
    effect_before=external["inspect"]()
    with owner_browser(args,origin,secret,historical=history) as view:
        selection=receive(view)["historicalSelection"]
        coordinate={"organizationId":study["organizationId"],"branchId":point["branchId"],"root":None,
                    "selected":ids["researcher_a"],"commitSeq":point["commitSeq"],"view":"space"}
        shot=selection["shot"]
        if (selection["coordinate"]!=coordinate or selection["label"]!="L1" or selection["root"] is not None or
                selection["repetition"]!=1 or not selection["rooms"] or selection["drawn"]["webgl"] is not True or
                selection["drawn"]["draws"]<=0 or shot["file"]!="replay-L1-3d.png" or shot["name"]!="replay-L1-3d"):
            raise AssertionError("the selected physical L1 Claw3D view differs from the requested historical research cut")
        png=args.output.parent/"historical-replay"/"replay-L1-3d.png"
        image=png.read_bytes()
        if (image[:8]!=b"\x89PNG\r\n\x1a\n" or hashlib.sha256(image).hexdigest()!=shot["sha256"]):
            raise AssertionError("the L1 Claw3D screenshot differs from the browser's receipt")
        args.verified.append({"phase":"physical-fixed-research-selection","scenarioId":"E2E-02","stepId":"S04",
                              "surface":"office","coverage":"operation_and_assertions","readPoint":point,"level":selection,"screenshot":shot})
        replay=receive(view)["replay"]
        if view.wait(timeout=40) or not replay.get("completed") or exposed_routes()!=before_replay:
            raise AssertionError("replaying the historical research cut produced side effects or failed factual UI checks")
    effect_after=external["inspect"]()
    if effect_before!=effect_after or effect_before["deliveries"] or effect_before["uniqueEffects"]:
        raise AssertionError("the declared independent external ledger changed while replaying a fixed cut")
    if replay["spatial"][0]!=selection or replay["at"]!=point["commitSeq"] or len(replay["repetitions"])!=2:
        raise AssertionError("historical replay does not contain both runs or the observed original L1 selection")
    args.verified.append({"phase":"physical-fixed-research-replay","scenarioId":"E2E-02","stepId":"S05","surface":"office",
                          "coverage":"partial","physicalRequestDelta":len(exposed_routes())-len(before_replay),
                          "physicalRoutesBefore":before_replay,"physicalRoutesAfter":exposed_routes(),
                          "externalDeclaration":{"operation":declared,"workOrderId":product_work,"intentSha256":hashlib.sha256(effect_bytes).hexdigest(),
                                                 "stageInput":effect_input},"externalBefore":effect_before,"externalAfter":effect_after,"report":replay})
    def begin_advisor():
        return write("scope.resume",advisor_self,{"reason":"Start this funded advisor after the observable product mutation and replay"})
    with native_office_actor(args,origin,secret,database,witness,scope,"advisor",
            assignment={"scope":scope,"workOrderId":advisor_order,"start":begin_advisor}) as actor:
        source_by_id={row["id"]:row for row in source_data}
        strategy_origin=next(row["originId"] for row in source_data if row["kind"]=="instruction" and instance_key(row["id"])==key)
        policy=read("capabilities.get",study)["data"]["policyRevision"]
        observer_rights=sorted({by_op[k]["neededPermission"] for k in ("branches.list","organization.get","events.read","resources.get")})
        change_grant(origin,owner,http,session_id,study,policy,"control.grant",observer_rights)
        perms=sorted({by_op[k]["neededPermission"] for k in ("events.read","branch.fork","operation.get","budget.allocate","compare","organization.get","resources.get")})
        actor.grant(study,perms)
        query=lambda region,at=None,arguments=None:{"scope":region,"readPoint":at or {"mode":"live"},"args":arguments or {}}
        event_query=query(study,point)
        event_cut=actor.call("events.read",event_query)
        events=event_cut["data"]
        if (event_cut["readPoint"]["branchId"]!=point["branchId"] or event_cut["readPoint"]["commitSeq"]!=point["commitSeq"] or
                events["headCommitSeq"]!=point["commitSeq"] or events["deliveredThroughCommitSeq"]>point["commitSeq"] or
                any(e["branchId"]!=point["branchId"] or e["commitSeq"]>point["commitSeq"] for e in events["events"])):
            raise AssertionError("advisor historical read escaped the fixed research cut")
        args.verified.append({"phase":"advisor-reads-fixed-research-events","scenarioId":"E2E-02","stepId":"S06",
                              "surface":"mcp_native","coverage":"operation_and_assertions","readPoint":event_cut["readPoint"],
                              "issuedNativeActor":"native:"+actor.binding["threadId"],"request":event_query,"result":event_cut,
                              "observation":actor.calls[-1]})
        intent=envelope(study,{"checkpointRef":ref,"name":"experiment/model-b","initialState":"paused","continuation":"portable"})
        source_before=fixed_projection(read,study,include_graph=True)
        discarded=actor.discard_fork_at_model(intent)
        fault={"phase":"fork-response-already-delivered-to-model","scenarioId":"E2E-02","stepId":"S07",
               "surface":"harness","coverage":"partial","fault":"F-07","requiredBoundary":"transparent_transport_fault",
               "actualBoundary":"model","transportResponseLost":False,"disposition":"REQUIRED_FAULT_MISSING",
               "requestId":intent["requestId"],"modelToolCall":discarded}
        args.verified.append(fault)
        known=actor.call("operation.get",query(study,arguments={"requestId":intent["requestId"]}))["data"]["receipt"]
        actual_fork=applied_request("branch.fork",intent,known,fresh=True,thread_id=actor.binding["threadId"])
        recovered=actor.call("branch.fork",actual_fork)
        if known!=recovered or recovered["status"]!="succeeded":
            raise AssertionError("the advisor could not recover the same committed branch receipt")
        child=recovered["resultRef"]["scope"]
        # A subtree reader only sees its current branch. The independent installation
        # owner lists children of the donor and binds the one result to the fork receipt.
        branches=read("branches.list",scope,arguments={"parentBranchId":study["branchId"]})["data"]["items"]
        named=[b for b in branches if b["name"]=="experiment/model-b"]
        source_after=fixed_projection(read,study,include_graph=True)
        if (len(named)!=1 or named[0]["id"]!=child["branchId"] or
                named[0]["parentBranchId"]!=study["branchId"] or named[0]["sourceCheckpoint"]["digest"]!=ref["digest"] or
                source_after["entities"]!=source_before["entities"]):
            raise AssertionError("retry created another branch or mutated the source")
        args.verified.append({"phase":"advisor-recovers-committed-fork","scenarioId":"E2E-02","stepId":"S09",
                              "surface":"mcp_native","coverage":"partial","request":actual_fork,"queried":known,"retried":recovered,
                              "recoveredBranches":len(named),"branchObservation":named[0],"nativeCalls":actor.calls[-2:]})
        if read("resources.get",child)["data"]["groups"]:
            raise AssertionError("the newly forked research scope inherited active funds")
        child_authority=verify_inactive_branch(database,child)
        from office_mcp_scenario import assert_denied
        assert_denied(mcp,by_op["organization.get"]["mcpName"],query(child),"FORBIDDEN")
        child_projection=fixed_projection(read,child,include_graph=True)
        inherited=child_projection["entities"]
        target_by_origin={row["originId"]:row for row in inherited}
        if set(target_by_origin)!={row["originId"] for row in source_data}:
            raise AssertionError("child lost scoped portable identities")
        remap={row["id"]:target_by_origin[row["originId"]]["id"] for row in source_data}
        if not set(remap).isdisjoint(remap.values()):
            raise AssertionError("a fork retained a source instance ID")
        for row in source_data:
            if row["parentId"] in remap and target_by_origin[row["originId"]]["parentId"]!=remap[row["parentId"]]:
                raise AssertionError("a forked member retains an incorrect internal parent")
        args.verified.append({"phase":"advisor-fork-identity-and-authority","scenarioId":"E2E-02","stepId":"S08",
                              "surface":"mcp_native","coverage":"partial","receipt":recovered,"remappedMembers":len(remap),
                              "sourceProjectionSha256":source_before["entitySha256"],
                              "originRemap":[{"originId":r["originId"],"sourceId":r["id"],"childId":remap[r["id"]]} for r in source_data],
                              "projections":{"checkpoint":checkpoint_projection,"sourceBefore":source_before,
                                             "sourceAfter":source_after,"child":child_projection},
                              "inheritedFundingGroups":0,"authorityCounts":child_authority,
                              "sourceObserverDenied":True,"branchesForStableRequest":1})
        alternate=remap[primary]
        # The continuation needs the fork's own research worker before funding.
        # An order under the organization alone has no independent review lineage.
        researcher=remap[ids["researcher_a"]]
        members={e["id"]:e for e in inherited}
        if (members[researcher]["kind"]!="matryoshka" or members[alternate]["parentId"]!=researcher
                or members[researcher]["originId"]!=source_by_id[ids["researcher_a"]]["originId"]):
            raise AssertionError("The continuation lost its branch-local research worker")
        strategy=target_by_origin[strategy_origin]
        rights=sorted({by_op[k]["neededPermission"] for k in ("branch.configure","scope.resume","budget.allocate","compare","organization.get","operation.get","branches.list","resources.get")}|{"sobol:model:select:"+selections[1]})
        settings={"targetBranchId":child["branchId"],"modelId":selections[1],
                  "strategyRef":{"id":strategy["id"],"digest":"sha256:"+defined["digest"].removeprefix("sha256:")}}
        configured=configure_experiment_child(surface,actor,child,rights,envelope,settings)
        if configured["status"]!="succeeded":
            raise AssertionError("the advisor could not configure its fresh authorized experiment")
        args.verified.append({"phase":"advisor-configures-fresh-fork","scenarioId":"E2E-02","stepId":"S10","surface":"mcp_native",
                              "coverage":"operation_and_assertions","model":selections[1],"strategy":strategy["id"],"receipt":configured})
        allocation_request,allocated=actor.call_fresh("budget.allocate",envelope(study,{"sourceScope":study,"targetScope":child,
                  "sourceBudgetId":wallet["resultRef"]["id"],"sourceBudgetRevision":1,
                  "targetExpected":branch_expected(read,child),"amount":amount(20000)}))
        if allocated["status"]!="succeeded":
            raise AssertionError("the advisor did not retain the preauthorized research allocation")
        source_funds,child_funds=read("resources.get",scope),read("resources.get",child)
        child_limit=total_limit(child_funds)
        if child_limit!=pricing["experimentAllocationMinorUnits"] or total_limit(source_funds)+child_limit!=pricing["rootBudgetMinorUnits"]:
            raise AssertionError("cross-branch funding created or lost part of the original authorization")
        args.verified.append({"phase":"conserved-research-funding","scenarioId":"E2E-02","stepId":"S11","surface":"mcp_native",
                              "coverage":"operation_and_assertions","request":allocation_request,"receipt":allocated,
                              "source":source_funds,"child":child_funds})
        args.verified.append({"phase":"native-advisor-configures-portable-fork","sourceCut":point,"child":child,
              "checkpoint":ref,"plan":authored["operationId"],"workspaceTree":staged["tree"],"calls":list(actor.calls),
              "childOpening":allocated["resultRef"],"sourceWalletXTS":20000})
        target_fund=allocated["resultRef"]["id"]
        write("budget.allocate",child,{"sourceScope":child,"targetScope":{**child,"rootId":alternate},
            "sourceBudgetId":target_fund,"sourceBudgetRevision":1,
            "targetExpected":branch_expected(read,child),"amount":amount(5000)})
        follow=None
        def prepare_obligation_and_pause():
            nonlocal follow
            # Both HTTP requests are in flight. The new obligation is funded
            # from the original allocation before the owner acknowledges pause.
            follow=draft(child,"Complete the interrupted research",researcher,"Publish the remaining pre-funded research in a fresh session.")
            write("plan.set",child,{"workOrderId":follow,"basedOnPlanVersion":None,"steps":steps})
            write("budget.allocate",child,{"sourceScope":child,"targetScope":{**child,"rootId":follow},
                "sourceBudgetId":target_fund,"sourceBudgetRevision":2,
                "targetExpected":branch_expected(read,child),"amount":amount(5000)})
            return variant_write("S15","scope.pause",child,{"reason":"Pause the experiment while both physical requests are present"})
        # Observe on independently authenticated Office and external MCP channels.
        child_policy=read("capabilities.get",child)["data"]["policyRevision"]
        change_grant(origin,owner,http,session_id,child,child_policy,"control.grant",observer_rights)
        for region,rights in ((study,perms),(child,rights)):
            actor.grant(region,rights)
        source_start=envelope(source_local,{"reason":"Start main research under its separate existing allowance"})
        frozen_main=read("organization.get",source_local)["data"]
        def resume_main():
            latest=envelope(source_local,source_start["args"])
            main_now=read("organization.get",source_local)["data"]
            command=rebind_main(source_start,latest,frozen_main,main_now)
            result=domain("Command","scope.resume",command)
            args.verified.append({"phase":"main-conditional-resume","prior":source_start["expected"],
                "current":latest["expected"],"receipt":result,
                "sourceSha256":hashlib.sha256(canonical(main_now)).hexdigest()})
            return result
        alternate_start=envelope(child,{"reason":"Start the permitted alternate deterministic experiment"})
        def paused(out):
            selected=next(b for b in read("branches.list",child)["data"]["items"] if b["id"]==child["branchId"])
            external=mcp.call(by_op["branches.list"]["mcpName"],query(child))
            second=next(b for b in external["data"]["items"] if b["id"]==child["branchId"])
            return selected["executionState"]==second["executionState"]=="paused" and external["readPoint"]["commitSeq"]>=out["commitSeq"]
        def fixed_pause(out):
            at={"mode":"at","branchId":child["branchId"],"commitSeq":out["commitSeq"]}
            request={**query(child,at),"page":{"limit":50,"cursor":None}}
            office, physical=physical_office(args,origin,secret,"E2E-02","S15","branches.list","Query",request)
            tool=by_op["branches.list"]["mcpName"]
            exchange={}
            external=mcp.call(tool,request,correlation=exchange)
            exchange.update(method="tools/call",name=tool,protocol=mcp.protocol,
                            argumentsSha256=hashlib.sha256(canonical(request)).hexdigest(),
                            structuredResultSha256=hashlib.sha256(canonical(external)).hexdigest())
            lifecycle=[]
            for value in (office,external):
                branch=[b for b in value["data"]["items"] if b["id"]==child["branchId"]]
                if (value["readPoint"]["branchId"]!=at["branchId"] or value["readPoint"]["commitSeq"]!=at["commitSeq"]
                    or len(branch)!=1 or branch[0]["executionState"]!="paused" or branch[0]["organizationId"]!=child["organizationId"]
                    or value["page"]["returned"]!=len(value["data"]["items"]) or value["page"]["hasMore"] is not False
                    or value["page"]["nextCursor"] is not None):
                    raise AssertionError("branch pause is absent from the pinned Office or MCP projection")
                lifecycle.append({k:branch[0][k] for k in ("id","organizationId","activationGeneration","executionState")})
            if lifecycle[0]!=lifecycle[1]:
                raise AssertionError("independent Office and MCP reads disagree on the selected paused generation")
            return {"request":request,"office":office,"physical":physical,"mcp":external,"mcpExchange":exchange}
        source_plan=read("plan.get",study,arguments={"workOrderId":primary})["data"]
        handler,build_calls=producer_script(source_plan)
        main_approvals=[]
        def approve_main(row):
            if build_calls and not main_approvals:
                approve_bounded_command(args,origin,secret,row,"mkdir -p results && cp app.mjs results/app.mjs",main_approvals)
        main_wire=PhysicalRequestWitness(database,primary,witness,[])
        alternate_wire=PhysicalRequestWitness(database,alternate,witness,[])
        race=overlap_and_pause(witness,database,primary,alternate,
              resume_main,lambda:actor.call("scope.resume",alternate_start),
              prepare_obligation_and_pause,paused,fixed_pause,handler,approve_main,main_wire,alternate_wire,args.verified.append)
        args.verified.append(race)
        def observe_advisor(at):
            with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
                advisor_progress(db,actor,advisor_order,study["branchId"],at,args.verified.append)
        observe_advisor("S16")
        if len(build_calls)!=2 or "outcomeSha256" not in build_calls[-1] or not follow:
            raise AssertionError("main build or the funded child obligation was not observed across the pause")
        main_job=race["sourceSettlement"]
        main_artifact=output_artifact(args,database,primary,study,main_job["thread"],read,source_bytes,repair=True,marker="branch-a")
        # Preserve the observed old order and its late response. Only the new,
        # independently funded obligation may enter the worker after reopening.
        write("scope.pause",{**child,"rootId":alternate,"extent":"self"},{"reason":"Fence the old interrupted native attempt"})
        child_good=provision({"op":"control.stageInput","scope":child,"workOrderId":follow,
            "requestId":request_id(),"expected":branch_expected(read,child),"reviewInputPath":"app.mjs",
            "files":[{"path":"app.mjs","executable":False,"contentBase64":base64.b64encode(source_bytes).decode()}]})
        child_plan=read("plan.get",child,arguments={"workOrderId":follow})["data"]
        resumed_wire=PhysicalRequestWitness(database,follow,witness,[])
        def resume_capabilities(region):
            if surface.variant=="mcp":
                return mcp.call(by_op["capabilities.get"]["mcpName"],query(region))
            return read("capabilities.get",region)
        def change_selection(op,region,revision,permissions):
            return change_grant(origin,owner,http,session_id,region,revision,op,permissions)
        with experiment_resume_selection(surface.variant,study,child,settings,configured,
                                         resume_capabilities,change_selection,args.verified.append):
            next_job,child_artifact=build_result(args,origin,secret,database,witness,child,follow,child_plan,
                lambda:variant_write("S17","scope.resume",child,{"reason":"Complete the pre-funded pending research with its remaining amount"}),
                read,source_bytes,"b",resumed_wire)
        if next_job["thread"] in (race["source"]["thread"],race["child"]["thread"]) or next_job["model"]!=witness.alternate_selection:
            raise AssertionError("continued experiment reused an old session or the wrong model")
        wire_prices={"main":main_wire.verify(fixture,expected_instance=primary_instance),
                     "pausedExperiment":alternate_wire.verify(fixture,model_alias="inert-alt",request_count=1,
                                     allow_unsettled=True,expected_model=witness.alternate_selection,expected_instance=alternate_instance),
                     "resumedExperiment":resumed_wire.verify(fixture,model_alias="inert-alt",expected_model=witness.alternate_selection,
                                                              expected_instance=alternate_instance)}
        observe_advisor("S17")
        cumulative=read("resources.get",child)
        if total_limit(cumulative)!=child_limit:
            raise AssertionError("the resumed research received a renewed allowance")
        args.verified.append({"phase":"measured-branch-physical-costs","scenarioId":"E2E-02","stepId":"S17","surface":surface.variant,
                              "coverage":"partial","organizationLimit":total,"childResources":cumulative,"wireRequests":wire_prices})
        # The review module is outside the forked research subtree. Provision the
        # experiment's own reviewer from the fixture definition under its remapped root.
        definition=next(e for e in fixture["organization"]["nodes"] if e["alias"]=="reviewer_b")
        root=target_by_origin[source_by_id[ids["research"]]["originId"]]["id"]
        assigned=write("structure.change",child,{"action":"create_matryoshka","parentId":root,"name":"reviewer_b",
            "definitionRef":{"id":"qualification-reviewer_b","digest":"sha256:"+hashlib.sha256(canonical(definition)).hexdigest()}})
        branch_reviewer=assigned["resultRef"]["id"]
        accepted_main=grade_result(args,origin,secret,owner,http,database,witness,scope,primary,ids["reviewer_a"],"a",
            source_bytes,criteria,staged,source_plan,main_job,main_artifact,read,write)
        observe_advisor("S18-left")
        accepted_child=grade_result(args,origin,secret,owner,http,database,witness,child,follow,branch_reviewer,"b",
            source_bytes,criteria,child_good,child_plan,next_job,child_artifact,read,write)
        observe_advisor("S18-right")
        args.verified.append({"phase":"both-independent-branch-decisions","scenarioId":"E2E-02","stepId":"S18",
                              "surface":"real_runtime","coverage":"operation_and_assertions",
                              "left":accepted_main,"right":accepted_child})
        surface.prepare("S20","result.transfer",study)
        if surface.variant=="mcp":
            grant_surface(child,["sobol:history:read","sobol:evidence:read"])
        def confirm_advisor_read():
            # A new reviewer changes the policy epoch. Retain the very same
            # order, named target, scope and permission. No replacement actor.
            permission=by_op["compare"]["neededPermission"]
            with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
                db.execute("BEGIN")
                live=advisor_progress(db,actor,advisor_order,study["branchId"],"S19",args.verified.append)
                binding=db.execute("""SELECT j.mcp_policy,k.policy,a.generation+1,b.generation,a.revision,
                    a.status IN ('ready','running'),j.provider_session=?,j.instance=?,
                    EXISTS (SELECT 1 FROM orchestration_v2_projection_runs r
                     JOIN orchestration_v2_projection_run_attempts x ON x.run_id=r.run_id AND x.thread_id=r.thread_id
                     WHERE r.run_id=j.run AND r.thread_id=j.thread AND x.attempt_id=j.attempt
                       AND x.provider_thread_id=j.provider_thread AND r.status='running' AND x.status='running'
                       AND json_extract(r.payload_json,'$.activeAttemptId')=j.attempt),
                    EXISTS (SELECT 1 FROM orchestration_v2_projection_provider_threads p
                     WHERE p.thread_id=j.thread AND p.provider_thread_id=j.provider_thread AND p.status='active'
                       AND p.provider_session_id=j.provider_session AND p.owner_node_id IS NULL
                       AND json_extract(p.payload_json,'$.nativeThreadRef.nativeId')=j.native_session),
                    EXISTS (SELECT 1 FROM auth_sessions s WHERE s.session_id=json_extract(a.caller,'$.sessionId')
                       AND s.revoked_at IS NULL AND julianday(s.expires_at)>julianday('now'))
                    FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
                    JOIN sobol_control_authority k ON k.singleton=1
                    JOIN sobol_control_branches b ON b.branch=a.branch
                    WHERE j.thread=? AND j.order_id=? AND j.settled=0 AND a.branch=?""",
                    (actor.binding["providerSessionId"],actor.binding["providerInstanceId"],
                     actor.binding["threadId"],advisor_order,study["branchId"])).fetchone()
                if not binding:
                    raise AssertionError("the issued advisor is not active on the original branch")
                held=set(db.execute("""SELECT branch,root FROM sobol_control_grants
                    WHERE principal=? AND epoch=? AND permission=?""",("native:"+actor.binding["threadId"],binding[2],permission)))
                # Only record booleans and ordinals. Never expose a session,
                # prompt, issuer identity or the contents of the operation.
                fences=db.execute("""SELECT e.rev,e.kind='resume',json_extract(e.value,'$.scope')='self',
                    c.generation,c.principal=b.creator,json_extract(c.receipt,'$.audit.actual.activationGeneration')=c.generation-1
                    FROM sobol_org_events e JOIN sobol_control_branches b ON b.branch=e.branch
                    LEFT JOIN sobol_control_commits c ON c.branch=e.branch AND c.rev=e.rev
                      AND c.subject=json_extract(e.value,'$.root') AND c.operation='scope.'||e.kind
                      AND ((e.kind='pause' AND c.event_type='scope.paused' AND json_extract(c.receipt,'$.phase')='paused')
                        OR (e.kind='resume' AND EXISTS (SELECT 1 FROM sobol_control_activation_receipts r
                          WHERE r.seq=c.seq AND r.receipt=c.receipt AND json_extract(r.receipt,'$.phase')='ready')))
                    WHERE e.branch=? AND e.rev>? AND e.kind IN ('pause','resume') ORDER BY e.rev""",
                    (study["branchId"],binding[4]+1)).fetchall()
            args.verified.append({"phase":"comparison-authority-observed","issued":binding[2],"current":binding[3],
                "activationLive":bool(binding[5]),"sameProvider":all(binding[6:8]),"attemptLive":bool(binding[8]),
                "sameSession":bool(binding[9]),"issuerLive":bool(binding[10]),"policyChanged":binding[0]!=binding[1],
                "fences":[dict(zip(("revision","resume","selfOnly","generation","owner","conditional"),f)) for f in fences]})
            if not {(study["branchId"],instance_key(study["rootId"])),(child["branchId"],"")}.issubset(held):
                raise AssertionError("the advisor lost an explicitly named comparison right before the fixed reads")
            if not all(binding[5:11]) or not live:
                raise AssertionError("S19 lost the original advisor attempt, session or issuer")
            if binding[0]!=binding[1]:
                try:
                    refreshed=actor.grant(study,[permission],observed_policy=binding[1])
                except urllib.error.HTTPError as exc:
                    try:
                        code=json.loads(exc.read(1024)).get("error")
                    except (ValueError,AttributeError):
                        code=None
                    public=("BINDING_STALE","FORBIDDEN","POLICY_CHANGED","INVALID_ARGUMENT","PAUSED",
                            "UNAUTHENTICATED","IDEMPOTENCY_CONFLICT","organization_command_rejected")
                    args.verified.append({"phase":"comparison-authority-refused","httpStatus":exc.code,
                                          "reason":code if code in public else "unknown"})
                    raise
                if refreshed["policyRevision"]!=binding[1]:
                    raise AssertionError("revalidating the advisor unexpectedly minted a new permission")
                args.verified.append({"phase":"existing-advisor-policy-revalidated","scope":study,"permission":permission,
                                      "policyRevision":binding[1],"receipt":refreshed})
        accepted=compare_and_transfer(args,origin,secret,actor,mcp,by_op,study,child,accepted_main,accepted_child,read,
            lambda op,target,arguments:variant_write("S20",op,target,arguments),confirm_advisor_read)
        args.verified.append({"phase":"independent-accepted-branch-results",**accepted})
        final_cost=read("resources.get",child)["data"]
        if sum(g["limit"]["money"]["minorUnits"] for g in final_cost["groups"] if g["limit"] and g["limit"]["money"])!=20000:
            raise AssertionError("experiment renewed or lost its original shared allocation")
        args.verified.append({"phase":"bounded-experiment-resumed","fundingReceipt":allocated["operationId"],
                              "workOrder":follow,"nativeRun":next_job["run"],"nativeAttempt":next_job["attempt"],
                              "workspaceTree":child_good["tree"],"resources":final_cost})
    return {"phase":"physical-scoped-advisor-experiment","seed":8017,"advisorSettlement":actor.settlement,
            "advisorCommands":actor.calls,"forkResponseFault":fault,"checkpoint":ref,"twoPhysicalBranches":race,"resumedAttempt":next_job["attempt"],
            "acceptedBranchResults":accepted}
