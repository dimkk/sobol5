"""Report bounded observations from original repair and transfer evidence in the current product run."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import zipfile

from capture_repair_originals import api, one, require


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def inspect_repair(root, variant):
    receipt = json.loads((root / "repair-input" / variant / "receipt.json").read_bytes())
    phases = {row["phase"]: row for row in receipt["verified"] if "phase" in row}
    result = {}
    for step in (8, 12, 14, 15, 17, 19):
        row = phases[f"E2E-01.S{step:02d}"]
        if step in (14, 19):
            slot = "rejection" if step == 14 else "acceptance"
            final = receipt["terminal"]["comparison"]["observation"]["awards"][slot]["nativeFinalization"]
            require(all(row[k] == final[k] for k in ("receipt","command","calls","binding","rejectedCommands")), "detached reviewer observation")
            row = final
        command = row["delegationRequest"] if step == 8 else row["command"]
        signed = row["delegation"] if step == 8 else row["receipt"]
        calls = row["calls"]
        result[str(step)] = {
            "issuedScope": digest(command["scope"]), "expected": digest(command["expected"]),
            "nativeReceiptSeq": signed["commitSeq"], "nativeAuditMatches": signed["audit"]["expected"] == command["expected"],
            "grantChanges": [{"operation": g["operation"], "scope": digest(g["scope"]), "rights": g["permissions"],
                              "commit": g["commitSeq"]} for g in row["grants"]],
            "calls": [{"operation": c.get("operation"), "guardScope": digest(c["guardScope"]) if "guardScope" in c else None,
                       "expectedMatches": c["expected"] == command["expected"] if "expected" in c else None,
                       "sameInput": c.get("inputSha256") == digest(command), "sameResult": c.get("resultSha256") == digest(signed)}
                      for c in calls]}
    return result


def inspect_accounting(root, variant):
    receipt = json.loads((root / "repair-input" / variant / "receipt.json").read_bytes())
    original = receipt["terminal"]["comparison"]["observation"]
    phases = {r.get("phase"):r for r in receipt["verified"]}
    repair, allowance = phases["E2E-01.S16"], phases["E2E-01.S15"]
    child = allowance["producerWorkOrderId"]
    ids = repair["physicalRequestSha256"]
    received = original["providerReceived"]
    holds = [r for r in receipt["verified"] if r.get("phase") == "installed-wire-reservation"]
    totals = {"inputTokens":0,"outputTokens":0,"moneyMinorXTS":0}
    require(len(ids) == len(set(ids)) and len(ids) == len(repair["physicalPlan"]["requests"]), "ambiguous repair sequence")
    for body, request in zip(ids,repair["physicalPlan"]["requests"],strict=True):
        [remote] = [r for r in received if r["acceptedOrdinal"] == request["ordinal"]]
        [hold] = [r for r in holds if r["ordinal"] == request["ordinal"]]
        [ledger] = hold["committedReserves"]
        [route] = [r for r in original["physicalRoutes"] if r["body_digest"] == body]
        paid = route["settledAmount"]
        [profile] = [p for p in original["providers"] if p["providerId"] == remote["providerId"] and p["port"] == remote["port"]]
        actor = repair["repairAttempt"]
        require(route["model_id"] == "t3."+digest([profile["instanceId"],profile["selection"]]) and
                route["session_id"] == actor["nativeSessionId"] and route["generation"] == actor["generation"]
                and ledger["run_id"] == actor["runId"] and route["reservedRev"] == ledger["rev"]
                and route["settledRev"] == hold["settledRevision"] and paid["money"]["minorUnits"] ==
                route["input_rate"]*route["settlement"][0]+route["output_rate"]*route["settlement"][1], "actor, rate or recipient differs")
        require(remote["sha256"] == hold["bodySha256"] == ledger["body_digest"] == body and
                route["attempt"] == ledger["attempt"] and ledger["settlement"] is None and
                route["turn_attempt"] == repair["repairAttempt"]["attemptId"] and route["work_order_id"] == child
                and route["reservedRev"] < route["settledRev"] and paid["money"]["currency"] == "XTS"
                and route["hold"] == json.loads(ledger["amount"]) and paid["tokens"] == sum(route["settlement"])
                and paid == hold["settledAmount"], "physical request, native reserve or terminal posting differs")
        totals["inputTokens"] += route["settlement"][0]
        totals["outputTokens"] += route["settlement"][1]
        totals["moneyMinorXTS"] += paid["money"]["minorUnits"]
    before, after = allowance["before"], allowance["after"]
    require(before["units"] == after["units"] and after["spent"] - before["spent"] == len(ids)
            and before["available"] - after["available"] == len(ids), "child allowance did not conserve units")
    return {"actualRepairPOSTs":len(ids), "repairBodyListSha256":digest(ids), "posted":totals,
            "allowance":before["units"], "spentBefore":before["spent"], "spentAfter":after["spent"],
            "externalPaid":original["paidProviderCharge"]}


def last_original(upstream, name):
    route = "repos/" + upstream["repository"]
    run = upstream["originRun"]
    listing = api(f"{route}/actions/runs/{run}/artifacts?name={name}&per_page=100")
    item = one(listing["artifacts"], name)
    require(item["workflow_run"]["id"] == run and item["workflow_run"]["head_sha"] == upstream["source"]
            and not item["expired"] and 0 < item["size_in_bytes"] <= 32 << 20, "different diagnostic original")
    raw = subprocess.check_output(["gh", "api", "--allow-escape-sequences", f"{route}/actions/artifacts/{item['id']}/zip"], timeout=180)
    require(len(raw) == item["size_in_bytes"] and "sha256:"+hashlib.sha256(raw).hexdigest() == item["digest"], "bad original ZIP")
    evidence = {"id": item["id"], "zip": item["digest"]}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        eligible = [z for z in archive.infolist() if z.filename == "receipt.json" and z.file_size <= 16 << 20]
        if not eligible:
            evidence["receiptPublished"] = False
            peer = [z for z in archive.infolist() if z.filename == "public/peer-failure.json" and z.file_size <= 64 << 10]
            if len(peer) == 1:
                raw_peer = json.loads(archive.read(peer[0]))
                if raw_peer.get("schema") == "sobol.cutover.peer-failure.v1":
                    evidence["peerJob"] = raw_peer.get("jobId")
                    evidence["peerPublication"] = raw_peer.get("publicationConclusion")
            return evidence
        require(len(eligible) == 1, "ambiguous original receipt")
        receipt = json.loads(archive.read(eligible[0]))
    rows = receipt.get("completed", receipt.get("verified", []))
    if not isinstance(rows, list):
        rows = []
    def label(value):
        return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,140}", value) else None
    failures = [r for r in rows if isinstance(r,dict) and r.get("disposition") == "hold"]
    evidence["nestedStops"] = [{"phase":label(r.get("phase")), "file":label(r.get("file")),
                                "line":r.get("line") if type(r.get("line")) is int else None,
                                "error":label(r.get("errorType")),
                                "reasonSha256":hashlib.sha256(r["reason"].encode()).hexdigest() if isinstance(r.get("reason"),str) else None}
                               for r in failures]
    evidence.update({"receiptPublished": True, "disposition": label(receipt.get("disposition")), "phase": label(receipt.get("phase")),
                     "file": label(receipt.get("file")), "line": receipt["line"] if type(receipt.get("line")) is int else None, "error": label(receipt.get("errorType")),
                     "reasonSha256": receipt.get("reasonSha256") or (hashlib.sha256(receipt["reason"].encode()).hexdigest() if isinstance(receipt.get("reason"),str) else None),
                     "completedCount": len(rows), "lastPhases": [label(r.get("phase")) for r in rows[-4:] if isinstance(r,dict)]})
    return evidence


if __name__ == "__main__":
    root = Path(os.environ["RUNNER_TEMP"])
    upstream = json.loads((root / "frozen/origin.json").read_bytes())
    result = {"source": upstream["source"], "originRun": upstream["originRun"],
              "repairGrants": {v: inspect_repair(root, v) for v in ("api", "mcp", "office")}}
    result["physicalAccounting"] = {v:inspect_accounting(root,v) for v in ("api","mcp","office")}
    print(json.dumps({"physicalAccounting":result["physicalAccounting"]},separators=(",",":")))
    names = ["experiment", "experiment-mcp", "experiment-office"] + [f"{v}-{role}" for v in ("api", "mcp", "office") for role in ("donor","receiver")]
    result["firstStopped"] = {name: last_original(upstream, f"h2-installed-{name}-{upstream['originAttempt']}") for name in names}
    with (root / "original-observations.json").open("x") as out:
        json.dump(result, out, sort_keys=True, separators=(",", ":"))
    for v, data in result["repairGrants"].items():
        print(json.dumps({"world":v,"grants":data},separators=(",",":")))
    print(json.dumps({"stopped":result["firstStopped"]},separators=(",",":")))
