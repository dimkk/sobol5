#!/usr/bin/env python3
"""Generate PROPOSED design contracts. No server, database, network, or runtime."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCHEMA_VERSION = "sobol.office-mcp.v1"
MAX_SAFE_INTEGER = 9007199254740991
D = {}
def obj(properties=None, required=None, **kw):
    p = properties or {}
    out = {"type": "object", "properties": p, "required": list(p) if required is None else required, "additionalProperties": False}
    out.update(kw)
    return out
def arr(items, limit=200, minimum=0):
    return {"type": "array", "items": items, "maxItems": limit, "minItems": minimum}
def string(limit=512, **kw):
    out = {"type": "string", "maxLength": limit, "pattern": "^[^\\ud800-\\udfff]*$"}
    out.update(kw)
    return out
def enum(*values):
    return {"enum": list(values)}
def ref(name):
    return {"$ref": "#/$defs/" + name}
def nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}
def define(name, schema):
    D[name] = schema
    return ref(name)
def title(text):
    return string(160, minLength=1, description=text)

Id = define("Id", string(192, minLength=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$", description="Opaque canonical ID; never derive authority from its text."))
UInt = define("UInt", {"type": "integer", "minimum": 0, "maximum": MAX_SAFE_INTEGER})
Digest = define("Digest", {"type": "string", "pattern": r"^sha256:[a-f0-9]{64}$"})
UUID = define("Uuid", {"type": "string", "format": "uuid"})
Timestamp = define("Timestamp", {"type": "string", "format": "date-time"})
CoverageLevel = define("CoverageLevel", enum("complete", "partial", "unavailable"))
Scope = define("Scope", obj({"organizationId": Id, "branchId": Id, "rootId": nullable(Id), "extent": enum("self", "subtree")},
    allOf=[{"if": {"properties": {"extent": {"const": "self"}}, "required": ["extent"]}, "then": {"properties": {"rootId": Id}}}]))
FixedReadPoint = define("FixedReadPoint", obj({"mode": {"const": "at"}, "branchId": Id, "commitSeq": UInt}))
ReadPoint = define("ReadPoint", {"oneOf": [
    obj({"mode": {"const": "live"}}),
    ref("FixedReadPoint"),
    obj({"mode": {"const": "time"}, "branchId": Id, "recordedAt": Timestamp, "resolution": {"const": "at_or_before"}})
]})
ResolvedReadPoint = define("ResolvedReadPoint", obj({"branchId": Id, "commitSeq": UInt, "branchRevision": UInt}))
Expected = define("Expected", obj({"branchRevision": UInt, "policyRevision": UInt, "activationGeneration": UInt}))
BootstrapExpected = define("BootstrapExpected", obj({"policyRevision":UInt}))
Page = define("Page", obj({"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
                          "cursor": nullable(string(4096))}, []))
EventPage = define("EventPage", obj({"limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50},
                                    "cursor": nullable(string(4096))}, []))
PageResult = define("PageResult", obj({"nextCursor": nullable(string(4096)), "hasMore": {"type": "boolean"},
                                     "returned": {"type": "integer", "minimum": 0, "maximum": 500}}))
HistoryAvailability = define("HistoryAvailability", obj({
    "available": {"type": "boolean"}, "firstCommitSeq": nullable(UInt), "lastCommitSeq": nullable(UInt),
    "timeMapping": CoverageLevel, "ordinalOnlyThroughCommitSeq": nullable(UInt)
}))
Coverage = define("Coverage", obj({
    "stateCoverage": CoverageLevel, "nativeCoverage": CoverageLevel, "history": HistoryAvailability,
    "gaps": arr(obj({"layer": enum("domain", "runtime", "context", "workspace", "artifacts", "usage", "timestamps", "retention"),
                     "reason": string(256, minLength=1), "sinceCommitSeq": nullable(UInt), "untilCommitSeq": nullable(UInt)}), 32)
}))
ImmutableRef = define("ImmutableRef", obj({"id": Id, "digest": Digest}))
CriteriaRef = define("CriteriaRef", obj({"id": Id, "digest": Digest, "revision": UInt}))
ResultRef = define("ResultRef", obj({
    "kind": enum("organization", "entity", "workOrder", "plan", "scope", "checkpoint", "branch", "budget", "manifest", "publication", "acceptance", "decision"),
    "id": Id, "scope": Scope, "commitSeq": UInt, "branchRevision": UInt, "digest": nullable(Digest)
}))
error_codes = [
    "INVALID_ARGUMENT", "UNAUTHENTICATED", "FORBIDDEN", "SCOPE_MISMATCH", "READ_POINT_MISMATCH",
    "NOT_FOUND", "STALE_REVISION", "POLICY_CHANGED", "GENERATION_CHANGED", "IDEMPOTENCY_CONFLICT",
    "HISTORY_UNAVAILABLE", "HISTORY_TIME_UNAVAILABLE", "CURSOR_EXPIRED", "RESNAPSHOT_REQUIRED",
    "CHECKPOINT_INCOMPLETE", "NATIVE_FORK_UNAVAILABLE", "MODEL_NOT_ALLOWED", "BRANCH_NOT_PAUSED",
    "BRANCH_ALREADY_ACTIVATED", "EXTERNAL_EFFECT_UNRESOLVED", "INSUFFICIENT_BUDGET", "BUDGET_RESERVED",
    "SELF_ACCEPTANCE_FORBIDDEN", "LINEAGE_ACCEPTANCE_FORBIDDEN", "EVIDENCE_INVALID", "CRITERIA_CHANGED",
    "ARTIFACT_CHANGED", "TRANSFER_CONFLICT", "MANIFEST_INVALID", "ASSET_CLOSURE_INCOMPLETE",
    "PAYLOAD_TOO_LARGE", "RATE_LIMITED", "TEMPORARILY_UNAVAILABLE", "OUTCOME_UNKNOWN", "INTERNAL_ERROR",
    "BINDING_STALE", "PAUSED", "UNSUPPORTED_CAPABILITY", "RESOURCE_EXPIRED"
]
ErrorCode = define("ErrorCode", enum(*error_codes))
Error = define("Error", obj({
    "code": ErrorCode, "detail": string(1024, minLength=1), "retryable": {"type": "boolean"},
    "current": nullable(Expected), "evidenceRef": nullable(ImmutableRef)
}))
Audit = define("Audit", obj({
    "actorRef": nullable(Id), "channel": enum("office", "mcp", "native", "maintenance", "legacy_unknown"),
    "causationRequestId": nullable(UUID), "operation": nullable(ref("OperationName")),
    "expected": nullable({"oneOf":[Expected,BootstrapExpected]}), "actual": nullable(Expected), "recordedAt": nullable(Timestamp)
}))
NextAction = define("NextAction", nullable(obj({
    "kind": enum("refresh", "retry_same_request", "read_receipt", "reconcile", "supply_evidence", "choose_checkpoint", "change_request", "contact_owner"),
    "detail": string(512, minLength=1), "operationId": nullable(UUID), "retryAfterMs": nullable(UInt)
})))
Receipt = define("Receipt", obj({
    "schemaVersion": {"const": SCHEMA_VERSION}, "operationId": UUID, "requestId": UUID, "intentDigest": Digest,
    "status": enum("accepted", "running", "succeeded", "rejected", "failed", "unknown"),
    "commitSeq": UInt, "branchRevision": UInt, "resultRef": nullable(ResultRef),
    "error": nullable(Error), "nextAction": NextAction, "audit": Audit,
    "phase": nullable(enum("preparing", "ready", "running", "paused", "reconciling"))
}, allOf=[
    {"if": {"properties": {"status": {"enum": ["accepted", "running"]}}, "required": ["status"]},
     "then": {"properties": {"error": {"type": "null"}}}},
    {"if": {"properties": {"status": {"enum": ["rejected", "unknown"]}}, "required": ["status"]},
     "then": {"properties": {"resultRef": {"type": "null"}}}},
    {"if": {"properties": {"status": {"const": "succeeded"}}, "required": ["status"]},
     "then": {"properties": {"resultRef": ResultRef, "error": {"type": "null"}, "nextAction": {"type": "null"}}}},
    {"if": {"properties": {"status": {"enum": ["rejected", "failed", "unknown"]}}, "required": ["status"]},
     "then": {"properties": {"error": Error}}},
    {"if": {"properties": {"status": {"const": "unknown"}}, "required": ["status"]},
     "then": {"properties": {"nextAction": obj({"kind": {"const": "reconcile"}, "detail": string(512, minLength=1),
                                                       "operationId": nullable(UUID), "retryAfterMs": nullable(UInt)})}}}
]))
QueryFailure = define("QueryFailure", obj({"schemaVersion": {"const": SCHEMA_VERSION}, "error": Error, "nextAction": NextAction}))
Money = define("Money", obj({"minorUnits": UInt, "currency": string(3, pattern="^[A-Z]{3}$")}))
ResourceAmount = define("ResourceAmount", obj({"money": nullable(Money), "tokens": nullable(UInt), "wallTimeMs": nullable(UInt)},
    anyOf=[{"properties": {"money": Money}}, {"properties": {"tokens": UInt}}, {"properties": {"wallTimeMs": UInt}}]))
Metrics = define("Metrics", obj({
    "spent": nullable(Money), "reserved": nullable(Money), "tokens": nullable(UInt),
    "elapsedMs": nullable(UInt), "coverage": CoverageLevel, "measuredThroughCommitSeq": UInt
}))
ComparisonContext = define("ComparisonContext", obj({
    "workloadRef": nullable(ImmutableRef), "criteriaRef": nullable(CriteriaRef),
    "modelRef": nullable(ImmutableRef), "runtimeRef": nullable(ImmutableRef),
    "strategyRef": nullable(ImmutableRef), "coverage": CoverageLevel
}, description="Immutable canonical workload, criteria, effective model configuration, runtime build/configuration and strategy manifests. Null means unobserved; never infer equality from missing provenance."))
Comparability = define("Comparability", obj({
    "status": enum("equivalent", "qualified", "not_comparable", "unknown"),
    "reasons": arr(obj({"dimension":enum("workload", "criteria", "model", "runtime", "strategy", "provenance"),
                        "relation":enum("equal", "different", "unknown"), "detail":string(512,minLength=1),
                        "evidenceRefs":arr(ImmutableRef,8)}),12)
}, description="Equivalent requires complete non-null matching context manifests. Qualified names controlled differences; not_comparable names incompatible workloads/criteria; unknown preserves absent provenance. This assessment does not turn incomplete metrics into measurements."))
ExecutionState = define("ExecutionState", enum("idle", "active", "preparing", "ready", "running", "blocked", "pause_requested", "paused", "failed", "completed", "unknown", "unavailable"))
EntitySummary = define("EntitySummary", obj({
    "id": Id, "originId": Id, "kind": enum("organization", "matryoshka", "order", "plan", "criteria", "decision", "acceptance",
        "message", "obligation", "knowledge", "skill", "instruction", "session", "workspace", "artifact", "effect", "lease", "authority", "budget"),
    "parentId": nullable(Id), "role": nullable(enum("advisor", "guardian", "worker")), "title": title("Observed canonical label"),
    "executionState": ExecutionState, "stateEvidenceRef": nullable(ImmutableRef), "modelId": nullable(Id),
    "runtimeId": nullable(Id), "nativeSessionId": nullable(Id), "activeWorkOrderId": nullable(Id)
}))
PlanStep = define("PlanStep", obj({"id": Id, "text": string(350, minLength=1), "verify": string(350, minLength=1)}))
WorkOrderSummary = define("WorkOrderSummary", obj({
    "id": Id, "originId": Id, "title": title("Work-order title"), "assigneeId": nullable(Id),
    "parentWorkOrderId": nullable(Id), "status": ExecutionState, "priority": enum("low", "normal", "high", "urgent"),
    "criteriaRef": CriteriaRef, "planRef": nullable(ImmutableRef), "resultRefs": arr(ImmutableRef, 20),
    "acceptanceState": enum("none", "requested", "owner_accepted", "independently_accepted", "rejected", "stale", "unavailable")
}))
Dependency = define("Dependency", obj({
    "id": Id, "fromId": Id, "toId": Id, "relation": enum("depends_on", "blocks", "delegates_to", "requires_review", "communicates_with"),
    "external": {"type": "boolean"}, "sourceBranchId": nullable(Id), "state": enum("satisfied", "pending", "blocked", "unknown")
}))
AttentionItem = define("AttentionItem", obj({
    "id": Id, "subjectId": Id, "kind": enum("blocker", "decision_request", "critical_error", "resource_limit", "acceptance_result"),
    "severity": enum("info", "warning", "critical"), "title": title("Factual attention label"),
    "reason": string(512), "observedAt": nullable(Timestamp), "evidenceRefs": arr(ImmutableRef, 8),
    "suggestedOperation": nullable(string(64))
}))
Checkpoint = define("Checkpoint", obj({
    "id": Id, "digest": Digest, "scope": Scope, "readPoint": ResolvedReadPoint, "createdAt": nullable(Timestamp),
    "continuations": arr(enum("native", "portable"), 2), "completeness": enum("complete", "partial", "unavailable"),
    "closure": obj({"domain": CoverageLevel, "runtime": CoverageLevel, "context": CoverageLevel, "workspace": CoverageLevel,
                    "assets": CoverageLevel, "externalEffects": enum("reconciled", "unresolved", "unavailable")}),
    "blockingReasons": arr(string(256), 32)
}))
Branch = define("Branch", obj({
    "id": Id, "name": title("Human-readable branch name"), "organizationId": Id, "parentBranchId": nullable(Id),
    "sourceCheckpoint": nullable(ImmutableRef), "sourceReadPoint": nullable(ResolvedReadPoint),
    "executionState": enum("paused", "running", "historical", "unavailable"), "activationGeneration": UInt,
    "continuation": nullable(enum("native", "portable")), "policyRevision": UInt
}))
Acceptance = define("Acceptance", obj({
    "id": Id, "reviewWorkOrderId": Id, "producerWorkOrderId": Id, "artifactRef": ImmutableRef, "criteriaRef": CriteriaRef,
    "evidenceRef": ImmutableRef, "decision": enum("accepted", "rejected"), "mode": enum("owner", "independent"),
    "reviewerIdentityRef": Id, "independence": enum("verified", "unverified", "violated"),
    "recordedAt": nullable(Timestamp), "validForReadPoint": {"type": "boolean"}
}))
ArtifactMetadata = define("ArtifactMetadata", obj({
    "id": Id, "digest": Digest, "name": title("Artifact name"), "mediaType": string(128, minLength=1), "sizeBytes": UInt,
    "producerWorkOrderId": Id, "createdAt": nullable(Timestamp), "acceptanceIds": arr(Id, 50),
    "availability": enum("available", "missing", "restricted"), "linkRef": nullable(Id)
}))
Event = define("Event", obj({
    "id": Id, "commitSeq": UInt, "branchId": Id, "branchRevision": UInt,
    "transactionId": UUID, "transactionIndex": UInt, "transactionCount": {"type": "integer", "minimum": 1, "maximum": 500},
    "type": enum("entity.changed", "workOrder.changed", "plan.changed", "dependency.changed", "scope.paused", "scope.resumed",
                 "checkpoint.created", "branch.created", "branch.configured", "budget.changed", "artifact.published",
                 "acceptance.requested", "acceptance.recorded", "operation.changed", "native.observed", "coverage.changed"),
    "subjectId": nullable(Id), "recordedAt": nullable(Timestamp), "sourceOccurredAt": nullable(Timestamp),
    "causationRequestId": nullable(UUID), "observation": enum("domain", "native", "legacy_import"),
    "changedRefs": arr(ResultRef, 32), "payloadRef": nullable(ImmutableRef), "audit": Audit
}))
NativeLink = define("NativeLink", obj({"kind": enum("t3_session", "artifact", "commit", "pull_request", "evidence"), "ref": Id, "label": title("Link label")}))
DelegationBounds = define("DelegationBounds", obj({
    "targetScope": Scope, "budget": ResourceAmount, "allowedActionClasses": arr(enum("read", "produce", "delegate", "request_review"), 4, 1)
}))
Operations = []
def operation(name, kind, args, data, permission, summary, restrictions, paged=False, event_page=False, result_kind=None):
    suffix = re.sub(r"(?<!^)(?=[A-Z])", "_", name).replace(".", "_").lower()
    mcp_name = "sobol_" + suffix
    key = name.replace(".", "_")
    if kind == "query":
        properties = {"scope": Scope, "readPoint": ReadPoint, "args": args}
        if paged: properties["page"] = EventPage if event_page else Page
        inp = obj(properties, ["scope", "readPoint", "args"])
        out_props = {"readPoint": ResolvedReadPoint, "coverage": Coverage, "data": data}
        if paged: out_props["page"] = PageResult
        out = {"oneOf": [obj(out_props), QueryFailure]}
    else:
        inp = obj({"requestId": UUID, "scope": Scope, "expected": Expected, "args": args})
        out = ref("Receipt")
        if result_kind:
            out = {"allOf": [ref("Receipt"), {"properties": {"resultRef": nullable(obj({
                "kind": {"const": result_kind}, "id": Id, "scope": Scope, "commitSeq": UInt, "branchRevision": UInt, "digest": nullable(Digest)
            }))}}]}
    D["Input_" + key] = inp
    D["Output_" + key] = out
    D["Request_" + key] = obj({"operation": {"const": name}, "input": ref("Input_" + key)})
    D["Response_" + key] = obj({"operation": {"const": name}, "output": ref("Output_" + key)})
    Operations.append({
        "operation": name, "mcpName": mcp_name, "kind": kind, "status": "PROPOSED",
        "neededPermission": permission, "summary": summary, "restrictions": restrictions,
        "inputSchemaRef": "sobol-office-mcp-v1.schema.json#/$defs/Input_" + key,
        "outputSchemaRef": "sobol-office-mcp-v1.schema.json#/$defs/Output_" + key,
        "annotations": {"readOnlyHint": kind == "query", "idempotentHint": True, "openWorldHint": False},
        "responseBudgetBytes": 65536, "defaultPageSize": 50 if paged else None,
        "maximumPageSize": (500 if event_page else 200) if paged else None
    })
Q = "query"
M = "mutation"
operation("capabilities.get", Q, obj(), obj({
    "schemaVersion": {"const": SCHEMA_VERSION}, "availableOperations": arr(string(64), 36),
    "disabledOperations": arr(obj({"operation": string(64), "reason": string(256)}), 36),
    "allowedModelIds": arr(Id, 100), "nativeFork": enum("available", "unavailable"),
    "serverEpoch": UUID, "bindingEpoch": UInt, "grantEpoch": UInt, "policyRevision": UInt, "responseBudgetBytes": {"const": 65536}
}), "sobol:read", "Get capabilities available to this authenticated binding.", ["Filter operations and models by effective grants; do not expose secrets."])
operation("organization.get", Q, obj({"includeInactive": {"type": "boolean", "default": True}}, []), obj({
    "organizationId": Id, "advisorId": nullable(Id), "entities": arr(EntitySummary),
    "summary": obj({"active": UInt, "blocked": UInt, "inactive": UInt, "unavailable": UInt})
}), "sobol:read", "Read a coherent organization slice.", ["Server resolves live or time into a fixed commit; pagination stays pinned."], paged=True)
operation("entity.get", Q, obj({"entityId": Id}), obj({
    "entity": EntitySummary, "workOrder": nullable(WorkOrderSummary),
    "metrics": Metrics, "links": arr(NativeLink, 20), "checkpointRefs": arr(ImmutableRef, 20)
}), "sobol:read", "Inspect observed entity facts and native links.", ["Only fields visible within the effective scope; no inferred thinking."])
operation("workOrders.list", Q, obj({"assigneeId": Id, "statuses": arr(ExecutionState, 10), "parentWorkOrderId": nullable(Id)}, []),
    obj({"items": arr(WorkOrderSummary)}), "sobol:read", "List work orders with criteria and acceptance state.", ["Filter is part of the pinned page cursor."], paged=True)
operation("plan.get", Q, obj({"workOrderId": Id}), obj({
    "workOrderId": Id, "planRef": nullable(ImmutableRef), "planVersion": nullable(UInt), "steps": arr(PlanStep, 12)
}), "sobol:read", "Read the committed plan for a work order.", ["No generation of a new plan as a read side effect."])
operation("dependencies.list", Q, obj({"subjectId": Id, "relations": arr(enum("depends_on", "blocks", "delegates_to", "requires_review", "communicates_with"), 5)}, []),
    obj({"items": arr(Dependency)}), "sobol:read", "Read dependency and communication links.", ["External references retain source scope and unresolved status."], paged=True)
operation("resources.get", Q, obj({"groupBy": enum("organization", "module", "matryoshka", "workOrder")}, []), obj({
    "total": Metrics, "groups": arr(obj({"subjectId": Id, "metrics": Metrics, "limit": nullable(ResourceAmount)}))
}), "sobol:resources:read", "Read measured usage and authorized limits.", ["Unknown metrics are null with coverage; inherited cost is not new spending."], paged=True)
operation("attention.list", Q, obj({"kinds": arr(enum("blocker", "decision_request", "critical_error", "resource_limit", "acceptance_result"), 5),
    "minimumSeverity": enum("info", "warning", "critical")}, []), obj({"items": arr(AttentionItem)}),
    "sobol:read", "Read factual owner-attention items.", ["Deterministic facts and rules only; no extra inference."], paged=True)
operation("events.read", Q, obj({"afterCommitSeq": UInt, "types": arr(string(64), 32), "subjectId": Id}, []),
    obj({"events": arr(Event, 500), "headCommitSeq": UInt, "deliveredThroughCommitSeq": UInt}), "sobol:history:read", "Read a bounded retained event page.",
    ["Only committed facts; never fabricate missing source timestamps.", "Cursor includes server, trusted binding and grant epochs, scope, pinned point, filters, policy and schema.",
     "Commit-sequence gaps may be filtered; deliveredThrough watermark proves scanning completeness."], paged=True, event_page=True)
operation("checkpoints.list", Q, obj({"completeness": enum("complete", "partial", "unavailable"), "continuation": enum("native", "portable")}, []),
    obj({"items": arr(Checkpoint)}), "sobol:history:read", "List canonical supported points and their closure.",
    ["Checkpoint completeness is per layer; native observed does not mean complete."], paged=True)
operation("branches.list", Q, obj({"parentBranchId": nullable(Id), "includeHistorical": {"type": "boolean", "default": True}}, []),
    obj({"items": arr(Branch)}), "sobol:history:read", "List authorized branch lineage.",
    ["Selection does not activate execution."], paged=True)
ComparisonSide = define("ComparisonSide", obj({"scope": Scope, "readPoint": FixedReadPoint}))
operation("compare", Q, obj({"left": ComparisonSide, "right": ComparisonSide,
    "dimensions": arr(enum("structure", "state", "results", "cost", "performance"), 5, 1)}), obj({
    "leftReadPoint": ResolvedReadPoint, "rightReadPoint": ResolvedReadPoint,
    "items": arr(obj({"originId": Id, "leftId": nullable(Id), "rightId": nullable(Id),
                     "change": enum("added", "removed", "changed", "same_key_different_origin", "unchanged"), "dimensions": arr(string(32), 5)})),
    "commonAncestorReadPoint": nullable(ResolvedReadPoint), "commonAncestorMetrics": Metrics,
    "leftMetrics": Metrics, "rightMetrics": Metrics,
    "leftIncrementalMetrics": Metrics, "rightIncrementalMetrics": Metrics,
    "leftContext":ComparisonContext, "rightContext":ComparisonContext, "comparability":Comparability
}), "sobol:history:read", "Compare two authorized fixed branch points by origin.",
    ["Authorize both scopes independently.", "Both inputs use fixed commitSeq; same key never proves shared origin.",
     "Return both immutable comparison contexts and explicit comparability; missing workload/model/runtime provenance never proves equivalent conditions."], paged=True)
operation("acceptance.get", Q, obj({"acceptanceId": Id}), obj({"decision": Acceptance}),
    "sobol:evidence:read", "Read exact acceptance evidence and independence.",
    ["Artifact digest and criteria revision are mandatory; owner acceptance is distinct."])
operation("artifact.get", Q, obj({"artifactRef": ImmutableRef}), obj({"artifact": ArtifactMetadata}),
    "sobol:evidence:read", "Read immutable artifact metadata only.",
    ["No file bytes, filesystem paths, secrets, provider credentials or HTML execution in tool output.",
     "linkRef resolves through a scoped evidence gateway reauthorizing each read; generic long-lived asset URLs are insufficient."])
operation("operation.get", Q, obj({"operationId": UUID, "requestId": UUID}, [], oneOf=[{"required":["operationId"]},{"required":["requestId"]}]), obj({"receipt": Receipt}),
    "sobol:read", "Recover a durable command receipt.",
    ["Requester or separately authorized observer only; requestId lookup is scoped to the trusted authority/principal, never supplied principal fields."])

CriteriaDraft = define("CriteriaDraft", obj({"items": arr(obj({"id": Id, "description": string(1024, minLength=1),
    "verification": obj({"kind": enum("browser", "test", "artifact", "human", "domain"), "instruction": string(1024, minLength=1)}),
    "required": {"type": "boolean"}}), 20, 1)}))
CriteriaInput = define("CriteriaInput", {"oneOf": [obj({"kind": {"const":"ref"}, "ref": CriteriaRef}),
    obj({"kind": {"const":"draft"}, "draft": CriteriaDraft})]})
operation("workOrder.create", M, obj({"title": title("Owner task title"), "description": string(4096, minLength=1),
    "criteria": CriteriaInput, "assigneeId": nullable(Id), "priority": enum("low", "normal", "high", "urgent"),
    "parentWorkOrderId": nullable(Id)}), None, "sobol:work:write", "Create a canonical work order.",
    ["Target and parent are inside permitted scope; creation does not grant execution authority."], result_kind="workOrder")
operation("workOrder.update", M, obj({"workOrderId": Id, "title": title("Updated title"), "description": string(4096),
    "criteria": CriteriaInput, "priority": enum("low", "normal", "high", "urgent")}, ["workOrderId"],
    anyOf=[{"required":[x]} for x in ["title","description","criteria","priority"]]), None, "sobol:work:write",
    "Update task, criteria or priority with optimistic concurrency.",
    ["A criterion change invalidates acceptance for the previous criterion revision."], result_kind="workOrder")
operation("workOrder.assign", M, obj({"workOrderId": Id, "assigneeId": Id}), None, "sobol:work:write",
    "Assign work to an authorized advisor, guardian or matryoshka.", ["Assignment cannot expand the target's delegated rights."], result_kind="workOrder")
operation("workOrder.delegate", M, obj({"parentWorkOrderId": Id, "assigneeId": Id, "title": title("Delegated task"),
    "description": string(4096, minLength=1), "criteriaRef": CriteriaRef, "bounds": DelegationBounds}), None, "sobol:work:delegate",
    "Create child work with narrower execution bounds.",
    ["bounds is a requested ceiling, not a grant or caller identity.", "Server intersects scope/actions/budget with trusted parent's remaining authority."], result_kind="workOrder")
operation("plan.set", M, obj({"workOrderId": Id, "basedOnPlanVersion": nullable(UInt), "steps": arr(PlanStep, 12, 1)}), None,
    "sobol:work:write", "Commit a concrete verifiable plan.", ["Native captured revision and current plan must still match."], result_kind="plan")
StructureChange = define("StructureChange", {"oneOf": [
    obj({"action": {"const":"create_module"}, "parentId": Id, "name": title("Module name"), "guardianId": Id}),
    obj({"action": {"const":"create_matryoshka"}, "parentId": Id, "name": title("Matryoshka name"), "definitionRef": ImmutableRef}),
    obj({"action": {"const":"move"}, "entityId": Id, "newParentId": nullable(Id)}),
    obj({"action": {"const":"set_guardian"}, "moduleRootId": Id, "guardianId": Id}),
    obj({"action": {"const":"assign_role"}, "entityId": Id, "role": enum("advisor", "guardian", "worker")}),
    obj({"action": {"const":"deactivate"}, "entityId": Id, "reason": string(512, minLength=1)})
]})
operation("structure.change", M, StructureChange, None, "sobol:organization:manage",
    "Change canonical organization members, subtree descriptors and roles.",
    ["Module is a canonical subtree descriptor, not a second Office organization model.",
     "Organizational roles never grant runtime authority; require organization-management permission.",
     "No cycles, crossed scope, paused-boundary escape, live in-flight deactivation or unintended model change."], result_kind="entity")
operation("dependency.change", M, obj({"action": enum("add", "remove"), "fromId": Id, "toId": Id,
    "relation": enum("depends_on", "blocks", "delegates_to", "requires_review", "communicates_with"),
    "sourceBranchId": nullable(Id)}), None, "sobol:structure:write", "Change an authorized dependency.",
    ["External links stay explicit; authorization checks both endpoints."], result_kind="entity")
operation("scope.pause", M, obj({"reason": string(512, minLength=1)}), None, "sobol:control",
    "Fence new execution in the selected scope.", ["Existing in-flight effects can still settle; receipt is not proof that they stopped."], result_kind="scope")
operation("scope.resume", M, obj({"reason": string(512, minLength=1)}), None, "sobol:control",
    "Resume an existing scope or prepare an authorized fresh experimental child through native T3 effects.",
    ["Existing active binding: remove only the matching fence after readiness checks; nested fences remain.",
     "Fresh experimental child: use the existing T3 prepare/bind pipeline and a separately preauthorized experiment envelope to issue a fresh narrowed binding; never copy source grants.",
     "Receipt phase preparing -> ready -> running; keep the fence until workspace/context/model/funded budget/binding are ready. Same request crash-retries create no duplicate worker.",
     "Failure remains paused with failed/unknown receipt. Restore production activation/cutover remains owner-only L1/E2 outside this catalog."], result_kind="scope")
operation("checkpoint.create", M, obj({"fromReadPoint": FixedReadPoint, "continuation": enum("native", "portable"),
    "closureRequired": {"const": True}, "label": title("Checkpoint label")}), None, "sobol:checkpoint:create",
    "Create a canonical historical or current supported point.",
    ["PROPOSED extension: current PR14 only checkpoints current head.", "Historical closure must be provable at the exact point; otherwise CHECKPOINT_INCOMPLETE."], result_kind="checkpoint")
operation("branch.fork", M, obj({"checkpointRef": ImmutableRef, "name": title("New branch name"),
    "continuation": enum("native", "portable"), "initialState": {"const": "paused", "default": "paused"}}), None,
    "sobol:branch:fork", "Fork the exact supported checkpoint into a paused branch.",
    ["Fresh IDs; no inherited live permissions, budgets, leases or external-effect replay.", "Native requires genuine native capability; no silent portable downgrade."], result_kind="branch")
operation("branch.configure", M, obj({"targetBranchId": Id, "modelId": Id, "strategyRef": ImmutableRef}, ["targetBranchId"],
    anyOf=[{"required":["modelId"]},{"required":["strategyRef"]}]), None, "sobol:branch:configure",
    "Set permitted model or versioned strategy on a new paused branch.",
    ["Target must remain paused and never activated; model must be allowed by trusted policy.", "This operation never activates execution."], result_kind="branch")
operation("budget.allocate", M, obj({"sourceScope": Scope, "sourceBudgetId": Id, "sourceBudgetRevision": UInt,
    "targetScope": Scope, "targetExpected": Expected, "amount": ResourceAmount}), None,
    "sobol:budget:allocate", "Atomically reallocate unreserved parent budget to a child.",
    ["Outer scope/expected pins the source; targetExpected pins the target. Authorize both sides and validate canonical funding relationship.",
     "Cross-branch within one trusted authority and SQLite writer is supported; acquire branch locks in sorted ID order and CAS both sides atomically.",
     "No minting; transfer only unreserved known balance. Unknown spend/reservations are not releasable. No cross-authority funding."], result_kind="budget")
operation("budget.adjust", M, obj({"sourceScope": Scope, "sourceBudgetId": Id, "sourceBudgetRevision": UInt,
    "targetScope": Scope, "targetExpected": Expected, "targetBudgetId": Id, "targetBudgetRevision": UInt,
    "newLimit": ResourceAmount}), None,
    "sobol:budget:adjust", "Adjust a child limit through the parent balance.",
    ["Outer scope/expected pins the parent source; targetExpected and targetBudgetRevision pin the child. Authorize both sides.",
     "One authority, one SQLite transaction, sorted branch locks. Increase consumes unreserved parent balance; decrease cannot undercut spent/reserved/unknown commitments.",
     "Return released balance to the same parent; no money minting or cross-authority funding."], result_kind="budget")
operation("state.export", M, obj({"checkpointRef": ImmutableRef, "format": {"const": "sobol.portable.v1"},
    "includeAssetClosure": {"const": True}}), None, "sobol:state:export",
    "Produce an authorized immutable export manifest.",
    ["Return manifest metadata/ref only; no raw bundle in tool response.", "Never export provider credentials, SSH keys, live grants or opaque native internals."], result_kind="manifest")
operation("state.restore", M, obj({"manifestRef": ImmutableRef, "expectedManifestDigest": Digest, "name": title("Restored branch name"),
    "initialState": {"const": "paused", "default": "paused"}}), None, "sobol:state:restore",
    "Verify a trusted portable manifest and restore an inactive branch.",
    ["Owner-authorized maintenance only; validate provenance, closure and formats before publication.", "Catalog contains no production activation/cutover operation."], result_kind="branch")
operation("result.transfer", M, obj({"source": ComparisonSide, "artifactRef": ImmutableRef, "acceptanceRef": ImmutableRef,
    "criteriaRef": CriteriaRef, "targetParentId": nullable(Id)}), None, "sobol:result:transfer",
    "Publish one exactly accepted artifact into the target branch.",
    ["Authorize source and target, pin both points, verify independent acceptance and digests.", "No whole-branch merge, budget/authority transfer or target overwrite."], result_kind="publication")
operation("acceptance.request", M, obj({"producerWorkOrderId": Id, "artifactRef": ImmutableRef, "criteriaRef": CriteriaRef}),
    None, "sobol:acceptance:request", "Create a distinct independent review work order.",
    ["Server assigns a reviewer independent of producer identity/run/provenance, including producer forks; sharing a module or branch ancestor is allowed.", "A request is not an acceptance decision."], result_kind="workOrder")
operation("acceptance.record", M, obj({"reviewWorkOrderId": Id, "producerWorkOrderId": Id, "artifactRef": ImmutableRef,
    "criteriaRef": CriteriaRef, "signedEvidenceRef": ImmutableRef, "verdict": enum("accepted", "rejected")}),
    None, "sobol:acceptance:record", "Record a bound independent reviewer's verified decision.",
    ["Reviewer identity derives only from trusted binding; reject producer identity/run/provenance and its fork, not an independent teammate in the same module.",
     "Verify signed evidence, assigned review work order, frozen artifact digest and exact criteria revision."], result_kind="acceptance")
operation("decision.record", M, obj({"decisionRequestId": Id, "decision": enum("approved", "rejected", "deferred"),
    "rationale": string(2048, minLength=1), "evidenceRefs": arr(ImmutableRef, 16), "deferUntil": nullable(Timestamp)},
    allOf=[{"if":{"properties":{"decision":{"const":"deferred"}},"required":["decision"]},
            "then":{"properties":{"deferUntil":Timestamp}},"else":{"properties":{"deferUntil":{"type":"null"}}}}]),
    None, "sobol:decision:record", "Respond to one canonical decision request with evidence.",
    ["Authority comes from the current trusted binding and the exact request scope.",
     "The decision grants no new permissions or budgets and executes no arbitrary irreversible effect."], result_kind="decision")
operation("organization.create", M, obj({"name": title("Organization name"), "advisorDefinitionRef": ImmutableRef,
    "initialState": {"const":"paused","default":"paused"}}), None, "sobol:organization:create",
    "Create a fresh paused organization from a pinned advisor definition.",
    ["Special closed BootstrapInput has no preexisting scope. Trusted installation owner/bootstrap grant is required.",
     "Server mints organization, branch and advisor IDs. Receipt resultRef.scope exposes the new scope.",
     "Initial paused and unfunded state; no inherited execution permissions, external grants or provider secrets.",
     "A lost bootstrap acknowledgement recovers by retrying the exact requestId and intent; no second organization is created."], result_kind="organization")
BootstrapInput = define("BootstrapInput", obj({"requestId":UUID,"expected":BootstrapExpected,
    "args":D["Input_organization_create"]["properties"]["args"]}))
D["Input_organization_create"] = D["BootstrapInput"]

D["Request"] = {"oneOf": [ref("Request_" + o["operation"].replace(".", "_")) for o in Operations]}
D["Response"] = {"oneOf": [ref("Response_" + o["operation"].replace(".", "_")) for o in Operations]}
D["OperationName"] = enum(*(o["operation"] for o in Operations))
D["AttentionItem"]["properties"]["suggestedOperation"] = nullable(ref("OperationName"))
cap_props = D["Output_capabilities_get"]["oneOf"][0]["properties"]["data"]["properties"]
cap_props["availableOperations"] = arr(ref("OperationName"), 36)
cap_props["disabledOperations"]["items"]["properties"]["operation"] = ref("OperationName")
D["StreamMessage"] = {"oneOf": [
    obj({"schemaVersion":{"const":SCHEMA_VERSION}, "coverage":Coverage, "kind": {"const": "events"}, "serverEpoch": UUID, "bindingEpoch": UInt, "grantEpoch": UInt, "scope": Scope, "readPoint": ResolvedReadPoint,
         "events": arr(Event, 500), "deliveredThroughCommitSeq": UInt, "cursor": string(4096, minLength=1)}),
    obj({"schemaVersion":{"const":SCHEMA_VERSION}, "coverage":Coverage, "kind": {"const": "resnapshot_required"}, "serverEpoch": UUID, "reason": enum("gap", "expired", "epoch_changed", "policy_changed", "oversize_transaction"),
         "headCommitSeq": UInt}),
    obj({"schemaVersion":{"const":SCHEMA_VERSION}, "coverage":Coverage, "kind": {"const": "heartbeat"}, "serverEpoch": UUID, "bindingEpoch": UInt, "grantEpoch": UInt, "headCommitSeq": UInt})
]}

ResourceKind = define("ResourceKind", enum("state", "entity", "attention", "operation", "checkpoint", "acceptance", "artifact"))
ResourceDescriptor = define("ResourceDescriptor", obj({
    "kind": ResourceKind, "scope": Scope,
    "readPoint": {"oneOf":[obj({"mode":{"const":"live"}}), FixedReadPoint]},
    "subjectId": nullable(Id)
}, allOf=[
    {"if":{"properties":{"kind":{"enum":["state","attention"]}},"required":["kind"]},
     "then":{"properties":{"subjectId":{"type":"null"}}},"else":{"properties":{"subjectId":Id}}}
]))
ResourceUri = define("ResourceUri", string(4096, minLength=1,
    pattern=r"^sobol://v1/(state|entity|attention|operation|checkpoint|acceptance|artifact)/[A-Za-z0-9_-]+$"))
define("ResourceReadInput", obj({"uri":ResourceUri}))
ResourceContents = arr(obj({
    "uri":ResourceUri,"mimeType":{"const":"application/json"},"text":string(65536)
}),1,1)
define("ResourceReadResult", obj({"contents":ResourceContents},
    description="Sobol domain result before native protocol projection. This is not the complete modern MCP wire result."))
resource_payloads=[]
resource_to_op={"state":"organization.get","entity":"entity.get","attention":"attention.list","operation":"operation.get",
                "checkpoint":"checkpoints.list","acceptance":"acceptance.get","artifact":"artifact.get"}
for family,op in resource_to_op.items():
    success=D["Output_"+op.replace(".","_")]["oneOf"][0]
    if family=="checkpoint":
        success=obj({"readPoint":ResolvedReadPoint,"coverage":Coverage,"data":obj({"checkpoint":Checkpoint})})
    resource_payloads.append(obj({"descriptor":ref("ResourceDescriptor"),"kind":{"const":family},"snapshot":success}))
define("ResourcePayload", {"oneOf":resource_payloads})
# Native protocol metadata is the only intentional extensible boundary. It cannot
# supply Sobol actor, grants, principal, binding or domain intent fields.
def native_extension(properties=None, required=None):
    return obj(properties, required, additionalProperties=True,
               **{"x-native-extension-point":True})
McpRequestId = define("McpRequestId", {"oneOf":[string(256),{"type":"integer","minimum":-MAX_SAFE_INTEGER,"maximum":MAX_SAFE_INTEGER}]})
McpImplementation = define("McpImplementation", obj({
    "name":string(256,minLength=1),"version":string(128,minLength=1),"title":string(256),
    "description":string(2048),"websiteUrl":string(2048),
    "icons":arr(obj({"src":string(2048),"mimeType":string(128),"sizes":arr(string(32),16),
                     "theme":enum("light","dark")},["src"]),16)
},["name","version"]))
LegacyRequestMeta = define("LegacyRequestMeta", native_extension({"progressToken":McpRequestId},[]))
NativeMetadata = define("NativeMetadata", native_extension({},[]))
ModernClientCapabilities = define("ModernClientCapabilities", native_extension({
    "experimental":NativeMetadata,"extensions":NativeMetadata,"roots":obj(),
    "sampling":obj({"context":NativeMetadata,"tools":NativeMetadata},[]),
    "elicitation":obj({"form":NativeMetadata,"url":NativeMetadata},[])
},[]))
ModernRequestMeta = define("ModernRequestMeta", native_extension({
    "io.modelcontextprotocol/protocolVersion":{"const":"2026-07-28"},
    "io.modelcontextprotocol/clientCapabilities":ModernClientCapabilities,
    "io.modelcontextprotocol/clientInfo":McpImplementation,"progressToken":McpRequestId,
    "io.modelcontextprotocol/logLevel":enum("debug","info","notice","warning","error","critical","alert","emergency")
},["io.modelcontextprotocol/protocolVersion","io.modelcontextprotocol/clientCapabilities"]))
ModernResultMeta = define("ModernResultMeta", native_extension({
    "io.modelcontextprotocol/serverInfo":McpImplementation
},["io.modelcontextprotocol/serverInfo"]))
define("LegacyResourceReadInput", obj({"uri":ResourceUri,"_meta":LegacyRequestMeta},["uri"]))
define("LegacyResourceReadResult", obj({"contents":ResourceContents,"_meta":NativeMetadata},["contents"]))
define("ModernResourceReadInput", obj({"uri":ResourceUri,"_meta":ModernRequestMeta},
    description="Sobol no-interaction profile of modern resources/read params. Native inputResponses/requestState are not accepted or requested by this profile."))
define("ModernResourceReadResult", obj({"contents":ResourceContents,"_meta":ModernResultMeta,
    "resultType":{"const":"complete"},"ttlMs":{"const":0},"cacheScope":{"const":"private"}},
    description="Complete successful Sobol resources/read native result: the pinned T3 projection adds serverInfo, complete and private zero-TTL caching. No input_required workflow."))
define("LegacyResourceSubscribeInput", obj({"uri":ResourceUri,"_meta":LegacyRequestMeta},["uri"]))
define("LegacyResourceSubscribeResult", obj())
define("LegacyResourceUnsubscribeInput", obj({"uri":ResourceUri,"_meta":LegacyRequestMeta},["uri"]))
define("LegacyResourceUpdatedNotification", obj({"uri":ResourceUri,"_meta":NativeMetadata},["uri"]))
SubscriptionMeta = define("SubscriptionMeta", native_extension({"io.modelcontextprotocol/subscriptionId":McpRequestId},
    ["io.modelcontextprotocol/subscriptionId"]))
SubscriptionCompleteMeta = define("SubscriptionCompleteMeta", native_extension({
    "io.modelcontextprotocol/subscriptionId":McpRequestId,"io.modelcontextprotocol/serverInfo":McpImplementation
},["io.modelcontextprotocol/subscriptionId","io.modelcontextprotocol/serverInfo"]))
Subscriptions = define("Subscriptions", obj({"resourceSubscriptions":arr(ResourceUri,16,1),
    "toolsListChanged":{"type":"boolean"},"promptsListChanged":{"type":"boolean"},"resourcesListChanged":{"type":"boolean"}},
    ["resourceSubscriptions"]))
HonoredSubscriptions = define("HonoredSubscriptions", obj({"resourceSubscriptions":arr(ResourceUri,16),
    "toolsListChanged":{"const":True},"promptsListChanged":{"const":True},"resourcesListChanged":{"const":True}},[]))
define("ModernSubscriptionsListenInput", obj({"notifications":Subscriptions,"_meta":ModernRequestMeta}))
define("ModernSubscriptionsAcknowledged", obj({"_meta":SubscriptionMeta,"notifications":HonoredSubscriptions}))
define("ModernResourceUpdatedNotification", obj({"uri":ResourceUri,"_meta":SubscriptionMeta}))
define("ModernSubscriptionsComplete", obj({"_meta":SubscriptionCompleteMeta,"resultType":{"const":"complete"}}))
resource_rules=[
    "URI descriptor is canonical UTF-8 JSON encoded as unpadded base64url; it contains only kind/scope/readPoint/subjectId.",
    "URI is a selector, never a bearer credential. Decode and schema-validate it, then authorize current trusted binding on every read.",
    "Check subject-to-scope membership in the pinned canonical state; a self-authored descriptor cannot expand grants.",
    "Authorize registration, each notification, each read, each cursor resume and reconnect. Close on binding, generation, grant or policy change.",
    "Native resource registration and Set.has exact URI routing do not perform Sobol authorization; the Sobol adapter must do it.",
    "Only live resource descriptors can subscribe. Historical descriptors are immutable reads. No implicit prefix or subresource subscription.",
    "POST subscriptions/listen has a streaming SSE response on the modern protocol; GET SSE remains unavailable.",
    "Legacy resources/subscribe accepts uri and optional native _meta, returning an empty result. Notify exact URI; read or events.read after advisory updates.",
    "The domain ResourceReadInput/Result are not full wire envelopes. Version-specific native params/results are catalogued separately; JSON-RPC framing is owned by existing T3 MCP.",
    "Modern requests require native _meta protocolVersion/clientCapabilities. Metadata extension fields never confer authority and are excluded from canonical Sobol intents.",
    "Sobol resources use a no-interaction profile: no inputResponses/requestState or input_required result, no sampling or elicitation. Modern read results retain serverInfo, resultType=complete, ttlMs=0, cacheScope=private.",
    "Modern subscription IDs may be strings or safe integers. Empty honored notifications means no promised resource delivery, not a granted usable subscription.",
    "Snapshot and commitSeq are read atomically. Subscribe first, read snapshot, then tail events after the resolved watermark.",
    "Resource notification is advisory, coalescible and non-authoritative. Lost notifications recover by cursor or resnapshot; no inferred events.",
    "Resource text contains a ResourcePayload JSON value. Enforce 64 KiB on the entire encoded native response including escaping.",
    "Artifact payload is metadata only. Evidence bytes use an authorized handler that rechecks the current grant on each request.",
    "No credentials, arbitrary filesystem paths, SQL or caller principal in URI, arguments or returned payload."
]
resources_catalog={
    "schemaVersion":SCHEMA_VERSION,"status":"PROPOSED","uriVersion":1,
    "uriTemplate":"sobol://v1/{kind}/{descriptor}",
    "descriptorEncoding":"base64url_no_padding(JCS(ResourceDescriptor)); ID is non-secret and conveys no authority",
    "families":[{"kind":kind,"uriTemplate":"sobol://v1/"+kind+"/{descriptor}",
                 "queryOperation":op,"permission":next(o["neededPermission"] for o in Operations if o["operation"]==op),
                 "subjectRequired":kind not in ("state","attention"),
                 "resourcePayloadSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ResourcePayload"}
                for kind,op in resource_to_op.items()],
    "read":{"method":"resources/read","profile":"Sobol no-interaction; no sampling/elicitation or continuation input responses",
            "schemaBoundary":"References describe JSON-RPC params/result, not the enclosing jsonrpc/id/method message. Native T3 owns framing and errors.",
            "domainInputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ResourceReadInput",
            "domainOutputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ResourceReadResult",
            "decodedTextSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ResourcePayload",
            "modern":{"protocol":"2026-07-28","inputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ModernResourceReadInput",
                      "outputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ModernResourceReadResult"},
            "legacy":{"protocol":"2025-06-18","inputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/LegacyResourceReadInput",
                      "outputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/LegacyResourceReadResult"}},
    "subscriptions":{
        "capabilityPolicy":"Advertise only modes actually implemented and authorized for the negotiated native protocol. No claim of GET SSE.",
        "modern":{"protocol":"2026-07-28","method":"subscriptions/listen","transport":"SSE response to POST",
                  "inputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ModernSubscriptionsListenInput",
                  "acknowledgementMethod":"notifications/subscriptions/acknowledged",
                  "acknowledgementSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ModernSubscriptionsAcknowledged",
                  "notificationMethod":"notifications/resources/updated",
                  "notificationSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ModernResourceUpdatedNotification",
                  "completionSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/ModernSubscriptionsComplete"},
        "legacy":{"protocol":"2025-06-18","method":"resources/subscribe","inputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/LegacyResourceSubscribeInput",
                  "outputSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/LegacyResourceSubscribeResult",
                  "unsubscribeMethod":"resources/unsubscribe","unsubscribeSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/LegacyResourceUnsubscribeInput",
                  "notificationMethod":"notifications/resources/updated",
                  "notificationSchemaRef":"sobol-office-mcp-v1.schema.json#/$defs/LegacyResourceUpdatedNotification"},
        "exactUriMatching":True,"maximumSubscriptionsPerBinding":16,"nativeGetSseAvailable":False,
        "binding":{"trustedFields":["authorityId","principalId","providerBindingId","activationGeneration","bindingEpoch","grantEpoch","policyRevision"],
                   "fromModelArguments":False,"recheckOn":["register","notify","read","resume","reconnect"]}
    },
    "cursor":{"source":"events.read","schemaRef":"sobol-office-mcp-v1.schema.json#/$defs/Page",
              "opaque":True,"boundTo":["serverEpoch","bindingEpoch","grantEpoch","scope","readPoint","filters","policyRevision","schemaVersion"],
              "watermarkField":"deliveredThroughCommitSeq","rawNotificationContainsCursor":False},
    "rules":resource_rules
}
(ROOT/"resources.catalog.json").write_text(json.dumps(resources_catalog,ensure_ascii=False,indent=2)+"\n")

schema = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "urn:sobol:office-mcp:v1", "title": "PROPOSED Sobol Office and MCP v1 contract",
    "description": "Design artifact only. It does not claim implementation in sobol5 main or PR14.",
    "$ref": "#/$defs/Request", "$defs": D,
    "x-status": "PROPOSED", "x-response-byte-limit": 65536, "x-input-byte-limit": 65536,
    "x-no-extra-inference": True
}
catalog = {"schemaVersion": SCHEMA_VERSION, "status": "PROPOSED", "transport": {
    "office": "Existing T3 authenticated typed RPC", "mcp": "Existing native T3 /mcp toolkit extension",
    "mcpProtocolVersionsObserved": ["2025-06-18", "2026-07-28"],
    "getSseAvailable": False, "streamingNote": "Use native transport capabilities; no claim of GET SSE. events.read is bounded catch-up/query."
}, "operationCount": len(Operations), "queryCount": sum(o["kind"] == Q for o in Operations),
   "mutationCount": sum(o["kind"] == M for o in Operations), "operations": Operations}
assert len(Operations) == 36 and catalog["queryCount"] == 15 and catalog["mutationCount"] == 21
assert len({o["mcpName"] for o in Operations}) == 36
(ROOT / "sobol-office-mcp-v1.schema.json").write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n")
(ROOT / "mcp-tool-catalog.v1.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n")
def external_schema(definition):
    needed = {}
    def visit(node):
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                if name not in needed:
                    needed[name] = D[name]
                    visit(D[name])
            for value in node.values(): visit(value)
        elif isinstance(node, list):
            for value in node: visit(value)
    root = D[definition]
    visit(root)
    return {"type": "object", **root, "$defs": needed}
wire_tools = []
for op in Operations:
    key = op["operation"].replace(".", "_")
    wire_tools.append({"name": op["mcpName"], "description": "PROPOSED: " + op["summary"] + " " + " ".join(op["restrictions"]),
                      "inputSchema": external_schema("Input_" + key), "outputSchema": external_schema("Output_" + key),
                      "annotations": op["annotations"]})
(ROOT / "mcp-tools.v1.json").write_text(json.dumps({"status": "PROPOSED", "tools": wire_tools}, ensure_ascii=False, indent=2) + "\n")
BT = chr(96)
def code(s):
    return BT+s+BT
lines = [
    "# MCP_TOOL_CATALOG — PROPOSED v1", "",
    "**15 queries + 21 mutations = 36 tools.** These are design names and schemas, not a claim that the endpoints exist today.", "",
    "Extend the existing native T3 /mcp toolkit. Observed protocol versions: 2025-06-18, 2026-07-28. The inspected transport does not expose GET SSE.", "",
    "Office RPC and MCP call one canonical domain service. Tool arguments contain only input; the tool name maps to operation. Caller identity and grants derive from authenticated T3/runtime binding.", "",
    "Permission names below are PROPOSED domain permissions mapped into existing T3 policy; they do not create a separate identity system. Tool annotations never authorize.", "",
    "| MCP tool | Operation | Type | Needed permission | Purpose |", "| --- | --- | --- | --- | --- |"
]
for o in Operations:
    lines.append(f"| {code(o['mcpName'])} | {code(o['operation'])} | {o['kind']} | {code(o['neededPermission'])} | {o['summary']} |")
lines += ["", "## Common envelopes", "",
    "- Query input: {scope, readPoint, args, page?}. readPoint is live, fixed at, or time with at_or_before; success resolves to {branchId, commitSeq, branchRevision}.",
    "- Ordinary mutation input: {requestId, scope, expected:{branchRevision,policyRevision,activationGeneration}, args}.",
    "- organization.create uses BootstrapInput: {requestId,expected:{policyRevision},args:{name,advisorDefinitionRef,initialState:paused}}; no existing scope or caller identity field.",
    "- Receipt: {schemaVersion, operationId, requestId, intentDigest, status, commitSeq, branchRevision, resultRef, error, nextAction, audit, phase}. received is local UI state; accepted is durable.",
    "- Every resultRef includes canonical scope. A bootstrap or fork receipt supplies the new organization/branch IDs; a lost bootstrap ACK recovers by exact original request retry.",
    "- Deduplicate across transports by (authorityId, principalId, requestId). Different canonical intent under the same key returns IDEMPOTENCY_CONFLICT.",
    "- Default page size 50; maximum 200, or 500 for events.read. Inputs and outputs capped at 64 KiB UTF-8 JSON.",
    "- Artifact outputs contain metadata and authorized reference IDs only. Scoped evidence reads reauthorize current grants; generic persistent asset URLs are insufficient.",
    "- Durable commitSeq is distinct from branchRevision. Filtered event gaps are normal; deliveredThroughCommitSeq is the authoritative scan watermark.", "",
    "## Per-tool restrictions", ""]
for o in Operations:
    lines += [f"### {code(o['mcpName'])}", "", f"Input schema: {code(o['inputSchemaRef'])}. Output schema: {code(o['outputSchemaRef'])}.", ""]
    lines += ["- " + r for r in o["restrictions"]]
    lines.append("")
(ROOT.parent / "MCP_TOOL_CATALOG.md").write_text("\n".join(lines) + "\n")
print(json.dumps({"operations":len(Operations),"queries":catalog["queryCount"],"mutations":catalog["mutationCount"],"definitions":len(D)}, ensure_ascii=False))

