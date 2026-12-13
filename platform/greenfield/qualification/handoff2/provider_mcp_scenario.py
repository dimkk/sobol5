"""An installed stock OpenCode worker invokes T3 MCP before and after owner revocation."""
import hashlib
import json
import threading
import time
import urllib.request

from execution_scenario import observe_settlement
from handoff_host import branch_expected, canonical
from native_mcp import NoRedirect
from office_mcp_scenario import administrative_token, owner_command, request_id
from rendezvous import owner_rpc, public_rpc
from scoped_office_call import bound_read_denial, choose_scoped


def select_office_tool(request, name, arguments):
    if not name.startswith("sobol_"):
        raise ValueError("qualification routes only native Sobol calls")
    names = [tool.get("function", {}).get("name", "") for tool in request.get("tools", [])]
    def select(name):
        matched = [offered for offered in names if offered == name or offered.endswith("_" + name)]
        if len(matched) > 1:
            raise AssertionError("ambiguous native MCP tool registration")
        return matched[0] if matched else None
    direct = select(name)
    if direct:
        return {"name": direct, "arguments": arguments}
    # Stock providers with frozen catalogs advertise T3's official deferred
    # tool invocation. The final tool is still the native Sobol handler.
    proxy = select("tool_call")
    if proxy:
        return {"name": proxy, "arguments": {"name": name, "arguments": arguments}}
    raise AssertionError("the registered OpenCode model received no callable native Sobol tool")


def tool_result(request, selected):
    messages = request.get("messages", [])
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if message.get("role") != "tool":
            continue
        call_id = message.get("tool_call_id")
        if not isinstance(call_id, str) or not call_id:
            raise AssertionError("unaligned model tool result")
        calls = (call for prior in reversed(messages[:index]) if prior.get("role") == "assistant"
                 for call in prior.get("tool_calls", []) if call.get("id") == call_id)
        call = next(calls, {}).get("function", {})
        if call.get("name") != selected["name"] or json.loads(call.get("arguments", "null")) != selected["arguments"]:
            raise AssertionError("physical result is not linked to the requested native tool and arguments")
        return call_id, message.get("content")
    raise AssertionError("stock engine did not return a model-visible MCP tool result")


def resource_value(value):
    """Walk native content blocks; accept a complete query result, never an assistant echo."""
    if isinstance(value, dict):
        if isinstance(value.get("data"), dict) and isinstance(value.get("readPoint"), dict):
            return value
        children = value.values()
    elif isinstance(value, list):
        children = value
    elif isinstance(value, str):
        try:
            children = [json.loads(value)]
        except ValueError:
            return None
    else:
        return None
    for item in children:
        result = resource_value(item)
        if result is not None:
            return result
    return None


def locate_binding(args, origin, bootstrap, read, scope, order, *, expected_instance="opencode"):
    # Pin this before observing runtime state. A sibling's active thread is
    # never evidence for this actor, including on an alternate model branch.
    if expected_instance not in ("opencode", "opencode_alt"):
        raise ValueError("unexpected fixture provider instance")
    until = time.monotonic() + 40
    while time.monotonic() < until:
        entity = read("entity.get", scope, arguments={"entityId": order})["data"]["entity"]
        thread_id, native_id = entity["runtimeId"], entity["nativeSessionId"]
        if not thread_id or not native_id:
            time.sleep(.2)
            continue
        record = public_rpc(args, origin, bootstrap, "orchestration.getThreadProjection", {"threadId": thread_id})
        providers = [p for p in record["providerThreads"] if p["id"] == record["thread"].get("activeProviderThreadId")
                     and p["appThreadId"] == thread_id and p["status"] == "active" and p["ownerNodeId"] is None
                     and p["providerInstanceId"] == expected_instance and p["providerSessionId"]
                     and (p["nativeThreadRef"] or {}).get("strength") == "strong"
                     and (p["nativeThreadRef"] or {}).get("nativeId") == native_id]
        if len(providers) != 1:
            time.sleep(.2)
            continue
        provider = providers[0]
        running = [(r["id"], a["id"]) for r in record["runs"] if r["status"] == "running" and r["threadId"] == thread_id
                   for a in record["attempts"] if a["id"] == r["activeAttemptId"] and a["runId"] == r["id"]
                   and a["status"] == "running" and a["providerThreadId"] == provider["id"]]
        if len(running) != 1:
            time.sleep(.2)
            continue
        return {"threadId": thread_id, "providerInstanceId": expected_instance, "providerSessionId": provider["providerSessionId"],
                "nativeSessionId": native_id, "runId": running[0][0], "attemptId": running[0][1], "originId": entity["originId"]}
    raise TimeoutError("owner-visible running native turn did not acquire one strong provider binding")


def prepare_provider_fork(opened, selection, read, write, fund):
    source = opened["resultRef"]["scope"]
    at = {"mode": "at", "branchId": source["branchId"], "commitSeq": opened["commitSeq"]}
    checkpoint = write("checkpoint.create", source, {
        "fromReadPoint": at, "continuation": "portable", "closureRequired": True,
        "label": "Provider MCP source",
    })
    if checkpoint["status"] != "succeeded" or checkpoint["resultRef"]["kind"] != "checkpoint":
        raise AssertionError("provider source checkpoint was not committed")
    ref = {key: checkpoint["resultRef"][key] for key in ("id", "digest")}
    fork = write("branch.fork", source, {
        "checkpointRef": ref, "name": "Provider MCP execution", "initialState": "paused",
        "continuation": "portable",
    })
    child = fork["resultRef"]["scope"]
    if (fork["status"] != "succeeded" or child["organizationId"] != source["organizationId"]
            or child["branchId"] == source["branchId"]):
        raise AssertionError("provider qualification did not receive a distinct fork of its organization")
    if selection not in read("capabilities.get", child)["data"]["allowedModelIds"]:
        raise AssertionError("registered deterministic selection is unavailable")
    configured = write("branch.configure", child, {"targetBranchId": child["branchId"], "modelId": selection})
    amount = {"money": {"currency": "XTS", "minorUnits": 100000}, "tokens": 100000, "wallTimeMs": None}
    opening = fund(source, amount)
    allocated = write("budget.allocate", source, {
        "sourceScope": source, "sourceBudgetId": opening["budgetId"], "sourceBudgetRevision": opening["budgetRevision"],
        "targetScope": child, "targetExpected": branch_expected(read, child), "amount": amount,
    })
    if configured["status"] != "succeeded" or allocated["status"] != "succeeded":
        raise AssertionError("native provider configuration and funding must both be committed")
    return child, {"phase": "provider-mcp-configured-paused-fork", "source": source, "sourceCut": at,
                   "checkpoint": ref, "fork": child, "modelId": selection, "configuration": configured["operationId"],
                   "sourceBudget": opening["budgetId"], "allocation": allocated["operationId"]}


def exercise_bound_provider(args, origin, bootstrap, database, witness, previous_scope):
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    admin = administrative_token(origin, bootstrap, http)
    def domain(kind, operation, payload):
        return owner_rpc(args, origin, bootstrap, kind, operation, payload)
    def read(operation, scope, point=None, arguments=None):
        return domain("Query", operation, {"scope": scope, "readPoint": point or {"mode": "live"}, "args": arguments or {}})
    def write(operation, scope, arguments):
        receipt = domain("Command", operation, {"scope": scope, "expected": branch_expected(read, scope),
                                                "requestId": request_id(), "args": arguments})
        if receipt["status"] not in ("accepted", "running", "succeeded"):
            raise AssertionError(operation + " rejected: " + str((receipt.get("error") or {}).get("code")))
        return receipt
    previous = read("capabilities.get", previous_scope)["data"]
    definition = {"id": "provider-bound-reader", "digest": "sha256:" + hashlib.sha256(b"bound-reader").hexdigest()}
    opened = domain("Command", "organization.create", {"requestId": request_id(), "expected": {"policyRevision": previous["policyRevision"]},
             "args": {"name": "Provider MCP qualification", "initialState": "paused", "advisorDefinitionRef": definition}})
    if opened["status"] != "succeeded":
        raise AssertionError("provider qualification could not create its source organization")
    def fund(source, amount):
        return owner_command(origin, admin, http, {
            "op": "control.fund", "requestId": request_id(), "scope": source, "expected": branch_expected(read, source),
            "authorizationRef": {"id": "provider-mcp-witness", "digest": definition["digest"]}, "amount": amount,
            "tariff": {"inputTokenMinorUnits": 1, "outputTokenMinorUnits": 4},
        })
    selection = "t3." + hashlib.sha256(canonical(["opencode", witness.selection])).hexdigest()
    scope, preparation = prepare_provider_fork(opened, selection, read, write, fund)
    args.verified.append(preparation)
    title = "Private provider-MCP work " + request_id()
    draft = write("workOrder.create", scope, {"title": title, "description": witness.prompt,
          "criteria": {"kind": "draft", "draft": {"items": [{"id": "bound-read", "description": "Complete a scoped native read and observe revocation",
                   "verification": {"kind": "test", "instruction": "Correlate two real tool results with one native attempt"}, "required": True}]}},
          "priority": "normal", "assigneeId": None, "parentWorkOrderId": None})
    order = draft["resultRef"]["id"]
    subtree = {**scope, "rootId": order}
    arguments = {"scope": subtree, "readPoint": {"mode": "live"}, "args": {"entityId": order}}
    binding, proof, requests, failures = {}, {}, [], []
    completed = threading.Event()

    def change(op):
        policy = read("capabilities.get", scope)["data"]["policyRevision"]
        request = {"op": op, "requestId": request_id(), "scope": subtree, "expected": {"policyRevision": policy},
                   "target": {k: binding[k] for k in ("threadId", "providerInstanceId", "providerSessionId")},
                   "permissions": ["sobol:read"]}
        receipt = owner_command(origin, admin, http, request)
        if receipt["requestId"] != request["requestId"] or receipt["policyRevision"] <= policy:
            raise AssertionError("owner did not commit the binding-specific grant transition")
        return receipt

    def select_read(request):
        if getattr(witness, "managed_office_code_mode", False):
            return choose_scoped(request, "entity.get", "sobol_entity_get", arguments, mutation=False, bound_read=True)
        return select_office_tool(request, "sobol_entity_get", arguments)

    def model(request, ordinal):
        try:
            requests.append(ordinal)
            if len(requests) == 1:
                binding.update(locate_binding(args, origin, bootstrap, read, scope, order))
                proof["grant"] = change("control.grant")
                proof["chosen"] = select_read(request)
                return proof["chosen"]
            call, content = tool_result(request, proof["chosen"])
            if len(requests) == 2:
                value = resource_value(content)
                entity = value["data"]["entity"] if value else {}
                if (entity.get("id") != order or entity.get("title") != title or entity.get("originId") != binding["originId"]
                    or entity.get("runtimeId") != binding["threadId"] or entity.get("nativeSessionId") != binding["nativeSessionId"]
                    or value["readPoint"]["branchId"] != scope["branchId"]):
                    raise AssertionError("physical provider read does not match its scoped native order and live owner projection")
                proof["allowedCall"] = call
                proof["readDigest"] = hashlib.sha256(canonical(value)).hexdigest()
                proof["revoke"] = change("control.revoke")
                if select_read(request) != proof["chosen"]:
                    raise AssertionError("OpenCode removed or remapped the native tool mid-turn")
                return proof["chosen"]
            if len(requests) != 3 or call == proof["allowedCall"]:
                raise AssertionError("unexpected native attempt or previously cached tool response")
            text = json.dumps(content, ensure_ascii=False)
            if getattr(witness, "managed_office_code_mode", False):
                code = bound_read_denial(content)
            else:
                code = next((value for value in ("FORBIDDEN", "BINDING_STALE") if value in text), None)
            if not code or title in text or binding["originId"] in text or resource_value(content):
                raise AssertionError("withdrawn binding retained data or returned an unclassified failure")
            proof["deniedCall"], proof["denial"] = call, code
            completed.set()
            return witness.response
        except BaseException as exc:
            failures.append(exc)
            completed.set()
            return witness.response

    witness.routes[order] = model
    try:
        activation = write("scope.resume", scope, {"reason": "Exercise the native stock provider and its current MCP grant"})
        if not completed.wait(150):
            raise TimeoutError("stock OpenCode did not complete both provider-bound MCP requests")
        if failures:
            raise failures[0]
        settled = observe_settlement(database, order, activation["operationId"], time.monotonic() + 120)
        if (settled["run"], settled["attempt"], settled["native_session"], settled["provider_session"]) != (
                binding["runId"], binding["attemptId"], binding["nativeSessionId"], binding["providerSessionId"]):
            raise AssertionError("authorized reads and settled native execution name different attempts")
        if len(requests) != 3 or len(set(requests)) != 3:
            raise AssertionError("unexpected number of physical provider completions")
        return {"phase": "installed-stock-provider-native-mcp", "workOrderId": order,
                "runtimeId": binding["threadId"], "runId": binding["runId"], "attemptId": binding["attemptId"],
                "nativeSessionId": binding["nativeSessionId"], "providerSessionId": binding["providerSessionId"],
                "grantOperationId": proof["grant"]["operationId"], "revokeOperationId": proof["revoke"]["operationId"],
                "tool": proof["chosen"]["name"], "readDigest": proof["readDigest"], "denial": proof["denial"],
                "allowedToolCallId": proof["allowedCall"], "deniedToolCallId": proof["deniedCall"],
                "modelRequestSha256": [witness.request_digests[i - 1] for i in requests]}
    finally:
        witness.routes.pop(order, None)
