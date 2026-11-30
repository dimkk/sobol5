"""Reconstruct the installed MC-30 measurement from the original MCP response bytes."""
import base64
import hashlib
import json
import re

from assess import require as verify


def bounded_context(rows):
    checked = 0
    def require(value, reason):
        nonlocal checked
        verify(value, reason)
        checked += 1

    def one(action):
        items = [r for r in rows if r["action"] == action]
        require(len(items) == 1, "missing or duplicate " + action)
        return items[0]

    writes = one("native.mcp-seed-ledger")["receipts"]
    require(len(writes) == 250 and all(len({r[k] for r in writes}) == 250
            for k in ("id","requestId","operation","commitSeq","revision")), "missing distinct native order receipts")
    for prev, curr in zip(writes,writes[1:]):
        require(curr["commitSeq"] > prev["commitSeq"] and curr["revision"] > prev["revision"], "seed history reordered")
    stored = one("native.artifact-retained")
    marker = stored["payloadMarker"]
    require(re.fullmatch(r"retained-context-body-[a-f0-9-]{36}",marker), "unexpected public fixture marker")
    original = ((marker+"\n")*2500).encode()
    blob = "sha256:"+hashlib.sha256(original).hexdigest()
    oid = hashlib.sha1(f"blob {len(original)}\0".encode()+original).hexdigest()
    receipt = stored["receipt"]
    ref = stored["artifact"]
    file, = receipt["inputs"]
    require(len(original) == stored["byteLength"] > 65536 and ref == {"id":file["id"],"digest":blob}
            and file["oid"] == oid and file["digest"] == blob and receipt["workOrderId"] == writes[0]["id"]
            and receipt["commitSeq"] > writes[-1]["commitSeq"], "retained source bytes do not reproduce")
    summary = one("large-context-coverage")
    fixed = {"branchId":receipt["scope"]["branchId"],"commitSeq":receipt["commitSeq"]}
    require(summary["point"] == {"mode":"at",**fixed} and
            summary["modelRequestsBefore"] == summary["modelRequestsAfter"] == 0, "changed cut or model traffic")
    documents = {}
    wire = [r for r in rows if r["action"] == "mcp.wire-body"]
    values = [r["op"] for r in wire]
    require(values == sorted(values,key=("organization.get","workOrders.list","artifact.get","events.read").index),
            "wire operations out of order")
    for r in wire:
        raw = base64.b64decode(r["bodyBase64"],validate=True)
        require(0 < r["byteLength"] == len(raw) <= 65536 and hashlib.sha256(raw).hexdigest() == r["sha256"]
                and marker.encode() not in raw and r["mediaType"] == "application/json","invalid MCP wire bytes")
        rpc = json.loads(raw)
        require(rpc["jsonrpc"] == "2.0" and rpc["result"]["isError"] is False,"wire response is not successful MCP")
        data = rpc["result"]["structuredContent"]
        require(all(data["readPoint"][k] == v for k,v in fixed.items()) and
                data["readPoint"]["branchRevision"] == receipt["branchRevision"],"response belongs to another cut")
        documents.setdefault(r["op"],[]).append(data)

    def pages(op, key):
        collection, seen, cursors = {}, set(), set()
        for i, result in enumerate(documents[op]):
            page, values = result["page"], result["data"][key]
            ids = {v["id"] for v in values}
            require(0 < len(values) == page["returned"] == len(ids) <= 50 and not ids & seen, "duplicate or oversized page")
            more = i+1 < len(documents[op])
            cursor = page["nextCursor"]
            require(page["hasMore"] is more and ((isinstance(cursor,str) and cursor and cursor not in cursors)
                    if more else cursor is None), "missing or repeated continuation")
            cursors.add(cursor)
            seen.update(ids)
            collection.update((v["id"],v) for v in values)
        return collection

    entities = pages("organization.get","entities")
    orders = pages("workOrders.list","items")
    require(len(entities) == summary["canonicalEntities"] >= 500 and
            len(orders) == summary["canonicalOrders"] == 250 and set(orders) == {r["id"] for r in writes}
            and set(orders) <= entities.keys(), "returned orders do not reproduce the seeded large organization")
    for i,row in enumerate(writes):
        require(orders[row["id"]]["title"] == entities[row["id"]]["title"] == f"Context page {i}",
                "canonical pages assigned a different order")
    metadata, = documents["artifact.get"]
    observed = one("mcp.metadata-result")
    item = metadata["data"]["artifact"]
    require(observed["artifact"] == ref and observed["data"] == metadata["data"] and
            {k:item[k] for k in ref} == ref and item["sizeBytes"] == len(original) and
            item["producerWorkOrderId"] == writes[0]["id"] and item["name"] == file["path"],"artifact metadata detached from its native import")
    journal, = documents["events.read"]
    events = journal["data"]["events"]
    require(0 < len(events) == journal["page"]["returned"] <= 50 and journal["page"]["hasMore"]
            and journal["page"]["nextCursor"] and all(e["branchId"] == fixed["branchId"] and
            e["commitSeq"] <= fixed["commitSeq"] for e in events), "journal not bounded on the same branch")
    return checked
