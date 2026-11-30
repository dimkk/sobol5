#!/usr/bin/env python3
"""Validate PROPOSED schemas/fixtures. This is design validation, not a Sobol server."""
from __future__ import annotations
import argparse
import base64
import copy
import hashlib
import json
import math
import re
import sys
from importlib.metadata import version
from pathlib import Path
from typing import Any
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "sobol-office-mcp-v1.schema.json").read_text())
CATALOG = json.loads((ROOT / "mcp-tool-catalog.v1.json").read_text())
OPS = {x["operation"]: x for x in CATALOG["operations"]}
MCP = {x["mcpName"]: x["operation"] for x in CATALOG["operations"]}
MAX_BYTES = 65536
MAX_INT = 9007199254740991
VERSION = "sobol.office-mcp.v1"
class ContractError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail

def no_duplicate_keys(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ContractError("INVALID_ARGUMENT", "Duplicate JSON object key: " + key)
        out[key] = value
    return out

def load(path: Path):
    return json.loads(path.read_text(), object_pairs_hook=no_duplicate_keys)

def canonical_bytes(value: Any) -> bytes:
    """Restricted JCS: closed ASCII property names, safe integers, no lone surrogates.
    String values are not Unicode-normalized. No floats or untrusted default insertion.
    """
    def check(item):
        if item is None or isinstance(item, bool):
            return
        if isinstance(item, int):
            if abs(item) > MAX_INT: raise ContractError("INVALID_ARGUMENT", "Unsafe integer")
            return
        if isinstance(item, float):
            raise ContractError("INVALID_ARGUMENT", "Floating-point numbers are not part of v1")
        if isinstance(item, str):
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in item):
                raise ContractError("INVALID_ARGUMENT", "Lone UTF-16 surrogate")
            return
        if isinstance(item, list):
            for child in item: check(child)
            return
        if isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str) or not key.isascii():
                    raise ContractError("INVALID_ARGUMENT", "Contract property names must be ASCII")
                check(child)
            return
        raise ContractError("INVALID_ARGUMENT", "Unsupported JSON value")
    check(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("utf-8")

def native_wire_bytes(value: Any) -> bytes:
    """Finite native JSON, including protocol extension metadata; not a domain intent.
    Native metadata can have Unicode keys and finite fractional numbers. It never
    participates in Sobol authority or canonical command identity.
    """
    def check(item):
        if item is None or isinstance(item,(bool,int)): return
        if isinstance(item,float):
            if not math.isfinite(item):
                raise ContractError("INVALID_ARGUMENT","Non-finite native JSON number")
            return
        if isinstance(item,str):
            if any(0xD800 <= ord(ch) <= 0xDFFF for ch in item):
                raise ContractError("INVALID_ARGUMENT","Lone surrogate in native JSON")
            return
        if isinstance(item,list):
            for child in item: check(child)
            return
        if isinstance(item,dict):
            for key,child in item.items():
                if not isinstance(key,str):
                    raise ContractError("INVALID_ARGUMENT","Native JSON object key must be a string")
                check(key);check(child)
            return
        raise ContractError("INVALID_ARGUMENT","Unsupported native JSON value")
    check(value)
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")

def validator(definition: str):
    s = {"$schema": SCHEMA["$schema"], "$id": SCHEMA["$id"], "$defs": SCHEMA["$defs"], "$ref": "#/$defs/" + definition}
    return Draft202012Validator(s, format_checker=FormatChecker())

def schema_validate(definition, value, native_wire=False):
    encoded = native_wire_bytes(value) if native_wire else canonical_bytes(value)
    if len(encoded) > MAX_BYTES:
        raise ContractError("PAYLOAD_TOO_LARGE", f"Encoded payload {len(encoded)} exceeds {MAX_BYTES}")
    errors = list(validator(definition).iter_errors(value))
    if errors:
        first = errors[0]
        raise ContractError("SCHEMA_INVALID", first.message[:300])

def matches_scope(point, scope):
    if point["mode"] != "live" and point["branchId"] != scope["branchId"]:
        raise ContractError("READ_POINT_MISMATCH", "readPoint branchId differs from scope")
def same_scope_branch(left, right):
    return left["organizationId"] == right["organizationId"] and left["branchId"] == right["branchId"]

def validate_request(payload):
    schema_validate("Request", payload)
    op, data = payload["operation"], payload["input"]
    if op == "organization.create":
        return  # Installation scope/actor is trusted context, not model-controlled input.
    scope, args = data["scope"], data["args"]
    if OPS[op]["kind"] == "query":
        matches_scope(data["readPoint"], scope)
    if op == "compare":
        for side in ("left", "right"): matches_scope(args[side]["readPoint"], args[side]["scope"])
        if args["left"]["scope"] != scope or data["readPoint"] != args["left"]["readPoint"]:
            raise ContractError("READ_POINT_MISMATCH", "Compare envelope pins the left scope and point")
    if op == "checkpoint.create":
        matches_scope(args["fromReadPoint"], scope)
    if op == "branch.configure" and args["targetBranchId"] != scope["branchId"]:
        raise ContractError("SCOPE_MISMATCH", "Configure target must equal scoped new branch")
    if op == "workOrder.delegate":
        target = args["bounds"]["targetScope"]
        if not same_scope_branch(scope, target):
            raise ContractError("SCOPE_MISMATCH", "Child allocation/delegation cannot cross organization or branch")
    if op in ("budget.allocate", "budget.adjust") and args["sourceScope"] != scope:
        raise ContractError("SCOPE_MISMATCH", "Outer scope/expected must pin the budget source; target has its own expected versions")
    if op == "result.transfer":
        matches_scope(args["source"]["readPoint"], args["source"]["scope"])
        if args["source"]["scope"]["branchId"] == scope["branchId"]:
            raise ContractError("INVALID_ARGUMENT", "Transfer requires distinct branches")
    if op == "state.restore" and args["manifestRef"]["digest"] != args["expectedManifestDigest"]:
        raise ContractError("MANIFEST_INVALID", "Trusted expected manifest digest must match requested manifest")
    if op == "plan.set":
        for step in args["steps"]:
            for field in ("text", "verify"):
                if len(step[field].encode("utf-16-le")) // 2 > 350:
                    raise ContractError("INVALID_ARGUMENT", "Native plan text exceeds 350 UTF-16 code units")

def validate_event_groups(events, watermark):
    # Counts and indices describe the authorized filtered projection, not hidden global events.
    groups = {}
    previous_seq = -1
    sequence_transactions = {}
    transaction_sequences = {}
    for event in events:
        seq,tx=event["commitSeq"],event["transactionId"]
        if seq < previous_seq:
            raise ContractError("INVALID_ARGUMENT", "Interleaved or descending commit group")
        previous_seq=seq
        if sequence_transactions.get(seq,tx) != tx or transaction_sequences.get(tx,seq) != seq:
            raise ContractError("INVALID_ARGUMENT", "Commit sequence and transaction ID are not one-to-one")
        sequence_transactions[seq]=tx
        transaction_sequences[tx]=seq
        if event["commitSeq"] > watermark:
            raise ContractError("INVALID_ARGUMENT", "Event exceeds delivered-through watermark")
        groups.setdefault((event["commitSeq"], event["transactionId"]), []).append(event)
    prior = -1
    for (seq, _), group in groups.items():
        if seq < prior:
            raise ContractError("INVALID_ARGUMENT", "Event commits must be ordered")
        prior = seq
        counts = {e["transactionCount"] for e in group}
        if counts != {len(group)} or [e["transactionIndex"] for e in group] != list(range(len(group))):
            raise ContractError("INVALID_ARGUMENT", "Incomplete authorized projected transaction")

def validate_response(payload):
    schema_validate("Response", payload)
    op, output = payload["operation"], payload["output"]
    if OPS[op]["kind"] == "query" and "data" in output:
        if op == "events.read":
            data = output["data"]
            if any(event["branchId"] != output["readPoint"]["branchId"] for event in data["events"]):
                raise ContractError("SCOPE_MISMATCH", "Event page includes another branch")
            if data["deliveredThroughCommitSeq"] > output["readPoint"]["commitSeq"]:
                raise ContractError("READ_POINT_MISMATCH", "Watermark exceeds pinned read point")
            if data["headCommitSeq"] < data["deliveredThroughCommitSeq"]:
                raise ContractError("INVALID_ARGUMENT", "Head behind scan watermark")
            validate_event_groups(data["events"], data["deliveredThroughCommitSeq"])
        if op == "operation.get" and output["data"]["receipt"]["commitSeq"] > output["readPoint"]["commitSeq"]:
            raise ContractError("READ_POINT_MISMATCH", "Receipt is newer than the selected snapshot")
        if op == "compare":
            d=output["data"]
            for side in ("left", "right"):
                maximum=d[side+"ReadPoint"]["commitSeq"]
                for field in (side+"Metrics",side+"IncrementalMetrics"):
                    if d[field]["measuredThroughCommitSeq"] > maximum:
                        raise ContractError("READ_POINT_MISMATCH", "Comparison metrics exceed their own fixed side")
            if d["commonAncestorReadPoint"] is not None and d["commonAncestorMetrics"]["measuredThroughCommitSeq"] > d["commonAncestorReadPoint"]["commitSeq"]:
                raise ContractError("READ_POINT_MISMATCH", "Inherited metrics exceed the common ancestor")
            comparison=d["comparability"]
            if comparison["status"] == "equivalent":
                fields=("workloadRef","criteriaRef","modelRef","runtimeRef","strategyRef")
                left,right=d["leftContext"],d["rightContext"]
                if left["coverage"] != "complete" or right["coverage"] != "complete" or any(
                        left[field] is None or right[field] is None or left[field] != right[field] for field in fields):
                    raise ContractError("INVALID_ARGUMENT", "Equivalent conditions require observed complete matching immutable provenance")
                if any(reason["relation"] != "equal" for reason in comparison["reasons"]):
                    raise ContractError("INVALID_ARGUMENT", "Equivalent comparison cannot assert different or unknown provenance")
            elif not comparison["reasons"]:
                raise ContractError("INVALID_ARGUMENT", "Qualified, incomparable or unknown conditions require explicit reasons")
        if "page" in output:
            page = output["page"]
            if page["hasMore"] != (page["nextCursor"] is not None):
                raise ContractError("INVALID_ARGUMENT", "Cursor and hasMore disagree")
    def metrics_walk(value):
        if isinstance(value, dict):
            if "measuredThroughCommitSeq" in value and value.get("coverage") == "unavailable":
                if any(value.get(x) is not None for x in ("spent", "reserved", "tokens", "elapsedMs")):
                    raise ContractError("INVALID_ARGUMENT", "Unavailable metrics must be null, not zero")
            for child in value.values(): metrics_walk(child)
        elif isinstance(value, list):
            for child in value: metrics_walk(child)
    metrics_walk(output)

def validate_stream(payload):
    schema_validate("StreamMessage", payload)
    if payload["kind"] == "events":
        if payload["readPoint"]["branchId"] != payload["scope"]["branchId"]:
            raise ContractError("READ_POINT_MISMATCH", "Stream read point disagrees with scope")
        if any(event["branchId"] != payload["scope"]["branchId"] for event in payload["events"]):
            raise ContractError("SCOPE_MISMATCH", "Foreign branch event in scoped projection")
        if payload["deliveredThroughCommitSeq"] > payload["readPoint"]["commitSeq"]:
            raise ContractError("READ_POINT_MISMATCH", "Stream watermark exceeds point")
        validate_event_groups(payload["events"], payload["deliveredThroughCommitSeq"])

def decode_resource_uri(uri):
    match = re.fullmatch(r"sobol://v1/(state|entity|attention|operation|checkpoint|acceptance|artifact)/([A-Za-z0-9_-]+)", uri)
    if not match: raise ContractError("INVALID_ARGUMENT", "Invalid canonical resource URI")
    kind, token = match.groups()
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        if len(raw) > 3072: raise ContractError("PAYLOAD_TOO_LARGE", "Resource descriptor too large")
        descriptor = json.loads(raw.decode("utf-8"), object_pairs_hook=no_duplicate_keys)
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, ContractError): raise
        raise ContractError("INVALID_ARGUMENT", "Invalid resource descriptor encoding") from exc
    schema_validate("ResourceDescriptor", descriptor)
    if descriptor["kind"] != kind:
        raise ContractError("INVALID_ARGUMENT", "URI kind disagrees with descriptor")
    expected = base64.urlsafe_b64encode(canonical_bytes(descriptor)).decode().rstrip("=")
    if token != expected: raise ContractError("INVALID_ARGUMENT", "Non-canonical resource descriptor")
    matches_scope(descriptor["readPoint"], descriptor["scope"])
    return descriptor

def validate_resource(payload):
    schema_validate("ResourceReadInput", payload)
    return decode_resource_uri(payload["uri"])

def validate_resource_subscribe(payload):
    schema_validate("LegacyResourceSubscribeInput", payload,native_wire=True)
    descriptor=decode_resource_uri(payload["uri"])
    if descriptor["readPoint"]["mode"] != "live":
        raise ContractError("INVALID_ARGUMENT", "Historical immutable resources do not subscribe")
    return descriptor

NATIVE_WIRE_DEFS={"LegacyResourceReadInput","LegacyResourceReadResult","ModernResourceReadInput","ModernResourceReadResult",
                  "LegacyResourceSubscribeInput","LegacyResourceSubscribeResult","LegacyResourceUnsubscribeInput",
                  "LegacyResourceUpdatedNotification","ModernSubscriptionsListenInput","ModernSubscriptionsAcknowledged",
                  "ModernResourceUpdatedNotification","ModernSubscriptionsComplete"}
def validate_wire(payload):
    definition=payload["schema"]
    if definition not in NATIVE_WIRE_DEFS:
        raise ContractError("INVALID_ARGUMENT", "Unknown native resource wire profile")
    schema_validate(definition,payload["value"],native_wire=True)
    if definition in ("ModernResourceReadInput","LegacyResourceReadInput"):
        decode_resource_uri(payload["value"]["uri"])
    if definition == "ModernSubscriptionsListenInput":
        for uri in payload["value"]["notifications"]["resourceSubscriptions"]:
            if decode_resource_uri(uri)["readPoint"]["mode"] != "live":
                raise ContractError("INVALID_ARGUMENT", "Historical immutable resources do not subscribe")
    if definition == "LegacyResourceSubscribeInput":
        validate_resource_subscribe(payload["value"])

def intent_digest(request):
    validate_request(request)
    if OPS[request["operation"]]["kind"] != "mutation":
        raise ContractError("INVALID_ARGUMENT", "Only mutations create canonical command intents")
    # Transport name, tool wrapper and trusted caller identity are not model-authored intent data.
    intent = {"schemaVersion": VERSION, "operation": request["operation"], **request["input"]}
    return "sha256:" + hashlib.sha256(canonical_bytes(intent)).hexdigest()

def office_to_request(operation, payload):
    return {"operation": operation, "input": payload}
def mcp_to_request(tool_name, arguments):
    if tool_name not in MCP: raise ContractError("INVALID_ARGUMENT", "Unknown MCP tool")
    return {"operation": MCP[tool_name], "input": arguments}
def dedup_key(trusted_authority_id, trusted_principal_id, request):
    """Trusted parameters belong to test harness/server context, not tool arguments."""
    return trusted_authority_id, trusted_principal_id, request["input"]["requestId"]

def validate_schema_closedness(node, path="$"):
    if isinstance(node, dict):
        if node.get("type") == "object" and "properties" in node and node.get("additionalProperties") is not False:
            native_extensions={"LegacyRequestMeta","NativeMetadata","ModernClientCapabilities","ModernRequestMeta",
                               "ModernResultMeta","SubscriptionMeta","SubscriptionCompleteMeta"}
            if path not in {"$.$defs."+name for name in native_extensions} or not node.get("x-native-extension-point"):
                raise AssertionError("Open domain object at " + path)
        for key, value in node.items(): validate_schema_closedness(value, path+"."+key)
    elif isinstance(node, list):
        for i, value in enumerate(node): validate_schema_closedness(value, path+f"[{i}]")

def run():
    Draft202012Validator.check_schema(SCHEMA)
    validate_schema_closedness(SCHEMA)
    assert len(OPS) == 36 and len(MCP) == 36
    assert sum(x["kind"] == "query" for x in OPS.values()) == 15
    assert sum(x["kind"] == "mutation" for x in OPS.values()) == 21
    requests = load(ROOT / "fixtures" / "requests.valid.json")
    responses = load(ROOT / "fixtures" / "responses.valid.json")
    negatives = load(ROOT / "fixtures" / "negative.json")
    streams = load(ROOT / "fixtures" / "streams.valid.json")
    for case in requests: validate_request(case["payload"])
    for case in responses: validate_response(case["payload"])
    for case in streams: validate_stream(case["payload"])
    for case in negatives:
        try:
            {"request":validate_request, "response":validate_response, "stream":validate_stream,
             "resource":validate_resource, "resourceSubscribe":validate_resource_subscribe,"wire":validate_wire}[case["target"]](case["payload"])
        except ContractError as exc:
            if exc.code != case["expectedCode"]:
                raise AssertionError(case["name"] + ": expected " + case["expectedCode"] + ", got " + exc.code) from exc
        else:
            raise AssertionError("Negative fixture unexpectedly accepted: " + case["name"])
    valid_ops = {x["payload"]["operation"] for x in requests}
    output_ops = {x["payload"]["operation"] for x in responses}
    assert valid_ops == set(OPS) and output_ops == set(OPS)
    parity_count = 0
    parity_digests = []
    for case in requests:
        req = case["payload"]
        if OPS[req["operation"]]["kind"] != "mutation": continue
        office = office_to_request(req["operation"], copy.deepcopy(req["input"]))
        # Deliberately reverse dictionary key insertion order to exercise canonicalization.
        def reverse_keys(v):
            if isinstance(v, dict): return {k: reverse_keys(v[k]) for k in reversed(list(v))}
            if isinstance(v, list): return [reverse_keys(x) for x in v]
            return v
        mcp = mcp_to_request(OPS[req["operation"]]["mcpName"], reverse_keys(req["input"]))
        assert intent_digest(office) == intent_digest(mcp)
        assert dedup_key("installation-a","owner-a",office) == dedup_key("installation-a","owner-a",mcp)
        assert dedup_key("installation-a","owner-a",office) != dedup_key("installation-a","owner-b",mcp)
        changed = copy.deepcopy(req)
        revision_field="policyRevision" if req["operation"]=="organization.create" else "branchRevision"
        changed["input"]["expected"][revision_field] += 1
        assert dedup_key("installation-a","owner-a",changed) == dedup_key("installation-a","owner-a",req)
        assert intent_digest(changed) != intent_digest(req)  # must be IDEMPOTENCY_CONFLICT in actual service
        parity_count += 1
        parity_digests.append({"operation":req["operation"],"intentDigest":intent_digest(req)})
    # Duplicate-key and numeric canonicalization controls are relevant to intent identity.
    for bad in ('{"requestId":"a","requestId":"b"}',):
        try: json.loads(bad, object_pairs_hook=no_duplicate_keys)
        except ContractError: pass
        else: raise AssertionError("Duplicate keys accepted")
    for bad in (1.0, float("nan"), 9007199254740992, "\ud800"):
        try: canonical_bytes(bad)
        except ContractError: pass
        else: raise AssertionError("Invalid canonical scalar accepted")
    assert canonical_bytes({"text":"е\u0308"}) != canonical_bytes({"text":"ё"})
    wire = load(ROOT / "mcp-tools.v1.json")
    assert {x["name"] for x in wire["tools"]} == set(MCP)
    for tool in wire["tools"]:
        Draft202012Validator.check_schema(tool["inputSchema"])
        Draft202012Validator.check_schema(tool["outputSchema"])
        operation = MCP[tool["name"]]
        for case in requests:
            if case["payload"]["operation"] == operation:
                Draft202012Validator(tool["inputSchema"],format_checker=FormatChecker()).validate(case["payload"]["input"])
        for case in responses:
            if case["payload"]["operation"] == operation:
                Draft202012Validator(tool["outputSchema"],format_checker=FormatChecker()).validate(case["payload"]["output"])
    resources = load(ROOT / "fixtures" / "resources.valid.json")
    for resource in resources:
        assert validate_resource(resource["readInput"]) == resource["descriptor"]
        assert validate_resource_subscribe(resource["legacySubscribeInput"]) == resource["descriptor"]
        schema_validate("ResourceReadResult",resource["readResult"])
        for definition,key in (("LegacyResourceReadInput","legacyReadInput"),("LegacyResourceReadResult","legacyReadResult"),
                               ("ModernResourceReadInput","modernReadInput"),("ModernResourceReadResult","modernReadResult")):
            validate_wire({"schema":definition,"value":resource[key]})
        schema_validate("ResourcePayload",resource["decodedPayload"])
        assert json.loads(resource["readResult"]["contents"][0]["text"]) == resource["decodedPayload"]
        assert resource["decodedPayload"]["kind"] == resource["descriptor"]["kind"]
        schema_validate("LegacyResourceSubscribeResult", {})
        validate_wire({"schema":"ModernSubscriptionsListenInput","value":resource["modernListenInput"]})
        assert resource["descriptor"]["readPoint"]["mode"] == "live"
        meta = {"io.modelcontextprotocol/subscriptionId":"request-17"}
        schema_validate("ModernSubscriptionsAcknowledged", {"_meta":meta,"notifications":resource["modernListenInput"]["notifications"]})
        schema_validate("ModernResourceUpdatedNotification", {"uri":resource["uri"],"_meta":meta})
        schema_validate("ModernSubscriptionsComplete", {"_meta":{**meta,"io.modelcontextprotocol/serverInfo":{"name":"sobol-test","version":"1"}},"resultType":"complete"})
    native_wire=load(ROOT / "fixtures" / "native-wire.valid.json")
    for case in native_wire:
        validate_wire({"schema":case["schema"],"value":case["payload"]})
    result = {"status":"PASS", "claim":"DESIGN_CONTRACT_VALIDATION_ONLY", "operations":36, "queries":15, "mutations":21,
              "validRequests":len(requests),"validResponses":len(responses),"negativeFixtures":len(negatives),
              "validStreams":len(streams),"officeMcpParityCases":parity_count,
              "wireToolSchemas":len(wire["tools"]), "resourceFamilies":len(resources), "nativeWirePositiveCases":len(native_wire)+5*len(resources),
              "canonicalizationControls":6, "responseByteLimit":MAX_BYTES,
              "runtimeAcceptance":False, "paidInferenceCalls":0}
    expected_digests = load(ROOT / "fixtures" / "canonical-intents.expected.json")
    if parity_digests != expected_digests:
        raise AssertionError("Canonical intent golden changed; review the schema/intent change explicitly instead of overwriting it during validation")
    proof_files=["sobol-office-mcp-v1.schema.json","mcp-tool-catalog.v1.json","mcp-tools.v1.json","resources.catalog.json","validate_contracts.py"]
    proof_files += [str(p.relative_to(ROOT)) for p in sorted((ROOT/"fixtures").glob("*.json"))]
    result["testedArtifacts"]={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in proof_files}
    result["pythonVersion"]=sys.version.split()[0]
    result["jsonschemaVersion"]=version("jsonschema")
    (ROOT / "validation-report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0
if __name__ == "__main__":
    sys.exit(run())

