"""Installed H2 historical research and bounded parallel-branch experiment (seed 8017)."""
import base64
import hashlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request

from advisor_scenario import native_office_actor
from branch_barrier import overlap_and_pause
from execution_scenario import approve_bounded_command, output_artifact, producer_script, seed_topology
from experiment_results import build_result, compare_and_transfer, grade_result
from handoff_host import branch_expected,canonical,public_snapshot
from native_mcp import NoRedirect
from office_mcp_scenario import administrative_token,change_grant,owner_browser,owner_command,receive,request_id
from rendezvous import owner_rpc
from signed_scenario import instance_key


def amount(n):
    return {"money":{"currency":"XTS","minorUnits":n},"tokens":n,"wallTimeMs":None}


def exercise_experiment(args,origin,secret,session_id,mcp,database,witness,standard,specs):
    http=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    owner=administrative_token(origin,secret,http)
    identity=lambda selection:"t3."+hashlib.sha256(canonical(["opencode",selection])).hexdigest()
    selections=[identity(witness.selection),identity(witness.alternate_selection)]
    by_op={row["operation"]:row for row in specs}
    by_tool={row["mcpName"]:row for row in specs}
    def domain(kind,op,payload):
        return owner_rpc(args,origin,secret,kind,op,payload)
    def read(op,scope,point=None,arguments=None,page=None):
        query={"scope":scope,"readPoint":point or {"mode":"live"},"args":arguments or {}}
        if page:
            query["page"]=page
        return domain("Query",op,query)
    def members(region,point=None):
        if point is None:
            live=read("organization.get",region)["readPoint"]
            point={"mode":"at","branchId":region["branchId"],"commitSeq":live["commitSeq"]}
        def page_read(op,scope,at,page):
            return read(op,scope,at,{"includeInactive":True},page)
        return public_snapshot(page_read,region,point)
    def envelope(scope,arguments):
        return {"scope":scope,"requestId":request_id(),"expected":branch_expected(read,scope),"args":arguments}
    def write(op,scope,arguments):
        out=domain("Command",op,envelope(scope,arguments))
        if out.get("status") not in {"succeeded","accepted","running"}:
            raise AssertionError("canonical owner operation failed: "+op+" "+str((out.get("error") or {}).get("code")))
        return out
    class OwnerWriter:
        def call(self,tool,payload):
            return domain("Command",by_tool[tool]["operation"],payload)
    criteria={"items":[{"id":"separate","description":"Retain the verified two-client tally.",
               "verification":{"kind":"test","instruction":"Verify two independent clients after a Node restart."},"required":True}]}
    def draft(scope,title,who,description):
        return write("workOrder.create",scope,{"title":title,"description":witness.prompt+" "+description,
               "priority":"normal","assigneeId":who,"parentWorkOrderId":None,"criteria":{"kind":"draft","draft":criteria}})["resultRef"]["id"]
    fixture=json.loads(Path(__file__).with_name("organization.fixture.v1.json").read_bytes())
    opened=domain("Command","organization.create",{"requestId":request_id(),"expected":{"policyRevision":1},
           "args":{"name":fixture["organization"]["name"],"initialState":"paused","advisorDefinitionRef":{
               "id":"research-8017","digest":"sha256:"+hashlib.sha256(canonical(fixture["authorityProfiles"]["advisor"])).hexdigest()}}})
    scope=opened["resultRef"]["scope"]
    ids,nodes=seed_topology(fixture,scope,OwnerWriter(),lambda op:by_op[op]["mcpName"],read)
    args.verified.append({"phase":"research-fixture-native-owner",**nodes})
    cap=read("capabilities.get",scope)["data"]
    if any(model not in cap["allowedModelIds"] for model in selections):
        raise AssertionError("T3 did not advertise the two installed deterministic experiment selections")
    # Use a real registered standard OpenCode instance with its local model catalog.
    from rendezvous import public_rpc
    public_rpc(args,origin,secret,"projects.mutate",{"type":"project.update","commandId":request_id(),
            "projectId":standard["nativeProject"],"defaultModelSelection":{"instanceId":"opencode","model":witness.selection}})
    study={**scope,"rootId":ids["research"]}
    advisor_order=draft(scope,"Coordinate authorized research fork",ids["advisor"],"Only use the specifically issued Office permissions.")
    original=owner_command(origin,owner,http,{"op":"control.fund","scope":scope,"expected":branch_expected(read,scope),
           "requestId":request_id(),"amount":amount(100000),"tariff":{"inputTokenMinorUnits":1,"outputTokenMinorUnits":4},
           "authorizationRef":{"id":"seed-8017","digest":"sha256:"+hashlib.sha256(b"authorized 8017").hexdigest()}})
    wallet=write("budget.allocate",scope,{"sourceScope":scope,"targetScope":study,"sourceBudgetId":original["budgetId"],
           "sourceBudgetRevision":original["budgetRevision"],"targetExpected":branch_expected(read,study),"amount":amount(20000)})
    product_scope={**scope,"rootId":ids["product"]}
    product_work=draft(product_scope,"Advance the neighboring product module",ids["builder"],"Retain the obligation while research is replayed.")
    keeper_order=draft(product_scope,"Coordinate the independent product change",ids["keeper_product"],"Submit the authorized factual update.")
    keeper_self={**scope,"rootId":keeper_order,"extent":"self"}
    write("scope.pause",keeper_self,{"reason":"Start the product guardian only after the research checkpoint"})
    write("scope.pause",{**scope,"rootId":product_work,"extent":"self"},{"reason":"Keep the factual neighboring work pending"})
    def begin():
        return write("scope.resume",scope,{"reason":"Start the sole registered canonical advisor under the original research authorization"})
    with native_office_actor(args,origin,secret,database,witness,scope,"advisor",
           assignment={"scope":scope,"workOrderId":advisor_order,"start":begin}) as actor:
        primary=draft(study,"Investigate the shared tally",ids["researcher_a"],"Study the retained application and its frozen behavior.")
        source_local={**scope,"rootId":primary,"extent":"self"}
        write("scope.pause",source_local,{"reason":"Prepare the isolated immutable research input"})
        source_bytes=Path(__file__).with_name("shared-canvas.mjs").read_bytes()
        staged=owner_command(origin,owner,http,{"op":"control.stageInput","scope":study,"workOrderId":primary,
               "requestId":request_id(),"expected":branch_expected(read,study),"reviewInputPath":"app.mjs",
               "files":[{"path":"app.mjs","executable":False,"contentBase64":base64.b64encode(source_bytes).decode()}]})
        steps=[{"id":"independent-result","text":"Check the two-client application.","verify":"Use independent persisted identities after restart."}]
        authored=write("plan.set",study,{"workOrderId":primary,"basedOnPlanVersion":None,"steps":steps})
        key=request_id()
        defined=owner_command(origin,owner,http,{"op":"put","branch":scope["branchId"],"request":request_id(),
                     "expected":branch_expected(read,scope)["branchRevision"],"entity":{"key":key,"parent":instance_key(ids["research"]),
                     "kind":"instruction","text":"Retain both clients and their persisted identities when comparing the experiment.",
                     "links":[],"refs":[]}})
        current=read("organization.get",scope)
        point={"mode":"at","branchId":scope["branchId"],"commitSeq":current["readPoint"]["commitSeq"]}
        checkpoint=write("checkpoint.create",study,{"fromReadPoint":point,"label":"Seed 8017 research complete scope",
                              "continuation":"portable","closureRequired":True})
        ref={k:checkpoint["resultRef"][k] for k in ("id","digest")}
        source_data=members(study,point)
        before_neighbor=read("entity.get",product_scope,point,{"entityId":product_work})["data"]
        def begin_keeper():
            return write("scope.resume",keeper_self,{"reason":"Commit one factual change through the product guardian"})
        with native_office_actor(args,origin,secret,database,witness,product_scope,"coordinator",
                assignment={"scope":product_scope,"workOrderId":keeper_order,"start":begin_keeper}) as keeper:
            keeper.grant(product_scope,[by_op["workOrder.update"]["neededPermission"]])
            new_title="Product obligation advanced after the frozen research cut"
            updated=keeper.call("workOrder.update",envelope(product_scope,{"workOrderId":product_work,"title":new_title}))
            if updated["status"]!="succeeded" or updated["commitSeq"]<=point["commitSeq"]:
                raise AssertionError("the product guardian did not advance the neighboring live module")
        if (read("entity.get",product_scope,point,{"entityId":product_work})["data"]!=before_neighbor or
                read("entity.get",product_scope,arguments={"entityId":product_work})["data"]["entity"]["title"]!=new_title):
            raise AssertionError("the neighboring module did not diverge from its immutable historical projection")
        args.verified.append({"phase":"neighbor-advanced-after-research-cut","scenarioId":"E2E-02","stepId":"S03",
                              "surface":"mcp_native","coverage":"operation_and_assertions","keeper":keeper.settlement,"receipt":updated})
        history={"scope":study,"studyMember":ids["researcher_a"],"at":point["commitSeq"],"expectedNodes":source_data}
        before_replay=len(witness.request_digests)
        with owner_browser(args,origin,secret,historical=history) as view:
            replay=receive(view)["replay"]
            if view.wait(timeout=40) or not replay.get("completed") or len(witness.request_digests)!=before_replay:
                raise AssertionError("replaying the historical research cut produced side effects or failed factual UI checks")
        args.verified.append({"phase":"physical-fixed-research-replay","scenarioId":"E2E-02","stepId":"S05","surface":"office",
                              "coverage":"partial","physicalRequestDelta":len(witness.request_digests)-before_replay,"report":replay})
        source_by_id={row["id"]:row for row in source_data}
        strategy_origin=next(row["originId"] for row in source_data if row["kind"]=="instruction" and instance_key(row["id"])==key)
        policy=read("capabilities.get",study)["data"]["policyRevision"]
        observer_rights=sorted({by_op[k]["neededPermission"] for k in ("branches.list","organization.get","events.read","resources.get")})
        change_grant(origin,owner,http,session_id,study,policy,"control.grant",observer_rights)
        perms=sorted({by_op[k]["neededPermission"] for k in ("events.read","branch.fork","operation.get","budget.allocate","compare","organization.get","resources.get")})
        actor.grant(study,perms)
        query=lambda region,at=None,arguments=None:{"scope":region,"readPoint":at or {"mode":"live"},"args":arguments or {}}
        event_cut=actor.call("events.read",query(study,point))
        if event_cut["readPoint"]["commitSeq"]!=point["commitSeq"]:
            raise AssertionError("advisor historical read escaped the fixed research cut")
        args.verified.append({"phase":"advisor-reads-fixed-research-events","scenarioId":"E2E-02","stepId":"S06",
                              "surface":"mcp_native","coverage":"operation_and_assertions","readPoint":event_cut["readPoint"],
                              "observation":actor.calls[-1]})
        intent=envelope(study,{"checkpointRef":ref,"name":"experiment/model-b","initialState":"paused","continuation":"portable"})
        source_before=members(study)
        actor.call("branch.fork",intent,discard_result=True)
        known=actor.call("operation.get",query(study,arguments={"requestId":intent["requestId"]}))["data"]["receipt"]
        recovered=actor.call("branch.fork",intent)
        if known!=recovered or recovered["status"]!="succeeded":
            raise AssertionError("the advisor could not recover the same committed branch receipt")
        child=recovered["resultRef"]["scope"]
        branches=read("branches.list",study)["data"]["items"]
        if (sum(b["name"]=="experiment/model-b" for b in branches)!=1 or
                members(study)!=source_before):
            raise AssertionError("retry created another branch or mutated the source")
        if read("resources.get",child)["data"]["groups"]:
            raise AssertionError("the newly forked research scope inherited active funds")
        from office_mcp_scenario import assert_denied
        assert_denied(mcp,by_op["organization.get"]["mcpName"],query(child),"FORBIDDEN")
        inherited=members(child)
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
                              "sourceProjectionSha256":hashlib.sha256(canonical(source_before)).hexdigest(),
                              "inheritedFundingGroups":0,"sourceObserverDenied":True,"branchesForStableRequest":1})
        alternate=remap[primary]
        strategy=target_by_origin[strategy_origin]
        rights=sorted({by_op[k]["neededPermission"] for k in ("branch.configure","scope.resume","budget.allocate","compare","organization.get","operation.get","branches.list","resources.get")}|{"sobol:model:select:"+selections[1]})
        actor.grant(child,rights)
        configured=actor.call("branch.configure",envelope(child,{"targetBranchId":child["branchId"],"modelId":selections[1],
                                         "strategyRef":{"id":strategy["id"],"digest":"sha256:"+defined["digest"].removeprefix("sha256:")}}))
        allocated=actor.call("budget.allocate",envelope(study,{"sourceScope":study,"targetScope":child,
                  "sourceBudgetId":wallet["resultRef"]["id"],"sourceBudgetRevision":1,
                  "targetExpected":branch_expected(read,child),"amount":amount(20000)}))
        if configured["status"]!="succeeded" or allocated["status"]!="succeeded":
            raise AssertionError("native advisor did not retain both branch configuration and preauthorized allocation")
        # Parent research dashboard has no free allocation left. Its own native
        # source task receives an explicitly independent scoped authorization.
        owner_command(origin,owner,http,{"op":"control.fund","scope":{**study,"rootId":primary},"requestId":request_id(),
                "expected":branch_expected(read,study),"amount":amount(12000),"tariff":{"inputTokenMinorUnits":1,"outputTokenMinorUnits":4},
                "authorizationRef":{"id":"source-8017","digest":"sha256:"+hashlib.sha256(b"source research 8017").hexdigest()}})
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
            follow=draft(child,"Complete the interrupted research",None,"Publish the remaining pre-funded research in a fresh session.")
            write("plan.set",child,{"workOrderId":follow,"basedOnPlanVersion":None,"steps":steps})
            write("budget.allocate",child,{"sourceScope":child,"targetScope":{**child,"rootId":follow},
                "sourceBudgetId":target_fund,"sourceBudgetRevision":2,
                "targetExpected":branch_expected(read,child),"amount":amount(5000)})
            return write("scope.pause",child,{"reason":"Pause the experiment while both physical requests are present"})
        # Observe on independently authenticated Office and external MCP channels.
        child_policy=read("capabilities.get",child)["data"]["policyRevision"]
        change_grant(origin,owner,http,session_id,child,child_policy,"control.grant",observer_rights)
        for region,rights in ((study,perms),(child,rights)):
            actor.grant(region,rights)
        source_start=envelope(source_local,{"reason":"Start main research under its separate existing allowance"})
        alternate_start=envelope(child,{"reason":"Start the permitted alternate deterministic experiment"})
        def paused(out):
            selected=next(b for b in read("branches.list",child)["data"]["items"] if b["id"]==child["branchId"])
            external=mcp.call(by_op["branches.list"]["mcpName"],query(child))
            second=next(b for b in external["data"]["items"] if b["id"]==child["branchId"])
            return selected["executionState"]==second["executionState"]=="paused" and external["readPoint"]["commitSeq"]>=out["commitSeq"]
        source_plan=read("plan.get",study,arguments={"workOrderId":primary})["data"]
        handler,build_calls=producer_script(source_plan)
        main_approvals=[]
        def approve_main(row):
            if build_calls and not main_approvals:
                approve_bounded_command(args,origin,secret,row,"mkdir -p results && cp app.mjs results/app.mjs",main_approvals)
        race=overlap_and_pause(witness,database,primary,alternate,
              lambda:domain("Command","scope.resume",source_start),lambda:actor.call("scope.resume",alternate_start),
              prepare_obligation_and_pause,paused,handler,approve_main)
        args.verified.append(race)
        if len(build_calls)!=2 or "outcomeSha256" not in build_calls[-1] or not follow:
            raise AssertionError("main build or the funded child obligation was not observed across the pause")
        main_job=race["sourceSettlement"]
        main_artifact=output_artifact(args,database,primary,study,main_job["thread"],read,source_bytes,repair=True,marker="branch-a")
        # Preserve the observed old order and its late response. Only the new,
        # independently funded obligation may enter the worker after reopening.
        write("scope.pause",{**child,"rootId":alternate,"extent":"self"},{"reason":"Fence the old interrupted native attempt"})
        child_good=owner_command(origin,owner,http,{"op":"control.stageInput","scope":child,"workOrderId":follow,
            "requestId":request_id(),"expected":branch_expected(read,child),"reviewInputPath":"app.mjs",
            "files":[{"path":"app.mjs","executable":False,"contentBase64":base64.b64encode(source_bytes).decode()}]})
        child_plan=read("plan.get",child,arguments={"workOrderId":follow})["data"]
        next_job,child_artifact=build_result(args,origin,secret,database,witness,child,follow,child_plan,
            lambda:write("scope.resume",child,{"reason":"Complete the pre-funded pending research with its remaining amount"}),
            read,source_bytes,"b")
        if next_job["thread"] in (race["source"]["thread"],race["child"]["thread"]) or next_job["model"]!=witness.alternate_selection:
            raise AssertionError("continued experiment reused an old session or the wrong model")
        # The review module is outside the forked research subtree. Provision the
        # experiment's own reviewer from the fixture definition under its remapped root.
        definition=next(e for e in fixture["organization"]["nodes"] if e["alias"]=="reviewer_b")
        root=target_by_origin[source_by_id[ids["research"]]["originId"]]["id"]
        assigned=write("structure.change",child,{"action":"create_matryoshka","parentId":root,"name":"reviewer_b",
            "definitionRef":{"id":"qualification-reviewer_b","digest":"sha256:"+hashlib.sha256(canonical(definition)).hexdigest()}})
        branch_reviewer=assigned["resultRef"]["id"]
        accepted_main=grade_result(args,origin,secret,owner,http,database,witness,scope,primary,ids["reviewer_a"],"a",
            source_bytes,criteria,staged,source_plan,main_job,main_artifact,read,write)
        accepted_child=grade_result(args,origin,secret,owner,http,database,witness,child,follow,branch_reviewer,"b",
            source_bytes,criteria,child_good,child_plan,next_job,child_artifact,read,write)
        accepted=compare_and_transfer(args,origin,secret,actor,mcp,by_op,study,child,accepted_main,accepted_child,read,write)
        args.verified.append({"phase":"independent-accepted-branch-results",**accepted})
        final_cost=read("resources.get",child)["data"]
        if sum(g["limit"]["money"]["minorUnits"] for g in final_cost["groups"] if g["limit"] and g["limit"]["money"])!=20000:
            raise AssertionError("experiment renewed or lost its original shared allocation")
        args.verified.append({"phase":"bounded-experiment-resumed","fundingReceipt":allocated["operationId"],
                              "workOrder":follow,"nativeRun":next_job["run"],"nativeAttempt":next_job["attempt"],
                              "workspaceTree":child_good["tree"],"resources":final_cost})
    return {"phase":"physical-scoped-advisor-experiment","seed":8017,"advisorSettlement":actor.settlement,
            "advisorCommands":actor.calls,"checkpoint":ref,"twoPhysicalBranches":race,"resumedAttempt":next_job["attempt"],
            "acceptedBranchResults":accepted}
