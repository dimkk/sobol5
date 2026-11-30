"""Observe bounded wire pages and opaque evidence on a native organization with over 500 entities."""
import base64
from contextlib import contextmanager
import hashlib
import io
from uuid import uuid4

from mcp_receiver_evidence import captured, require, snapshot
from native_mcp import Mcp
from office_mcp_scenario import change_grant, owner_command


class WireResponse:
    def __init__(self, response, body):
        self.headers, self.status, self.stream = response.headers, response.status, io.BytesIO(body)

    def read(self, size=-1):
        return self.stream.read(size)

    def __iter__(self):
        return iter(self.stream)


class WireCapture:
    def __init__(self, opener, observe):
        self.opener, self.observe = opener, observe

    @contextmanager
    def open(self, req, **options):
        with self.opener.open(req, **options) as response:
            # The stateless profile used by this receiver returns one finite message per request.
            body = response.read()
            self.observe(body, response.headers.get_content_type())
            yield WireResponse(response, body)


def qualify(evidence, owner, client, session_id, origin, token, scope, book, fixtures, provider_count):
    def name(op):
        return book[op]["mcpName"]

    with evidence.attempt("MC-30") as record:
        source = owner(record, "organization.get", snapshot(scope))
        branch = next(b for b in owner(record, "branches.list", snapshot(scope))["data"]["items"] if b["id"] == scope["branchId"])
        ops = ["organization.get", "workOrder.create", "workOrders.list", "entity.get", "artifact.get", "events.read"]
        perms = sorted({book[op]["neededPermission"] for op in ops})
        grant = captured(record, "native.owner-http.grant", {"scope": scope, "permissions": perms},
                         lambda: change_grant(origin, token, client.http, session_id, scope, branch["policyRevision"], "control.grant", perms))
        expected = {"branchRevision": source["readPoint"]["branchRevision"], "activationGeneration": branch["activationGeneration"],
                    "policyRevision": grant["policyRevision"]}
        ledger = []
        for i in range(250):
            request = {"requestId": str(uuid4()), "scope": scope, "expected": dict(expected), "args": {
                **fixtures["workOrder.create"]["args"], "title": "Context page " + str(i), "assigneeId": None, "parentWorkOrderId": None}}
            receipt = client.call(name("workOrder.create"), request)
            require(receipt["status"] == "succeeded" and receipt["requestId"] == request["requestId"], "scale seed write did not commit")
            ledger.append({"requestId": request["requestId"], "id": receipt["resultRef"]["id"], "operation": receipt["operationId"],
                           "commitSeq": receipt["commitSeq"], "revision": receipt["branchRevision"]})
            expected["branchRevision"] = receipt["branchRevision"]
        require(len({row["id"] for row in ledger}) == 250, "seed writes did not produce distinct native orders")
        record("native.mcp-seed-ledger", receipts=ledger)
        marker = "retained-context-body-" + str(uuid4())
        retained = ((marker + "\n") * 2500).encode()
        require(len(retained) > 65536, "retained positive control is smaller than one MCP message")
        args = {"op": "control.stageInput", "scope": scope, "requestId": str(uuid4()), "expected": expected,
                "workOrderId": ledger[0]["id"], "files": [{"path": "recorded-session.log",
                "contentBase64": base64.b64encode(retained).decode(), "executable": False}], "reviewInputPath": "recorded-session.log"}
        staged = owner_command(origin, token, client.http, args)
        artifact = {key: staged["inputs"][0][key] for key in ("id", "digest")}
        require(artifact["digest"] == "sha256:" + hashlib.sha256(retained).hexdigest(), "private staged data differs from its canonical digest")
        record("native.artifact-retained", payloadMarker=marker, byteLength=len(retained), artifact=artifact, receipt=staged)
        fixed = {"mode": "at", "branchId": scope["branchId"], "commitSeq": staged["commitSeq"]}
        measured = Mcp(origin, client.token)
        measured.protocol = "2026-07-28"
        current_op = None
        def observe(body, media):
            record("mcp.wire-body", op=current_op, mediaType=media, byteLength=len(body),
                   sha256=hashlib.sha256(body).hexdigest(), bodyBase64=base64.b64encode(body).decode())
            require(0 < len(body) <= 65536, "MCP context response exceeds 65536 bytes")
            require(marker.encode() not in body, "retained private content appeared in MCP context")
        measured.http = WireCapture(measured.http, observe)
        def query(op, args=None, page=None):
            nonlocal current_op
            current_op = op
            envelope = snapshot(scope, args, fixed)
            if page is not None:
                envelope["page"] = page
            return measured.call(name(op), envelope)
        before = provider_count()
        def pages(op, collection):
            cursor, seen, identifiers = None, set(), set()
            while True:
                value = query(op, page=None if cursor is None else {"cursor": cursor, "limit": 50})
                items = value["data"][collection]
                require(0 < len(items) <= 50 and len(items) == value["page"]["returned"], "native default/capped page is inconsistent")
                keys = {item["id"] for item in items}
                require(len(keys) == len(items) and not keys & identifiers, "page repeats a canonical record")
                identifiers.update(keys)
                if not value["page"]["hasMore"]:
                    return identifiers
                cursor = value["page"]["nextCursor"]
                require(cursor and cursor not in seen, "bounded context page cannot advance")
                seen.add(cursor)

        entities = pages("organization.get", "entities")
        orders = pages("workOrders.list", "items")
        require(len(entities) >= 500 and orders == {r["id"] for r in ledger}, "the fixed pages did not cover the measured large organization")
        detail = query("artifact.get", {"artifactRef": artifact})
        record("mcp.metadata-result", artifact=artifact, data=detail["data"])
        require(artifact["digest"] in str(detail["data"]), "artifact lookup lost its content-addressed reference")
        page = query("events.read", {"afterCommitSeq": 0})
        require(page["page"]["hasMore"] and 0 < len(page["data"]["events"]) <= 50, "the default context inlined or discarded the entire journal")
        require(provider_count() == before, "bounded read context caused an inference request")
        record("large-context-coverage", canonicalEntities=len(entities), canonicalOrders=len(orders), point=fixed,
               modelRequestsBefore=before, modelRequestsAfter=provider_count())
