#!/usr/bin/env python3
"""Generate synthetic fixture data for proposed contracts, never production facts."""
import base64
import copy
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
catalog=json.loads((ROOT/"mcp-tool-catalog.v1.json").read_text())
OPS={o["operation"]:o for o in catalog["operations"]}
SCHEMA=json.loads((ROOT/"sobol-office-mcp-v1.schema.json").read_text())
S={"organizationId":"org-demo","branchId":"branch-main","rootId":None,"extent":"subtree"}
ALT={**S,"branchId":"branch-alt"}
P={"mode":"at","branchId":"branch-main","commitSeq":100}
RP={"branchId":"branch-main","commitSeq":100,"branchRevision":20}
E={"branchRevision":20,"policyRevision":2,"activationGeneration":0}
D="sha256:"+"a"*64
DIG="sha256:"+"b"*64
IR={"id":"artifact-demo","digest":D}
CR={"id":"criteria-demo","digest":DIG,"revision":2}
CP={"id":"checkpoint-demo","digest":D}
U="00000000-0000-4000-8000-000000000001"
U2="00000000-0000-4000-8000-000000000002"
TM="2026-11-30T11:00:00Z"
coverage={"stateCoverage":"complete","nativeCoverage":"partial","history":{"available":True,"firstCommitSeq":1,"lastCommitSeq":100,
          "timeMapping":"partial","ordinalOnlyThroughCommitSeq":40},"gaps":[{"layer":"timestamps","reason":"Legacy events had no source timestamps.",
          "sinceCommitSeq":1,"untilCommitSeq":40}]}
metrics={"spent":None,"reserved":None,"tokens":None,"elapsedMs":None,"coverage":"unavailable","measuredThroughCommitSeq":100}
unknown_context={"workloadRef":None,"criteriaRef":None,"modelRef":None,"runtimeRef":None,"strategyRef":None,"coverage":"unavailable"}
known_context={"workloadRef":{"id":"workload-fixture-v1","digest":D},"criteriaRef":CR,
               "modelRef":{"id":"model-effective-config-v1","digest":D},"runtimeRef":{"id":"runtime-build-config-v1","digest":D},
               "strategyRef":{"id":"strategy-v1","digest":D},"coverage":"complete"}
audit={"actorRef":"principal-owner","channel":"office","causationRequestId":U,"operation":"scope.pause",
       "expected":E,"actual":E,"recordedAt":TM}
entity={"id":"matryoshka-guardian","originId":"origin-guardian","kind":"matryoshka","parentId":"matryoshka-advisor",
        "role":"guardian","title":"Хранитель разработки","executionState":"blocked","stateEvidenceRef":IR,
        "modelId":None,"runtimeId":None,"nativeSessionId":None,"activeWorkOrderId":"order-demo"}
work={"id":"order-demo","originId":"origin-order","title":"Проверить результат","assigneeId":"matryoshka-guardian","parentWorkOrderId":None,
      "status":"blocked","priority":"normal","criteriaRef":CR,"planRef":None,"resultRefs":[IR],"acceptanceState":"requested"}
checkpoint={"id":"checkpoint-demo","digest":D,"scope":S,"readPoint":RP,"createdAt":TM,"continuations":["portable"],"completeness":"partial",
            "closure":{"domain":"complete","runtime":"partial","context":"partial","workspace":"complete","assets":"complete","externalEffects":"unresolved"},
            "blockingReasons":["Uncertain native effect requires reconciliation."]}
branch={"id":"branch-alt","name":"Alternative","organizationId":"org-demo","parentBranchId":"branch-main","sourceCheckpoint":CP,
        "sourceReadPoint":RP,"executionState":"paused","activationGeneration":0,"continuation":"portable","policyRevision":2}
acceptance={"id":"acceptance-demo","reviewWorkOrderId":"review-demo","producerWorkOrderId":"order-demo","artifactRef":IR,
            "criteriaRef":CR,"evidenceRef":{"id":"evidence-demo","digest":D},"decision":"accepted","mode":"independent",
            "reviewerIdentityRef":"principal-reviewer","independence":"verified","recordedAt":TM,"validForReadPoint":True}
artifact={"id":"artifact-demo","digest":D,"name":"result.json","mediaType":"application/json","sizeBytes":512,
          "producerWorkOrderId":"order-demo","createdAt":TM,"acceptanceIds":["acceptance-demo"],"availability":"available","linkRef":"evidence-gateway-ref"}
amount={"money":{"minorUnits":10000,"currency":"RUB"},"tokens":50000,"wallTimeMs":300000}
query_args={
 "capabilities.get":{}, "organization.get":{}, "entity.get":{"entityId":entity["id"]}, "workOrders.list":{},
 "plan.get":{"workOrderId":"order-demo"}, "dependencies.list":{}, "resources.get":{}, "attention.list":{},
 "events.read":{"afterCommitSeq":90}, "checkpoints.list":{}, "branches.list":{},
 "compare":{"left":{"scope":S,"readPoint":P},"right":{"scope":ALT,"readPoint":{**P,"branchId":"branch-alt","commitSeq":99}},
            "dimensions":["structure","state","results","cost","performance"]},
 "acceptance.get":{"acceptanceId":"acceptance-demo"},"artifact.get":{"artifactRef":IR},"operation.get":{"requestId":U}
}
criteria={"kind":"ref","ref":CR}
draft={"kind":"draft","draft":{"items":[{"id":"criterion-1","description":"Главный экран показывает блокер.",
        "verification":{"kind":"browser","instruction":"Открыть Live и проверить панель внимания."},"required":True}]}}
mutation_args={
 "workOrder.create":{"title":"Новый продукт","description":"Собрать результат по критериям.","criteria":draft,"assigneeId":"matryoshka-guardian","priority":"normal","parentWorkOrderId":None},
 "workOrder.update":{"workOrderId":"order-demo","criteria":criteria,"priority":"high"},
 "workOrder.assign":{"workOrderId":"order-demo","assigneeId":"matryoshka-guardian"},
 "workOrder.delegate":{"parentWorkOrderId":"order-demo","assigneeId":"matryoshka-worker","title":"Дочерняя работа","description":"Проверить конкретный результат.",
                       "criteriaRef":CR,"bounds":{"targetScope":{**S,"rootId":"matryoshka-worker"},"budget":amount,"allowedActionClasses":["read","produce"]}},
 "plan.set":{"workOrderId":"order-demo","basedOnPlanVersion":None,"steps":[{"id":"step-1","text":"Исправить экран","verify":"Проверить браузером"}]},
 "structure.change":{"action":"move","entityId":"matryoshka-worker","newParentId":"matryoshka-guardian"},
 "dependency.change":{"action":"add","fromId":"order-demo","toId":"order-input","relation":"depends_on","sourceBranchId":None},
 "scope.pause":{"reason":"Сверить неизвестный эффект."},"scope.resume":{"reason":"Сверка подтверждена."},
 "checkpoint.create":{"fromReadPoint":P,"continuation":"portable","closureRequired":True,"label":"Перед альтернативой"},
 "branch.fork":{"checkpointRef":CP,"name":"Альтернатива","continuation":"portable","initialState":"paused"},
 "branch.configure":{"targetBranchId":"branch-alt","modelId":"model-allowed","strategyRef":{"id":"strategy-v2","digest":D}},
 "budget.allocate":{"sourceScope":S,"sourceBudgetId":"budget-parent","sourceBudgetRevision":7,"targetScope":ALT,
                    "targetExpected":{**E,"branchRevision":0},"amount":amount},
 "budget.adjust":{"sourceScope":S,"sourceBudgetId":"budget-parent","sourceBudgetRevision":7,"targetScope":ALT,
                  "targetExpected":{**E,"branchRevision":0},"targetBudgetId":"budget-child","targetBudgetRevision":1,"newLimit":amount},
 "state.export":{"checkpointRef":CP,"format":"sobol.portable.v1","includeAssetClosure":True},
 "state.restore":{"manifestRef":{"id":"manifest-demo","digest":D},"expectedManifestDigest":D,"name":"Восстановленная ветвь","initialState":"paused"},
 "result.transfer":{"source":{"scope":ALT,"readPoint":{**P,"branchId":"branch-alt"}},"artifactRef":IR,"acceptanceRef":{"id":"acceptance-demo","digest":D},
                    "criteriaRef":CR,"targetParentId":"order-demo"},
 "acceptance.request":{"producerWorkOrderId":"order-demo","artifactRef":IR,"criteriaRef":CR},
 "acceptance.record":{"reviewWorkOrderId":"review-demo","producerWorkOrderId":"order-demo","artifactRef":IR,"criteriaRef":CR,
                      "signedEvidenceRef":{"id":"signed-evidence","digest":D},"verdict":"accepted"},
 "decision.record":{"decisionRequestId":"decision-request-demo","decision":"approved","rationale":"Подтверждённый вариант соответствует поручению.",
                    "evidenceRefs":[IR],"deferUntil":None},
 "organization.create":{"name":"Тестовая организация","advisorDefinitionRef":{"id":"advisor-definition-v1","digest":D},"initialState":"paused"}
}
requests=[]
for index,(op,meta) in enumerate(OPS.items()):
    data={"scope":copy.deepcopy(ALT if op=="branch.configure" else S),"args":copy.deepcopy(query_args.get(op,mutation_args.get(op)))}
    if meta["kind"]=="query":
        data["readPoint"]=copy.deepcopy(P)
        if meta["maximumPageSize"]:data["page"]={"limit":50}
    else:
        data["requestId"]=f"00000000-0000-4000-8000-{index+1:012d}"
        data["expected"]=copy.deepcopy(E)
        if op=="organization.create":
            del data["scope"]
            data["expected"]={"policyRevision":2}
    requests.append({"name":op,"payload":{"operation":op,"input":data}})
base={c["name"]:c["payload"] for c in requests}
def extra(name,op,data):
    p=copy.deepcopy(base[op]);p["input"].update(data);requests.append({"name":name,"payload":p})
extra("time-selector","organization.get",{"readPoint":{"mode":"time","branchId":"branch-main","recordedAt":TM,"resolution":"at_or_before"}})
extra("live-selector","organization.get",{"readPoint":{"mode":"live"}})
extra("operation-id-lookup","operation.get",{"args":{"operationId":U2}})
for action,args in [
 ("create_module",{"action":"create_module","parentId":"matryoshka-advisor","name":"Проверка","guardianId":"matryoshka-guardian"}),
 ("create_matryoshka",{"action":"create_matryoshka","parentId":"matryoshka-guardian","name":"Исполнитель","definitionRef":IR}),
 ("set_guardian",{"action":"set_guardian","moduleRootId":"matryoshka-guardian","guardianId":"matryoshka-worker"}),
 ("assign_role",{"action":"assign_role","entityId":"matryoshka-worker","role":"guardian"}),
 ("deactivate",{"action":"deactivate","entityId":"matryoshka-worker","reason":"Работа завершена."})]:
    extra("structure-"+action,"structure.change",{"args":args})
extra("criteria-reference-create","workOrder.create",{"args":{**mutation_args["workOrder.create"],"criteria":criteria}})
extra("criteria-draft-update","workOrder.update",{"args":{"workOrderId":"order-demo","criteria":draft}})
extra("decision-deferred","decision.record",{"args":{**mutation_args["decision.record"],"decision":"deferred","deferUntil":"2026-12-01T09:00:00Z"}})

def event(seq,legacy=False):
    return {"id":f"event-{seq}","commitSeq":seq,"branchId":"branch-main","branchRevision":20,"transactionId":f"00000000-0000-4000-8000-{seq:012d}",
            "transactionIndex":0,"transactionCount":1,"type":"native.observed" if legacy else "entity.changed","subjectId":"matryoshka-guardian",
            "recordedAt":None if legacy else TM,"sourceOccurredAt":None,"causationRequestId":None if legacy else U,
            "observation":"legacy_import" if legacy else "domain","changedRefs":[],"payloadRef":None,
            "audit":{**audit,"actorRef":None,"channel":"legacy_unknown","causationRequestId":None,"operation":None,
                     "expected":None,"actual":None,"recordedAt":None} if legacy else audit}
events=[event(95,True),event(99)]
receipt={"schemaVersion":"sobol.office-mcp.v1","operationId":U2,"requestId":U,"intentDigest":D,"status":"succeeded","commitSeq":101,
         "branchRevision":21,"resultRef":{"kind":"scope","id":"scope-demo","scope":S,"commitSeq":101,"branchRevision":21,"digest":None},
         "error":None,"nextAction":None,"audit":audit,"phase":None}
query_data={
 "capabilities.get":{"schemaVersion":"sobol.office-mcp.v1","availableOperations":list(OPS),"disabledOperations":[],"allowedModelIds":["model-allowed"],
                     "nativeFork":"unavailable","serverEpoch":U2,"bindingEpoch":1,"grantEpoch":2,"policyRevision":2,"responseBudgetBytes":65536},
 "organization.get":{"organizationId":"org-demo","advisorId":"matryoshka-advisor","entities":[entity],"summary":{"active":0,"blocked":1,"inactive":0,"unavailable":0}},
 "entity.get":{"entity":entity,"workOrder":work,"metrics":metrics,"links":[{"kind":"t3_session","ref":"native-session-ref","label":"Нативная сессия"}],"checkpointRefs":[CP]},
 "workOrders.list":{"items":[work]},"plan.get":{"workOrderId":"order-demo","planRef":None,"planVersion":None,"steps":[]},
 "dependencies.list":{"items":[{"id":"dep-1","fromId":"order-demo","toId":"order-input","relation":"depends_on","external":False,"sourceBranchId":None,"state":"pending"}]},
 "resources.get":{"total":metrics,"groups":[{"subjectId":"matryoshka-guardian","metrics":metrics,"limit":amount}]},
 "attention.list":{"items":[{"id":"attention-1","subjectId":"order-demo","kind":"blocker","severity":"warning","title":"Требуется сверка эффекта",
                            "reason":"Исход инструмента неизвестен.","observedAt":TM,"evidenceRefs":[IR],"suggestedOperation":None}]},
 "events.read":{"events":events,"headCommitSeq":103,"deliveredThroughCommitSeq":100},
 "checkpoints.list":{"items":[checkpoint]},"branches.list":{"items":[branch]},
 "compare":{"leftReadPoint":RP,"rightReadPoint":{**RP,"branchId":"branch-alt","commitSeq":99},
            "items":[{"originId":"origin-worker","leftId":"worker-main","rightId":"worker-alt","change":"changed","dimensions":["state"]}],
            "commonAncestorReadPoint":{**RP,"commitSeq":80},"commonAncestorMetrics":{**metrics,"measuredThroughCommitSeq":80},
            "leftMetrics":metrics,"rightMetrics":{**metrics,"measuredThroughCommitSeq":99},
            "leftIncrementalMetrics":metrics,"rightIncrementalMetrics":{**metrics,"measuredThroughCommitSeq":99},
            "leftContext":unknown_context,"rightContext":unknown_context,
            "comparability":{"status":"unknown","reasons":[{"dimension":"provenance","relation":"unknown",
                "detail":"Legacy source did not preserve immutable workload/model/runtime manifests.","evidenceRefs":[]}]}},
 "acceptance.get":{"decision":acceptance},"artifact.get":{"artifact":artifact},
 "operation.get":{"receipt":{**receipt,"commitSeq":100,"branchRevision":20,"resultRef":{**receipt["resultRef"],"commitSeq":100,"branchRevision":20}}}
}
responses=[]
for op,meta in OPS.items():
    if meta["kind"]=="query":
        output={"readPoint":RP,"coverage":coverage,"data":query_data[op]}
        if meta["maximumPageSize"]:output["page"]={"nextCursor":None,"hasMore":False,"returned":len(query_data[op].get("items",query_data[op].get("entities",query_data[op].get("events",[0]))))}
    else:
        outdef=SCHEMA["$defs"]["Output_"+op.replace(".","_")]
        kind=outdef["allOf"][1]["properties"]["resultRef"]["anyOf"][0]["properties"]["kind"]["const"]
        output={**receipt,"requestId":base[op]["input"]["requestId"],"resultRef":{**receipt["resultRef"],"kind":kind},
                "audit":{**audit,"operation":op,"causationRequestId":base[op]["input"]["requestId"],"expected":base[op]["input"]["expected"]}}
        if op=="organization.create":
            output["resultRef"]={**output["resultRef"],"id":"org-new","scope":{**S,"organizationId":"org-new","branchId":"branch-new"}}
        if op=="scope.resume":output["phase"]="running"
    responses.append({"name":op,"payload":{"operation":op,"output":copy.deepcopy(output)}})
error={"code":"HISTORY_TIME_UNAVAILABLE","detail":"У старого интервала нет достоверных времён записи.","retryable":False,"current":None,"evidenceRef":None}
responses.append({"name":"time-unavailable","payload":{"operation":"organization.get","output":{"schemaVersion":"sobol.office-mcp.v1","error":error,"nextAction":None}}})
unknown={**receipt,"status":"unknown","resultRef":None,"error":{**error,"code":"OUTCOME_UNKNOWN","detail":"Ответ потерян; выполните сверку."},
         "nextAction":{"kind":"reconcile","detail":"Проверить эффект по исходному operationId.","operationId":U2,"retryAfterMs":None}}
responses.append({"name":"unknown-outcome","payload":{"operation":"scope.pause","output":unknown}})
equivalent=copy.deepcopy(next(c["payload"] for c in responses if c["name"]=="compare"))
equivalent["output"]["data"].update({"leftContext":copy.deepcopy(known_context),"rightContext":copy.deepcopy(known_context),
                                    "comparability":{"status":"equivalent","reasons":[]}})
responses.append({"name":"compare-equivalent-context-with-unavailable-metrics","payload":equivalent})
stream={"schemaVersion":"sobol.office-mcp.v1","coverage":coverage,"kind":"events","serverEpoch":U2,"bindingEpoch":1,"grantEpoch":2,"scope":S,"readPoint":RP,"events":events,
        "deliveredThroughCommitSeq":100,"cursor":"opaque-bound-cursor"}
streams=[{"name":"filtered-commit-gaps","payload":stream},{"name":"empty-filtered-watermark","payload":{**stream,"events":[]}},
         {"name":"resnapshot","payload":{"schemaVersion":"sobol.office-mcp.v1","coverage":coverage,"kind":"resnapshot_required","serverEpoch":U2,"reason":"policy_changed","headCommitSeq":110}},
         {"name":"heartbeat","payload":{"schemaVersion":"sobol.office-mcp.v1","coverage":coverage,"kind":"heartbeat","serverEpoch":U2,"bindingEpoch":1,"grantEpoch":2,"headCommitSeq":110}}]
neg=[]
def change(payload,path,value):
    p=copy.deepcopy(payload);target=p
    for key in path[:-1]:target=target[key]
    target[path[-1]]=value
    return p
def bad(name,target,payload,code="SCHEMA_INVALID"):
    neg.append({"name":name,"target":target,"payload":payload,"expectedCode":code})
for name,path,val in [
 ("actor-in-input",["input","actor"],{"principalId":"admin"}),
 ("actor-in-args",["input","args","principalId"],"admin"),
 ("grants-in-args",["input","args","grants"],["all"]),
 ("sql-in-args",["input","args","sql"],"UPDATE forbidden"),
 ("runtime-session-in-args",["input","args","runtimeSession"],"spoof"),
 ("invalid-request-id",["input","requestId"],"not-a-uuid"),
 ("missing-root-for-self",["input","scope","extent"],"self")]:
    bad(name,"request",change(base["scope.pause"],path,val))
bad("ordinary-page-too-large","request",change(base["organization.get"],["input","page","limit"],201))
bad("events-page-too-large","request",change(base["events.read"],["input","page","limit"],501))
bad("point-scope-mismatch","request",change(base["entity.get"],["input","readPoint","branchId"],"wrong"),"READ_POINT_MISMATCH")
bad("compare-unpinned-side","request",change(base["compare"],["input","args","right","readPoint"],{"mode":"live"}))
bad("compare-envelope-mismatch","request",change(base["compare"],["input","readPoint","commitSeq"],101),"READ_POINT_MISMATCH")
bad("checkpoint-wrong-branch","request",change(base["checkpoint.create"],["input","args","fromReadPoint","branchId"],"wrong"),"READ_POINT_MISMATCH")
bad("fork-activates","request",change(base["branch.fork"],["input","args","initialState"],"running"))
bad("fork-has-extra-authority","request",change(base["branch.fork"],["input","args","copyGrants"],True))
bad("configure-outside-scope","request",change(base["branch.configure"],["input","args","targetBranchId"],"branch-other"),"SCOPE_MISMATCH")
bad("budget-float","request",change(base["budget.allocate"],["input","args","amount","money","minorUnits"],0.5),"INVALID_ARGUMENT")
bad("budget-source-scope-mismatch","request",change(base["budget.allocate"],["input","args","sourceScope","branchId"],"branch-alt"),"SCOPE_MISMATCH")
bad("budget-all-unknown","request",change(base["budget.allocate"],["input","args","amount"],{"money":None,"tokens":None,"wallTimeMs":None}))
bad("restore-hash-mismatch","request",change(base["state.restore"],["input","args","expectedManifestDigest"],DIG),"MANIFEST_INVALID")
bad("transfer-same-branch","request",change(base["result.transfer"],["input","args","source"],{"scope":S,"readPoint":P}),"INVALID_ARGUMENT")
bad("spoof-reviewer","request",change(base["acceptance.record"],["input","args","reviewerIdentity"],"principal-owner"))
bad("criteria-ref-and-draft","request",change(base["workOrder.create"],["input","args","criteria"],{**criteria,"draft":draft["draft"]}))
bad("arbitrary-structure-put","request",change(base["structure.change"],["input","args"],{"action":"put","entity":{"kind":"authority","state":"granted"}}))
bad("decision-grants-authority","request",change(base["decision.record"],["input","args","grant"],"all"))
bad("decision-deferred-without-date","request",change(base["decision.record"],["input","args","decision"],"deferred"))
bad("operation-two-identifiers","request",change(base["operation.get"],["input","args","operationId"],U2))
bad("bootstrap-extra-scope","request",change(base["organization.create"],["input","scope"],S))
bad("bootstrap-spoofed-owner","request",change(base["organization.create"],["input","args","ownerPrincipalId"],"owner"))
outbase={c["name"]:c["payload"] for c in responses}
bad("artifact-raw-bytes","response",change(outbase["artifact.get"],["output","data","artifact","bytes"],"untrusted-content"))
bad("native-observed-is-not-complete","response",change(outbase["organization.get"],["output","coverage","nativeCoverage"],"observed"))
bad("unavailable-metric-fake-zero","response",change(outbase["resources.get"],["output","data","total","tokens"],0),"INVALID_ARGUMENT")
bad("compare-unknown-context-claimed-equivalent","response",change(outbase["compare"],["output","data","comparability","status"],"equivalent"),"INVALID_ARGUMENT")
bad("compare-different-model-claimed-equivalent","response",change(equivalent,["output","data","rightContext","modelRef","digest"],DIG),"INVALID_ARGUMENT")
missing_context=copy.deepcopy(outbase["compare"]);del missing_context["output"]["data"]["leftContext"]
bad("compare-missing-provenance","response",missing_context)
bad("incomplete-projected-transaction","stream",change(stream,["events",0,"transactionCount"],2),"INVALID_ARGUMENT")
bad("watermark-behind-event","stream",change(stream,["deliveredThroughCommitSeq"],90),"INVALID_ARGUMENT")
bad("watermark-after-snapshot","stream",change(stream,["deliveredThroughCommitSeq"],101),"READ_POINT_MISMATCH")
bad("stream-foreign-event","stream",change(stream,["events",0,"branchId"],"branch-foreign"),"SCOPE_MISMATCH")
bad("stream-foreign-point","stream",change(stream,["readPoint","branchId"],"branch-foreign"),"READ_POINT_MISMATCH")
interleaved=[{**events[0],"transactionCount":2},events[1],{**events[0],"transactionIndex":1,"transactionCount":2}]
bad("stream-interleaved-transaction","stream",change(stream,["events"],interleaved),"INVALID_ARGUMENT")
bad("stream-reused-transaction-id","stream",change(stream,["events",1,"transactionId"],events[0]["transactionId"]),"INVALID_ARGUMENT")
bad("receipt-local-received","response",change(outbase["scope.pause"],["output","status"],"received"))
bad("receipt-success-with-error","response",change(outbase["scope.pause"],["output","error"],error))
big=copy.deepcopy(outbase["organization.get"])
big["output"]["data"]["entities"]=[{**entity,"id":f"matryoshka-{i}","title":"Д"*160} for i in range(200)]
bad("response-over-64-kib","response",big,"PAYLOAD_TOO_LARGE")
resources=[]
modern_meta={"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{},
             "io.modelcontextprotocol/clientInfo":{"name":"sobol-contract-fixture","version":"1"}}
server_meta={"io.modelcontextprotocol/serverInfo":{"name":"sobol-native-fixture","version":"1"}}
for kind,subject in [("state",None),("entity",entity["id"]),("attention",None),("operation",U2),("checkpoint","checkpoint-demo"),("acceptance","acceptance-demo"),("artifact","artifact-demo")]:
    desc={"kind":kind,"scope":S,"readPoint":{"mode":"live"},"subjectId":subject}
    descriptor=base64.urlsafe_b64encode(json.dumps(desc,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).decode().rstrip("=")
    uri=f"sobol://v1/{kind}/{descriptor}"
    family_op={"state":"organization.get","entity":"entity.get","attention":"attention.list","operation":"operation.get",
               "checkpoint":"checkpoints.list","acceptance":"acceptance.get","artifact":"artifact.get"}[kind]
    snapshot=copy.deepcopy(outbase[family_op]["output"])
    if kind=="checkpoint":snapshot={"readPoint":RP,"coverage":coverage,"data":{"checkpoint":checkpoint}}
    resource_payload={"descriptor":desc,"kind":kind,"snapshot":snapshot}
    read_result={"contents":[{"uri":uri,"mimeType":"application/json","text":json.dumps(resource_payload,ensure_ascii=False,separators=(",",":"))}]}
    resources.append({"name":kind,"descriptor":desc,"uri":uri,"readInput":{"uri":uri},"legacySubscribeInput":{"uri":uri},
                      "modernListenInput":{"_meta":modern_meta,"notifications":{"resourceSubscriptions":[uri]}},
                      "legacyReadInput":{"uri":uri,"_meta":{"progressToken":17}},"legacyReadResult":read_result,
                      "modernReadInput":{"uri":uri,"_meta":modern_meta},
                      "modernReadResult":{**read_result,"_meta":server_meta,"resultType":"complete","ttlMs":0,"cacheScope":"private"},
                      "readResult":read_result,"decodedPayload":resource_payload})
bad("resource-extra-principal","resource",{"uri":resources[0]["uri"],"principalId":"owner"})
bad("resource-family-mismatch","resource",{"uri":resources[0]["uri"].replace("/state/","/entity/")},"INVALID_ARGUMENT")
def resource_uri(desc):
    token=base64.urlsafe_b64encode(json.dumps(desc,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).decode().rstrip("=")
    return f"sobol://v1/{desc['kind']}/{token}"
bad_descriptor={**resources[0]["descriptor"],"actor":"admin"}
bad("resource-encoded-actor","resource",{"uri":resource_uri(bad_descriptor)})
bad_descriptor={**resources[0]["descriptor"],"readPoint":{"mode":"at","branchId":"branch-other","commitSeq":100}}
bad("resource-point-scope-mismatch","resource",{"uri":resource_uri(bad_descriptor)},"READ_POINT_MISMATCH")
historical={**resources[0]["descriptor"],"readPoint":P}
bad("resource-subscribe-historical","resourceSubscribe",{"uri":resource_uri(historical)},"INVALID_ARGUMENT")
wire_cases=[
 {"name":"modern-ack-string-id","schema":"ModernSubscriptionsAcknowledged","payload":{"_meta":{"io.modelcontextprotocol/subscriptionId":"request-17"},"notifications":{"resourceSubscriptions":[resources[0]["uri"]]}}},
 {"name":"modern-ack-integer-id-no-honored-resources","schema":"ModernSubscriptionsAcknowledged","payload":{"_meta":{"io.modelcontextprotocol/subscriptionId":17},"notifications":{}}},
 {"name":"modern-updated-integer-id","schema":"ModernResourceUpdatedNotification","payload":{"uri":resources[0]["uri"],"_meta":{"io.modelcontextprotocol/subscriptionId":17}}},
 {"name":"modern-complete-server-info","schema":"ModernSubscriptionsComplete","payload":{"_meta":{**server_meta,"io.modelcontextprotocol/subscriptionId":17},"resultType":"complete"}},
 {"name":"legacy-subscribe-native-meta","schema":"LegacyResourceSubscribeInput","payload":{"uri":resources[0]["uri"],"_meta":{"progressToken":"p-1","example/extension":{"enabled":True}}}},
 {"name":"legacy-notification-native-meta","schema":"LegacyResourceUpdatedNotification","payload":{"uri":resources[0]["uri"],"_meta":{"example/extension":"non-authoritative"}}}
]
wire_cases.append({"name":"modern-native-extension-finite-numbers-unicode-keys","schema":"ModernResourceReadInput",
                   "payload":{"uri":resources[0]["uri"],"_meta":{**modern_meta,"example.net/test":{"weight":0.25,"метка":"данные"}}}})
bad("modern-subscribe-missing-native-meta","wire",{"schema":"ModernSubscriptionsListenInput","value":{"notifications":{"resourceSubscriptions":[resources[0]["uri"]]}}})
bad("modern-read-missing-native-meta","wire",{"schema":"ModernResourceReadInput","value":{"uri":resources[0]["uri"]}})
bad("modern-read-wrong-protocol-version","wire",{"schema":"ModernResourceReadInput","value":{"uri":resources[0]["uri"],"_meta":{**modern_meta,"io.modelcontextprotocol/protocolVersion":"2025-06-18"}}})
bad("modern-read-missing-client-capabilities","wire",{"schema":"ModernResourceReadInput","value":{"uri":resources[0]["uri"],"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28"}}})
bad("modern-read-result-missing-cache-fields","wire",{"schema":"ModernResourceReadResult","value":resources[0]["readResult"]})
bad("modern-read-result-public-cache","wire",{"schema":"ModernResourceReadResult","value":{**resources[0]["modernReadResult"],"cacheScope":"public"}})
bad("modern-completion-missing-server-info","wire",{"schema":"ModernSubscriptionsComplete","value":{"_meta":{"io.modelcontextprotocol/subscriptionId":17},"resultType":"complete"}})
bad("modern-subscription-fractional-id","wire",{"schema":"ModernSubscriptionsComplete","value":{"_meta":{**server_meta,"io.modelcontextprotocol/subscriptionId":1.5},"resultType":"complete"}})
bad("modern-read-interaction-not-in-sobol-profile","wire",{"schema":"ModernResourceReadInput","value":{**resources[0]["modernReadInput"],"requestState":"continuation"}})
for filename,data in [("requests.valid.json",requests),("responses.valid.json",responses),("negative.json",neg),
                      ("streams.valid.json",streams),("resources.valid.json",resources),("native-wire.valid.json",wire_cases)]:
    (ROOT/"fixtures"/filename).write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
print(json.dumps({"requests":len(requests),"responses":len(responses),"negative":len(neg),"streams":len(streams),"resources":len(resources)}))

