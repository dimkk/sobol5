"""Drive an explicitly provisioned, physically running native advisor through its advertised Office tools."""
import contextlib
from dataclasses import dataclass, field
import hashlib
import json
import queue
import re
import threading
import time
import urllib.request

from execution_scenario import observe_settlement
from handoff_host import branch_expected, canonical
from native_mcp import NoRedirect, ProtocolFailure
from office_mcp_scenario import administrative_token, owner_command, request_id
from provider_mcp_scenario import locate_binding, select_office_tool, tool_result
from rendezvous import owner_rpc
from scoped_office_call import applied_request, choose_scoped, failed_scoped_wire


# Only the frozen organizational vocabulary used by the actual advisor trials.
TOOLS = {
    "acceptance.request": ("sobol_acceptance_request", "sobol:acceptance:request"),
    "acceptance.record": ("sobol_acceptance_record", "sobol:acceptance:record"),
    "workOrder.delegate": ("sobol_work_order_delegate", "sobol:work:delegate"),
    "capabilities.get": ("sobol_capabilities_get", "sobol:read"),
    "events.read": ("sobol_events_read", "sobol:history:read"),
    "branch.fork": ("sobol_branch_fork", "sobol:branch:fork"),
    "branch.configure": ("sobol_branch_configure", "sobol:branch:configure"),
    "budget.allocate": ("sobol_budget_allocate", "sobol:budget:allocate"),
    "scope.resume": ("sobol_scope_resume", "sobol:control"),
    "compare": ("sobol_compare", "sobol:history:read"),
    "plan.set": ("sobol_plan_set", "sobol:work:write"),
    "workOrder.update": ("sobol_work_order_update", "sobol:work:write"),
    "operation.get": ("sobol_operation_get", "sobol:read"),
    "organization.get": ("sobol_organization_get", "sobol:read"),
    "entity.get": ("sobol_entity_get", "sobol:read"),
    "branches.list": ("sobol_branches_list", "sobol:history:read"),
    "resources.get": ("sobol_resources_get", "sobol:resources:read"),
}
MUTATIONS = {"acceptance.request", "acceptance.record", "workOrder.delegate", "branch.fork", "branch.configure", "budget.allocate", "scope.resume", "plan.set", "workOrder.update"}


def wire_value(content, mutation):
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return None
    if isinstance(content, dict):
        if mutation and {"status","operationId","requestId","intentDigest","audit"} <= content.keys():
            return content
        if not mutation and isinstance(content.get("data"), dict) and isinstance(content.get("readPoint"), dict):
            return content
        if isinstance(content.get("error"), dict) and "code" in content["error"]:
            return content
        children = content.values()
    elif isinstance(content, list):
        children = content
    else:
        return None
    for child in children:
        value = wire_value(child, mutation)
        if value is not None:
            return value
    return None


def mutation_delivery(request, selected, call_id, receipt, operation):
    messages = request["messages"]
    issuer, result = messages[-2:]
    calls = [c for c in issuer.get("tool_calls", []) if c.get("id") == call_id]
    if (issuer.get("role") != "assistant" or result.get("role") != "tool" or result.get("tool_call_id") != call_id
            or len(calls) != 1 or calls[0]["function"]["name"] != "execute" or selected["name"] != "execute"):
        raise AssertionError("guardian's paid POST lacks the native execute immediately preceding its receipt")
    raw_args = calls[0]["function"]["arguments"]
    raw = result.get("content")
    if ((receipt.get("audit") or {}).get("operation") != operation or json.loads(raw_args) != selected["arguments"]
            or not isinstance(raw, str) or json.loads(raw) != receipt):
        raise AssertionError("physical native tool result differs from its acknowledged operation")
    return {"issuer": {"role": issuer["role"], "toolCallId": call_id, "toolName": "execute",
                       "argumentsSha256": hashlib.sha256(raw_args.encode()).hexdigest()},
            "result": {"role": result["role"], "toolCallId": call_id, "content": raw,
                       "contentSha256": hashlib.sha256(raw.encode()).hexdigest()}}


def scope_resume_delivery(request, selected, call_id, receipt):
    return mutation_delivery(request, selected, call_id, receipt, "scope.resume")


@dataclass
class Step:
    operation: str
    payload: dict
    discard: bool
    guard: dict | None = None
    sealed_retry_id: str | None = None
    rejected_commands: list = field(default_factory=list)
    actual_request: dict | None = None
    event: threading.Event = field(default_factory=threading.Event)
    selected: dict | None = None
    value: dict | None = None
    error: Exception | None = None


class NativeOfficeActor:
    def __init__(self, witness):
        self.witness = witness
        self.queue = queue.Queue(maxsize=1)
        self.ready, self.ended = threading.Event(), threading.Event()
        self.serial = threading.Lock()
        self.inflight = None
        self.failure = None
        self.retain_paid_tool_result = False
        self.calls = []
        self.grants = []
        self.binding = {}
        self.scope = None
        self.workspace_scope = None
        self.settlement = None
        self._provision = None

    def _change(self, operation, scope, permissions, observed_policy=None):
        rights = sorted(set(permissions))
        allowed = {entry[1] for entry in TOOLS.values()}
        if not rights or any(p not in allowed and not re.fullmatch(r"sobol:model:select:t3\.[a-f0-9]{64}", p) for p in rights):
            raise ValueError("unknown advisor qualification permission")
        reply = self._provision(operation, scope, rights, observed_policy)
        self.grants.append({"operation": operation, "scope": scope, "permissions": rights, "commitSeq": reply["commitSeq"]})
        return reply

    def grant(self, scope, permissions, *, observed_policy=None):
        return self._change("control.grant", scope, permissions, observed_policy)

    def revoke(self, scope, permissions):
        return self._change("control.revoke", scope, permissions)

    def call(self, operation, payload, *, discard_result=False, timeout=90):
        return self._invoke(operation, payload, discard_result, timeout).value

    def call_fresh(self, operation, payload, *, guard_scope=None, timeout=90):
        """Issue a new conditional intent. Replay the returned exact request with call()."""
        if operation not in MUTATIONS or not getattr(self.witness, "managed_office_code_mode", False):
            raise ValueError("conditional native calls require a managed Office Code Mode registration")
        step = self._invoke(operation, payload, False, timeout, payload["scope"] if guard_scope is None else guard_scope)
        if not step.actual_request:
            raise AssertionError("native writer supplied no verifiable conditional intent")
        return step.actual_request, step.value

    def call_sealed_review(self, payload, *, timeout=90):
        if not getattr(self.witness, "managed_office_code_mode", False):
            return payload, self.call("acceptance.record", payload, timeout=timeout), []
        step = self._invoke("acceptance.record", payload, False, timeout, sealed_retry_id=request_id())
        return step.actual_request, step.value, step.rejected_commands

    def discard_fork_at_model(self, payload, *, timeout=90):
        """Exercise post-delivery recovery while the distinct transparent F-07 transport is outstanding."""
        if not getattr(self.witness, "managed_office_code_mode", False):
            raise ValueError("a fresh native fork needs the issued Code Mode registration")
        self._invoke("branch.fork", payload, True, timeout, payload["scope"])
        return self.calls[-1]

    def _invoke(self, operation, payload, discard_result, timeout, guard=None, *, sealed_retry_id=None):
        if operation not in TOOLS:
            raise ValueError("unknown advisor qualification operation")
        if not isinstance(payload.get("scope"), dict) or operation in MUTATIONS and not payload.get("requestId"):
            raise ValueError("advisor calls require an explicit scope and stable mutation identity")
        with self.serial:
            if self.failure:
                raise self.failure
            step = Step(operation, payload, discard_result, guard, sealed_retry_id)
            self.queue.put(step, timeout=timeout)
            if not step.event.wait(timeout):
                raise TimeoutError("physical advisor tool did not return to its model")
            if step.error:
                raise step.error
            return step

    def answer(self, request, ordinal):
        current = self.inflight
        try:
            if current is not None:
                call_id, content = tool_result(request, current.selected)
                if any(c["toolCallId"] == call_id for c in self.calls):
                    raise AssertionError("native advisor reused a physical tool-call ID")
                evidence = {"operation": current.operation, "toolCallId": call_id,
                            "inputSha256": hashlib.sha256(canonical(current.payload)).hexdigest(),
                            "physicalRequestSha256": self.witness.request_digests[ordinal-1],
                            "discardedAtModel": current.discard}
                if not current.discard:
                    issued = current.payload
                    if current.sealed_retry_id is not None:
                        from sealed_review_call import review_response
                        issued, value, current.rejected_commands = review_response(
                            content, issued, current.sealed_retry_id, self.binding["threadId"])
                        evidence["sealedWire"] = content
                        evidence["sealedWireSha256"] = hashlib.sha256(content.encode()).hexdigest()
                    else:
                        value = wire_value(content, current.operation in MUTATIONS)
                    if value is None and current.selected["name"] == "execute" and current.operation in MUTATIONS:
                        value = failed_scoped_wire(content, current.operation, current.payload.get("requestId"))
                    if value is None:
                        text = json.dumps(content, ensure_ascii=False)
                        code = next((c for c in ("FORBIDDEN","BINDING_STALE","STALE_REVISION","SCOPE_MISMATCH",
                                                  "UNSUPPORTED_CAPABILITY","NOT_FOUND") if c in text), None)
                        if not code:
                            raise AssertionError("advisor received no recognizable native Office wire value")
                        current.error = ProtocolFailure("native advisor refused the call: " + code)
                        evidence["denial"] = code
                    else:
                        if current.operation in MUTATIONS and (value.get("requestId") != issued["requestId"]
                                or (value.get("audit") or {}).get("channel") != "mcp"):
                            raise AssertionError("mutation result does not identify the provider's native Office call")
                        if current.selected["name"] == "execute" and current.operation in MUTATIONS:
                            current.actual_request = applied_request(current.operation, issued, value,
                                                                     fresh=current.guard is not None,
                                                                     thread_id=self.binding["threadId"])
                            evidence["inputSha256"] = hashlib.sha256(canonical(current.actual_request)).hexdigest()
                            if current.guard is not None:
                                evidence["guardScope"] = current.guard
                                evidence["expected"] = current.actual_request["expected"]
                        if current.guard is not None and current.operation == "scope.resume" and value.get("status") in {"accepted","succeeded"}:
                            evidence["scopeResumeDelivery"] = scope_resume_delivery(request, current.selected, call_id, value)
                        if self.retain_paid_tool_result and current.guard is not None:
                            evidence["modelRoleToolContent"] = content
                        current.value = value
                        evidence["resultSha256"] = hashlib.sha256(canonical(value)).hexdigest()
                elif current.operation == "branch.fork":
                    delivered = wire_value(content, True)
                    if isinstance(delivered, dict) and delivered.get("status") == "succeeded":
                        try:
                            evidence["forkModelDelivery"] = mutation_delivery(request, current.selected, call_id, delivered, "branch.fork")
                        except (AssertionError, KeyError, TypeError, ValueError):
                            evidence["forkModelDeliveryVerified"] = False
                self.calls.append(evidence)
                self.inflight = None
                current.event.set()
            self.ready.set()
            # The deterministic provider never selects a command on its own. The
            # test may perform independent observations while this HTTP request waits.
            current = self.queue.get(timeout=180)
            if current is None:
                self.ended.set()
                return self.witness.response
            self.inflight = current
            tool = TOOLS[current.operation][0]
            if current.sealed_retry_id is not None:
                from sealed_review_call import select_review
                current.selected = select_review(request, current.payload, current.sealed_retry_id, self.binding["threadId"])
            elif getattr(self.witness, "managed_office_code_mode", False):
                offered = {entry.get("function", {}).get("name", "") for entry in request.get("tools", [])}
                direct = any(name == tool or name.endswith("_" + tool) for name in offered)
                if current.guard is not None or not direct:
                    current.selected = choose_scoped(request, current.operation, tool, current.payload,
                                                     current.operation in MUTATIONS, current.guard)
                else:
                    current.selected = select_office_tool(request, tool, current.payload)
            else:
                current.selected = select_office_tool(request, tool, current.payload)
            return current.selected
        except Exception as error:
            self.failure = error
            if current is not None:
                current.error = error
                current.event.set()
            self.ready.set()
            self.ended.set()
            return self.witness.response


@contextlib.contextmanager
def native_office_actor(args, origin, bootstrap, database, witness, current_scope, role="advisor", *, assignment=None, physical_witness=None, expected_instance="opencode"):
    """Open a paid native order or use assignment={scope,workOrderId,start}; start returns its activation receipt.

    Grants are always resolved by the installed owner service. A string role
    labels the test order and confers no Sobol principal or scope.
    """
    if role not in {"advisor","coordinator","keeper","review-finalizer"}:
        raise ValueError("unknown native Office qualification role")
    actor = NativeOfficeActor(witness)
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    administrative = administrative_token(origin, bootstrap, http)
    def owner(kind, op, payload):
        return owner_rpc(args, origin, bootstrap, kind, op, payload)
    def read(op, scope, point=None, arguments=None):
        return owner("Query",op,{"scope": scope, "readPoint": point or {"mode":"live"}, "args": arguments or {}})
    def write(op, scope, arguments):
        r=owner("Command",op,{"requestId":request_id(), "scope":scope, "expected":branch_expected(read,scope),"args":arguments})
        if r.get("status") not in {"succeeded","accepted","running"}:
            raise AssertionError("owner could not prepare a funded native advisor: " + str((r.get("error") or {}).get("code")))
        return r
    if assignment is None:
        definition = {"id": "native-" + role, "digest": "sha256:" + hashlib.sha256(("external-test-" + role).encode()).hexdigest()}
        scope = {**current_scope, "rootId": None, "extent": "subtree"}
        organization = read("organization.get",scope)["data"]
        if role == "advisor" and not organization["advisorId"]:
            raise AssertionError("organization has no canonical advisor assignee")
        drafted = write("workOrder.create", scope, {"title":"Witness one funded native " + role, "description":witness.prompt,
                  "priority":"normal","assigneeId":organization["advisorId"] if role == "advisor" else None,
                  "parentWorkOrderId":None,
                  "criteria":{"kind":"draft","draft":{"items":[{"id":"native-evidence","description":"Record actual authorized Office calls",
                  "verification":{"kind":"test","instruction":"Correlate physical provider requests with native receipts"},"required":True}]}}})
        order = drafted["resultRef"]["id"]
        order_scope = {**scope, "rootId": order}
        owner_command(origin,administrative,http,{"op":"control.fund","requestId":request_id(),"scope":order_scope,
                      "expected":branch_expected(read,order_scope),"authorizationRef":definition,
                      "amount":{"money":{"currency":"XTS","minorUnits":100000},"tokens":100000,"wallTimeMs":None},
                      "tariff":{"inputTokenMinorUnits":1,"outputTokenMinorUnits":4}})
        def start():
            write("scope.pause",order_scope,{"reason":"Fence only the new paid advisor order before its explicit activation"})
            return write("scope.resume",order_scope,{"reason":"Begin the independently funded native " + role})
    else:
        scope, order, start = assignment["scope"], assignment["workOrderId"], assignment["start"]
    actor.scope, actor.workspace_scope = {**scope,"rootId":order}, scope
    if order in witness.routes:
        raise ValueError("the real native order already has an active witness")
    if physical_witness is not None and (physical_witness.work_order != order or physical_witness.provider is not witness
                                         or physical_witness.database != database):
        raise ValueError("physical receiver belongs to a different work order or installation")
    actor.retain_paid_tool_result = physical_witness is not None
    witness.routes[order] = physical_witness.receive(actor.answer) if physical_witness is not None else actor.answer
    try:
        activation = start()
        if not actor.ready.wait(100):
            raise TimeoutError("the funded advisor did not reach its actual T3 model")
        if actor.failure:
            raise actor.failure
        actor.binding = locate_binding(args,origin,bootstrap,read,scope,order,expected_instance=expected_instance)
        def provision(op, target_scope, rights, observed_policy):
            # A revalidation is conditional on the cut where the right was seen.
            # Re-reading here could accidentally restore a concurrent revocation.
            revision = (read("capabilities.get",scope)["data"]["policyRevision"]
                        if observed_policy is None else observed_policy)
            id_ = request_id()
            result = owner_command(origin,administrative,http,{"op":op,"requestId":id_,"expected":{"policyRevision":revision},
                 "scope":target_scope,"target":{k:actor.binding[k] for k in ("threadId","providerInstanceId","providerSessionId")},
                 "permissions":rights})
            if result.get("requestId") != id_ or result.get("policyRevision",-1) < revision or not result.get("commitSeq"):
                raise AssertionError("native owner did not commit this exact live advisor grant")
            return result
        actor._provision = provision
        yield actor
    finally:
        if not actor.ended.is_set():
            try:
                actor.queue.put(None, timeout=4)
            except queue.Full:
                pass
            actor.ended.wait(8)
        witness.routes.pop(order,None)
    if actor.failure:
        raise actor.failure
    result=observe_settlement(database,order,activation["operationId"],time.monotonic()+90,require_seal=True)
    if (result["run"],result["attempt"],result["native_session"],result["provider_session"]) != (
            actor.binding["runId"],actor.binding["attemptId"],actor.binding["nativeSessionId"],actor.binding["providerSessionId"]):
        raise AssertionError("finished advisor execution differs from its captured live authority")
    actor.settlement={"runId":result["run"],"attemptId":result["attempt"],"nativeSessionId":result["native_session"],
                      "providerSessionId":result["provider_session"]}
