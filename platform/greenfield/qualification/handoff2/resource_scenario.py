"""Black-box scope and directed-MCP checks against an extracted running installation."""
import base64
import contextlib
import hashlib
import json
import queue
import re
import threading
import time
import urllib.request
from uuid import uuid4

from native_mcp import ProtocolFailure


VERSION = "2026-07-28"
META = "io.modelcontextprotocol/"
FAMILIES = {
    "state": ("sobol_organization_get", None),
    "attention": ("sobol_attention_list", None),
    "entity": ("sobol_entity_get", "entityId"),
    "operation": ("sobol_operation_get", "operationId"),
    "checkpoint": ("sobol_checkpoints_list", "checkpointId"),
    "acceptance": ("sobol_acceptance_get", "acceptanceId"),
    "artifact": ("sobol_artifact_get", "artifactRef"),
}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def descriptor(scope, kind, subject, point=None):
    return {"kind": kind, "scope": scope, "readPoint": point or {"mode": "live"}, "subjectId": subject}


def address(desc):
    token = base64.urlsafe_b64encode(canonical(desc)).rstrip(b"=").decode("ascii")
    return "sobol://v1/" + desc["kind"] + "/" + token


def read(mcp, desc):
    uri = address(desc)
    result = mcp.post("resources/read", {"uri": uri})
    items = result.get("contents", [])
    if (len(items) != 1 or set(items[0]) != {"uri", "mimeType", "text"} or items[0].get("uri") != uri
            or items[0].get("mimeType") != "application/json"):
        raise AssertionError("native MCP read returned a different resource or media type")
    value = json.loads(items[0]["text"])
    if set(value) != {"descriptor", "kind", "snapshot"} or value["descriptor"] != desc or value["kind"] != desc["kind"]:
        raise AssertionError("resource identity changed in transit")
    snapshot = value["snapshot"]
    if not isinstance(snapshot.get("data"), dict) or snapshot["readPoint"]["branchId"] != desc["scope"]["branchId"]:
        raise AssertionError("resource yielded an invalid or cross-branch snapshot")
    return snapshot


def resolved_pages(mcp, desc, first, traces):
    """Use each issued cursor with its original mode, scope and principal until the last page."""
    if desc["kind"] not in ("state", "attention"):
        return [first]
    field = "entities" if desc["kind"] == "state" else "items"
    tool = FAMILIES[desc["kind"]][0]
    snapshot = first
    seen = set()
    pages = []
    while True:
        page = snapshot["page"]
        items = snapshot["data"][field]
        keys = [item["id"] for item in items]
        if (snapshot["readPoint"] != first["readPoint"] or snapshot["coverage"] != first["coverage"]
                or page["returned"] != len(items) or len(set(keys)) != len(keys) or seen.intersection(keys)):
            raise AssertionError("paged resource repeated items or escaped its cut, coverage or page size")
        seen.update(keys)
        cursor = page["nextCursor"]
        if not page["hasMore"] and cursor is not None:
            raise AssertionError("terminal resource page issued an unexpected continuation")
        # Opaque capabilities expire and bind to the original live or fixed selector.
        # All other response fields and each subsequently resolved page must match.
        pages.append({**snapshot, "page": {k: v for k, v in page.items() if k != "nextCursor"}})
        if not page["hasMore"]:
            return pages
        if not items or not isinstance(cursor, str) or not cursor:
            raise AssertionError("nonterminal resource page cannot be continued")
        query = {"scope": desc["scope"], "readPoint": desc["readPoint"], "args": {}, "page": {"cursor": cursor}}
        snapshot = mcp.call(tool, query)
        traces.append({"operation": tool, "input": query, "output": snapshot})


def fixed_query(mcp, desc, ids, snapshot, initial_pages, evidence):
    kind, scope = desc["kind"], desc["scope"]
    fixed = {"mode": "at", "branchId": scope["branchId"], "commitSeq": snapshot["readPoint"]["commitSeq"]}
    fixed_desc = {**desc, "readPoint": fixed}
    reread = read(mcp, fixed_desc)
    evidence["fixedInitial"][kind] = reread
    traces = evidence["continuations"]
    original = resolved_pages(mcp, desc, snapshot, traces)
    initial_pages[kind] = resolved_pages(mcp, fixed_desc, reread, traces)
    if initial_pages[kind] != original:
        raise AssertionError("a fixed resource read did not reproduce data and coverage at its returned cut")
    tool, key = FAMILIES[kind]
    query = {"scope": scope, "readPoint": fixed, "args": {} if key is None or kind == "checkpoint" else {key: ids[key]}}
    if kind != "checkpoint":
        public = mcp.call(tool, query)
        evidence["publicFixedReads"][kind] = {"operation": tool, "input": query, "output": public}
        if resolved_pages(mcp, fixed_desc, public, traces) != initial_pages[kind]:
            raise AssertionError(f"{kind} disagrees with the public Office operation on the same read point")
    else:
        cursor = None
        seen = set()
        while True:
            page = {"limit": 25}
            if cursor is not None:
                page["cursor"] = cursor
            public = mcp.call(tool, {**query, "page": page})
            match = [c for c in public["data"]["items"] if c["id"] == ids["checkpointId"]]
            if match:
                if len(match) != 1 or match[0] != reread["data"]["checkpoint"]:
                    raise AssertionError("checkpoint descriptor differs from its public history record")
                break
            cursor = public["page"]["nextCursor"]
            if not cursor or cursor in seen:
                raise AssertionError("checkpoint missing from independently paged fixed history")
            seen.add(cursor)
    if kind == "artifact":
        artifact = reread["data"]["artifact"]
        if (artifact["digest"] != ids["artifactRef"]["digest"] or artifact["availability"] != "available"
                or ids.get("acceptanceId") and ids["acceptanceId"] not in artifact["acceptanceIds"]):
            raise AssertionError("resource did not resolve the produced, immutable physical object")
    if kind == "acceptance":
        acceptance = reread["data"]["decision"]
        if (acceptance["mode"], acceptance["decision"], acceptance["independence"]) != ("independent", "accepted", "verified"):
            raise AssertionError("resource is not an independently verified acceptance record")
        if (acceptance["artifactRef"] != ids["artifactRef"] or not acceptance["validForReadPoint"]
                or acceptance["reviewWorkOrderId"] == acceptance["producerWorkOrderId"]
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", acceptance["evidenceRef"]["digest"])):
            raise AssertionError("review record does not bind independent frozen evidence to the produced asset")
    return fixed_desc


def assert_hidden(mcp, desc):
    request_id = str(uuid4())
    request = urllib.request.Request(mcp.url, data=canonical({"jsonrpc": "2.0", "id": request_id,
              "method": "resources/read", "params": {"uri": address(desc)}}), headers={
              "Accept": "application/json, text/event-stream", "Content-Type": "application/json",
              "Authorization": "Bearer " + mcp.token, "Mcp-Session-Id": mcp.session, "Mcp-Protocol-Version": mcp.protocol})
    with mcp.http.open(request, timeout=20) as reply:
        raw = reply.read(65537)
        if len(raw) > 65536:
            raise AssertionError("resource denial exceeded its wire budget")
        if reply.headers.get_content_type() == "application/json":
            packets = [json.loads(raw)]
        elif reply.headers.get_content_type() == "text/event-stream":
            packets = [json.loads(line[5:].strip()) for line in raw.splitlines() if line.startswith(b"data:")]
        else:
            raise AssertionError("unexpected media type for a native resource denial")
    if len(packets) != 1:
        raise AssertionError("resource denial emitted unsolicited packets")
    packet = packets[0]
    if set(packet) != {"jsonrpc", "id", "error"} or packet["id"] != request_id or packet["jsonrpc"] != "2.0":
        raise AssertionError("resource denial returned data or lost its request binding")
    error = packet["error"]
    safe = {"FORBIDDEN", "NOT_FOUND", "BINDING_STALE", "RESOURCE_UNAVAILABLE"}
    if (set(error) - {"code", "message", "data"} or not isinstance(error.get("code"), int)
            or error["code"] >= 0 or error.get("message") not in safe
            or error.get("data") not in (None, {"code": error["message"]})):
        raise AssertionError("resource denial exposed details outside its permitted error vocabulary")
    return {"descriptor": desc, "requestId": request_id, "response": packet}


@contextlib.contextmanager
def listen(mcp, uris):
    subscription_id = str(uuid4())
    body = {"jsonrpc": "2.0", "id": subscription_id, "method": "subscriptions/listen",
            "params": {"_meta": {META + "protocolVersion": VERSION, META + "clientCapabilities": {},
                                 META + "clientInfo": {"name": "independent-resource-verifier", "version": "1"}},
                       "notifications": {"resourceSubscriptions": uris}}}
    headers = {"Authorization": "Bearer " + mcp.token, "Accept": "application/json, text/event-stream",
               "Content-Type": "application/json", "Mcp-Protocol-Version": VERSION, "Mcp-Method": "subscriptions/listen"}
    request = urllib.request.Request(mcp.url, data=canonical(body), headers=headers)
    inbox = queue.Queue()
    with mcp.http.open(request, timeout=90) as response:
        if response.headers.get_content_type() != "text/event-stream":
            raise AssertionError("directed native subscriptions require a framed POST SSE response")
        def capture():
            try:
                data = []
                for raw in response:
                    line = raw.decode("utf-8").rstrip("\r\n")
                    if line.startswith("data:"):
                        data.append(line[5:].lstrip(" "))
                    elif not line and data:
                        message = json.loads("\n".join(data))
                        inbox.put(message)
                        if message.get("id") == subscription_id:
                            return
                        data = []
                raise ProtocolFailure("native stream ended without its completion")
            except Exception as exc:
                inbox.put(exc)
        worker = threading.Thread(target=capture, name="mcp-directed-resource-events", daemon=True)
        worker.start()
        def take(timeout=30):
            try:
                m = inbox.get(timeout=timeout)
            except queue.Empty as exc:
                raise TimeoutError("native directed resource event did not arrive") from exc
            if isinstance(m, Exception):
                raise m
            if m.get("jsonrpc") != "2.0" or "error" in m:
                raise AssertionError("native resource stream produced a protocol error")
            return m
        yield subscription_id, take


def ack(message, sub_id, expected):
    if (set(message) != {"method","params","jsonrpc"} or set(message["params"]) != {"_meta","notifications"}
            or set(message["params"]["notifications"]) != {"resourceSubscriptions"}
            or message.get("method") != "notifications/subscriptions/acknowledged"
            or message["params"]["notifications"].get("resourceSubscriptions", []) != expected
            or message["params"]["_meta"] != {META + "subscriptionId": sub_id}):
        raise AssertionError("native listener acknowledged different authorized descriptors")


def complete(message, sub_id):
    result = message.get("result") or {}
    meta = result.get("_meta") or {}
    info = meta.get(META + "serverInfo") or {}
    if (set(message) != {"jsonrpc","id","result"} or message.get("id") != sub_id or result.get("resultType") != "complete" or meta.get(META + "subscriptionId") != sub_id
            or set(info) != {"name","version"} or not info.get("name") or not info.get("version") or set(result) != {"resultType", "_meta"}
            or set(meta) != {META + "subscriptionId", META + "serverInfo"}):
        raise AssertionError("native subscription completion leaked data or had the wrong identity")


def exercise_resources(origin, native_mcp, scope, ids, issue_grant, revoke_grant, mutate, *, foreign_scope, partial=False, primary=None):
    """Callbacks use the real owner or an independent writer. mutate returns a committed receipt."""
    if native_mcp.url != origin.rstrip("/") + "/mcp" or foreign_scope == scope:
        raise ValueError("resources need a running native host and a distinct, ungranted scope")
    missing = [kind for kind, (_, key) in FAMILIES.items() if key and not ids.get(key)]
    if missing and not partial:
        raise AssertionError("fresh installed subjects missing: " + ", ".join(missing))
    if "acceptance" not in missing and "artifact" in missing:
        raise AssertionError("signed review must identify its produced physical artifact")
    granted = issue_grant()
    descs = {}
    for kind, (_, key) in FAMILIES.items():
        if kind in missing:
            continue
        subject = ids.get(key) if key else None
        descs[kind] = descriptor(scope, kind, subject["id"] if kind == "artifact" else subject)
    first = {}
    fixed = {}
    initial_pages = {}
    continuations = []
    frames = []
    evidence = {"phase":"installed-native-resource-subscription-frames", "scope":scope,
                "runtimeProtocol":VERSION,"families":sorted(descs),"grant":granted,"frames":frames,
                "initialSnapshots":first,"fixedDescriptors":fixed,"fixedInitial":{},"publicFixedReads":{},
                "fixedAfter":{},"continuations":continuations,
                "foreignScope":foreign_scope,"foreignReadDenials":[],"revokedReadDenials":[]}
    if primary is not None:
        primary.append(evidence)
    if "privateOperationId" in ids:
        # A signed decision is readable via acceptance.get. It does not
        # delegate the reviewer's private operation receipt to the observer.
        private = descriptor(scope, "operation", ids["privateOperationId"])
        denied = assert_hidden(native_mcp, private)
        if denied["response"]["error"]["message"] != "RESOURCE_UNAVAILABLE":
            raise AssertionError("foreign operation exposed its existence or an unexpected refusal")
        evidence["foreignPrincipalReadDenial"] = denied
    for kind, desc in descs.items():
        first[kind] = read(native_mcp, desc)
    if "expectedOperation" in ids and first["operation"]["data"]["receipt"] != ids["expectedOperation"]:
        raise AssertionError("operation resource did not reproduce the observer's original receipt")
    for kind, desc in descs.items():
        fixed[kind] = fixed_query(native_mcp, desc, ids, first[kind], initial_pages, evidence)
    uris = [address(d) for d in descs.values()]
    fixed_uris = [address(d) for d in fixed.values()]
    for d in descs.values():
        evidence["foreignReadDenials"].append(assert_hidden(native_mcp, {**d, "scope": foreign_scope}))

    def sample(stream, label, requested):
        subscription_id, consume = stream
        record = {"case":label,"subscriptionId":subscription_id,"requested":requested,"packets":[]}
        frames.append(record)
        def take(timeout=30):
            packet = consume(timeout)
            record["packets"].append(packet)
            return packet
        return subscription_id, take

    def refused(requested, label):
        with listen(native_mcp, requested) as stream:
            sub_id, take = sample(stream, label, requested)
            ack(take(), sub_id, [])
            complete(take(), sub_id)

    # A fixed resource is readable but ineligible for subscription. Including a
    # fixed URI in the same subscription request invalidates the entire batch.
    refused(fixed_uris, "historical")
    refused(uris + fixed_uris, "mixed-live-historical")

    with contextlib.ExitStack() as subscriptions:
        listeners = []
        occupied = 0
        while occupied < 16:
            requested = uris[:16 - occupied]
            stream = subscriptions.enter_context(listen(native_mcp, requested))
            sub_id, take = sample(stream, "live", requested)
            ack(take(), sub_id, requested)
            listeners.append((sub_id, take, set(requested), set()))
            occupied += len(requested)
        refused(uris[:1], "seventeenth-live-descriptor")
        # Establish the baseline after the live listeners are acknowledged, before
        # the one independently committed stimulus.
        baseline = {kind:read(native_mcp, desc) for kind,desc in descs.items()}
        evidence["subscribedSnapshots"] = baseline
        receipt = mutate()
        evidence["mutation"] = receipt
        if receipt.get("status") != "succeeded" or not isinstance(receipt.get("commitSeq"), int):
            raise AssertionError("subscription stimulus requires a durably committed scoped change")
        second = {kind:read(native_mcp, desc) for kind,desc in descs.items()}
        evidence["liveAfter"] = second
        def visible(snapshot):
            return snapshot["data"], (snapshot.get("page") or {}).get("hasMore")
        changes = {address(d) for kind,d in descs.items() if visible(baseline[kind]) != visible(second[kind])}
        if address(descs["state"]) not in changes:
            raise AssertionError("the verifier's controlled mutation did not change the observed organization")
        for kind, desc in fixed.items():
            unchanged = read(native_mcp, desc)
            evidence["fixedAfter"][kind] = unchanged
            # history.lastCommitSeq describes the available retention window,
            # including the new write. The resolved cut and its contents are fixed.
            current_history_head = second[kind]["coverage"]["history"]["lastCommitSeq"]
            if not isinstance(current_history_head,int) or current_history_head < receipt["commitSeq"]:
                raise AssertionError("the live resource omitted the independent committed stimulus")
            expected = []
            for previous in initial_pages[kind]:
                coverage = previous["coverage"]
                history = {**coverage["history"], "lastCommitSeq": current_history_head}
                expected.append({**previous, "coverage": {**coverage, "history": history}})
            if resolved_pages(native_mcp, desc, unchanged, continuations) != expected:
                raise AssertionError("a historical resource changed inside its resolved cut")
        def changed(message, sub_id, allowed, observed):
            params = message.get("params", {})
            if (set(message) != {"method","params","jsonrpc"} or message.get("method") != "notifications/resources/updated"
                    or set(params) != {"uri","_meta"} or params["_meta"] != {META+"subscriptionId":sub_id}
                    or params["uri"] not in allowed or params["uri"] in observed):
                raise AssertionError("undirected, duplicate or unchanged resource update")
            observed.add(params["uri"])
        until = time.monotonic() + 30
        for sub_id,take,requested,observed in listeners:
            allowed = requested & changes
            while observed != allowed:
                changed(take(max(.1, until - time.monotonic())), sub_id, allowed, observed)
        revoked = revoke_grant()
        evidence["revocation"] = revoked
        for sub_id,take,requested,observed in listeners:
            # Every promised update was already consumed. A notification after
            # native authority revocation may disclose the URI itself.
            complete(take(), sub_id)
    for d in [*descs.values(), *fixed.values()]:
        evidence["revokedReadDenials"].append(assert_hidden(native_mcp, d))
    refused(uris, "revoked-live")
    return {"phase": "installed-native-resource-families" if not missing else "installed-native-resource-subset",
            "families": sorted(descs), "missingFamilies": missing, "allSeven": not missing,
            "grantCommitSeq": granted["commitSeq"], "writeCommitSeq": receipt["commitSeq"],
            "revokeCommitSeq": revoked["commitSeq"], "changedFamilies": sorted(k for k,d in descs.items() if address(d) in changes),
            "foreignScopeDenied": sorted(descs), "historicalUrisWithoutFalseUpdates": len(fixed),
            "revokedReadDenied":len(uris)+len(fixed_uris), "revokedSubscriptionsHonored":0,
            "occupiedLiveDescriptorSlots":occupied, "overflowSubscriptionsHonored":0, "historicalSubscriptionsHonored":0,
            "concurrentOverLimitRejected":occupied==16,
            "snapshotDigests": {k: hashlib.sha256(canonical(v["data"])).hexdigest() for k, v in first.items()}}



def exercise_seeded_resources(args, origin, bootstrap, session_id, mcp, previous_scope=None):
    """Exercise five real families before an independent signed-review producer is available."""
    from handoff_host import branch_expected
    from office_mcp_scenario import administrative_token, change_grant
    from rendezvous import owner_rpc

    def owner(kind, operation, payload):
        return owner_rpc(args, origin, bootstrap, kind, operation, payload)
    def query(op, scope, point=None, arguments=None):
        return owner("Query", op, {"scope": scope, "readPoint": point or {"mode": "live"}, "args": arguments or {}})
    def revision(scope):
        return query("capabilities.get", scope)["data"]["policyRevision"]
    def new_org(label, policy):
        r = owner("Command", "organization.create", {"requestId": str(uuid4()), "expected": {"policyRevision": policy},
                 "args": {"name": label, "initialState": "paused", "advisorDefinitionRef": {"id": "resource-qualifier",
                          "digest": "sha256:" + hashlib.sha256(b"installed-resource-qualifier").hexdigest()}}})
        if r.get("status") != "succeeded":
            raise AssertionError("owner could not create the isolated resource organization")
        return r["resultRef"]["scope"]
    def draft(scope, title):
        return {"scope": scope, "requestId": str(uuid4()), "expected": branch_expected(query, scope),
                "args": {"title": title, "description": "Observe this independent scoped commit.", "priority": "normal",
                         "assigneeId": None, "parentWorkOrderId": None,
                         "criteria": {"kind": "draft", "draft": {"items": [{"id": "same-cut",
                             "description": "Read the same immutable history position from both surfaces.",
                             "verification": {"kind": "test", "instruction": "Check the public record."}, "required": True}]}}}}
    scope = new_org("Observed native resource installation", revision(previous_scope) if previous_scope else 1)
    foreign = new_org("Unrelated native resource installation", revision(scope))
    administrative = administrative_token(origin, bootstrap, mcp.http)
    def grant_op(op, perms):
        return change_grant(origin, administrative, mcp.http, session_id, scope, revision(scope), op, perms)

    preparatory = ["sobol:read", "sobol:work:write"]
    grant_op("control.grant", preparatory)
    made = mcp.call("sobol_work_order_create", draft(scope, "Real scoped operation and entity"))
    if made["status"] != "succeeded" or made["audit"]["channel"] != "mcp":
        raise AssertionError("public MCP operator did not create its own addressable receipt")
    grant_op("control.revoke", preparatory)
    cut = {"mode": "at", "branchId": scope["branchId"], "commitSeq": made["commitSeq"]}
    point = owner("Command", "checkpoint.create", {"scope": scope, "requestId": str(uuid4()),
            "expected": branch_expected(query, scope), "args": {"fromReadPoint": cut, "label": "Resource evidence",
            "closureRequired": True, "continuation": "portable"}})
    if point.get("status") != "succeeded" or not point["resultRef"]["digest"]:
        raise AssertionError("native history did not seal the fixed resource scope")
    perms = ["sobol:read", "sobol:history:read", "sobol:evidence:read"]
    proof = exercise_resources(origin, mcp, scope, {"entityId": made["resultRef"]["id"], "operationId": made["operationId"],
               "checkpointId": point["resultRef"]["id"]}, lambda: grant_op("control.grant", perms),
               lambda: grant_op("control.revoke", perms),
               lambda: owner("Command", "workOrder.create", draft(scope, "New work updates the state descriptor")),
               foreign_scope=foreign, partial=True, primary=args.verified)
    return scope, proof


def exercise_generation_close(mcp, scope, ids, issue_grant, revoke_grant, pause, generation, primary):
    """Observe the subscription fence separately from a stable-generation state update."""
    descs={kind:descriptor(scope,kind,ids[key]["id"] if kind=="artifact" else ids[key] if key else None)
           for kind,(_,key) in FAMILIES.items()}
    uris=[address(d) for d in descs.values()]
    evidence={"phase":"installed-native-resource-generation-fence","grant":issue_grant(),"scope":scope,
              "requested":uris,"packets":[]}
    primary.append(evidence)
    try:
        with listen(mcp,uris) as (sub_id,take):
            evidence["subscriptionId"]=sub_id
            def sample():
                message=take()
                evidence["packets"].append(message)
                return message
            ack(sample(),sub_id,uris)
            before=generation()
            receipt=pause()
            after=generation()
            evidence.update({"before":before,"pause":receipt,"after":after})
            if (receipt["status"]!="succeeded" or receipt["audit"]["operation"]!="scope.pause" or
                    receipt["commitSeq"]<=evidence["grant"]["commitSeq"] or after!=before+1):
                raise AssertionError("independent pause did not advance the activation generation")
            complete(sample(),sub_id)
    finally:
        evidence["revoke"]=revoke_grant()
    return evidence
