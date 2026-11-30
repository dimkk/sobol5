#!/usr/bin/env python3
"""Case-scoped evidence from an independently started Handoff 2 installation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
import copy
import gzip
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from installed import digest, launch
from native_mcp import Mcp, ProtocolFailure
from office_mcp_scenario import administrative_token, change_grant
from resource_scenario import address, descriptor

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE / "contracts"
MODERN = "2026-07-28"
LEGACY = "2025-06-18"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode()


class Evidence:
    def __init__(self, args):
        self.dir = args.output
        self.dir.mkdir(parents=True, exist_ok=False)
        frozen = (HERE / "MCP_ACCEPTANCE.md").read_text()
        ids = re.findall(r"^\| (MC-\d+) \|", frozen, flags=re.M)
        require(ids == [f"MC-{i:02}" for i in range(1, 31)], "unexpected frozen case inventory")
        self.cases = {i: {"status": "NOT_RUN"} for i in ids}
        self.subject = {"generation": args.generation, "runtimeSha256": args.runtime_sha256}
        self.pins = {str(path.relative_to(HERE)): digest(path) for path in [
            HERE / "MCP_ACCEPTANCE.md", HERE / "native_mcp.py", HERE / "installed.py",
            HERE / "office_mcp_scenario.py", HERE / "resource_scenario.py", HERE / "mcp_receiver_owner.mjs", Path(__file__).resolve(),
            CONTRACTS / "mcp-tools.v1.json", CONTRACTS / "mcp-tool-catalog.v1.json",
            CONTRACTS / "fixtures/requests.valid.json"]}
        self.lock = threading.Lock()
        self.global_error = None
        self.save()

    def save(self):
        disposition = "PASS" if all(c["status"] == "PASS" for c in self.cases.values()) else "HOLD"
        index = {"schema": "sobol.installed-mcp-cases.v1", "disposition": disposition,
                 "subject": self.subject, "verifierFiles": self.pins, "cases": self.cases,
                 "receiverError": self.global_error}
        dest = self.dir / "index.json"
        dest.with_suffix(".tmp").write_text(json.dumps(index, sort_keys=True, indent=2) + "\n")
        dest.with_suffix(".tmp").replace(dest)

    @contextlib.contextmanager
    def attempt(self, case, *, partial=None):
        rows = []

        def record(action, **fields):
            with self.lock:
                rows.append({"ordinal": len(rows) + 1, "action": action, **fields})

        try:
            yield record
        except (AssertionError, RuntimeError, KeyError, OSError, ValueError, subprocess.SubprocessError) as exc:
            self.cases[case] = {"status": "FAIL", "reason": str(exc)[:450]}
        else:
            require(rows, "a case cannot pass without raw observations")
            self.cases[case] = {"status": "PARTIAL", "remaining": partial} if partial else {"status": "PASS"}
        finally:
            dest = self.dir / (case + ".json.gz")
            dest.write_bytes(gzip.compress(canonical(rows), mtime=0))
            self.cases[case].update(evidence=dest.name, sha256=digest(dest), observations=len(rows))
            self.save()


def captured(record, action, request, run):
    try:
        result = run()
    except Exception as exc:
        record(action, request=request, error={"type": type(exc).__name__, "message": str(exc)})
        raise
    record(action, request=request, response=result)
    return result


def native_call(record, client, name, payload):
    return captured(record, "mcp.tools/call", {"name": name, "arguments": payload},
                    lambda: client.call(name, payload))


def denied(record, client, name, payload, code):
    try:
        native_call(record, client, name, payload)
    except ProtocolFailure as exc:
        require(re.search(r"(?<![A-Z_])" + re.escape(code) + r"(?![A-Z_])", str(exc)),
                "expected " + code + ", received " + str(exc))
        return
    raise AssertionError("denied action succeeded: " + name)


def schema_denied(record, client, name, payload):
    try:
        native_call(record, client, name, payload)
    except ProtocolFailure as exc:
        require(re.search(r"SCHEMA_INVALID|INVALID_ARGUMENT|invalid (input|tool arguments)|additional properties|excess propert", str(exc), re.I),
                "expected native schema validation: " + str(exc)[:350])
        return
    raise AssertionError("invalid closed-schema payload succeeded")


def db_rows(record, path, sql, values=()):
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(sql, values).fetchall()
    record("receiver.read-only-sqlite", sql=sql, parameters=values, rows=rows)
    return rows


def snapshot(scope, args=None, point=None):
    return {"scope": scope, "args": args or {}, "readPoint": point or {"mode": "live"}}


def qualify(args, evidence):
    require(digest(args.archive) == args.runtime_sha256, "wrong delivered archive")
    specs = json.loads((CONTRACTS / "mcp-tool-catalog.v1.json").read_bytes())
    book = {row["operation"]: row for row in specs["operations"]}
    schemas = {t["name"]: t for t in json.loads((CONTRACTS / "mcp-tools.v1.json").read_bytes())["tools"]}
    fixtures = {row["name"]: row["payload"]["input"] for row in json.loads(
        (CONTRACTS / "fixtures/requests.valid.json").read_bytes())}
    name = lambda op: book[op]["mcpName"]
    require(set(schemas) == {r["mcpName"] for r in book.values()} and len(schemas) == 36,
            "frozen Sobol operations and per-tool schemas differ")
    with launch(args.kit, args.generation, True) as (origin, secret, session_id, client, db,
                                                      restart, standard_turn, provider_count, witness):
        token = administrative_token(origin, secret, client.http)
        with evidence.attempt("MC-01") as record:
            for version in specs["transport"]["mcpProtocolVersionsObserved"]:
                probe = Mcp(origin, client.token)
                if version == LEGACY:
                    welcome = captured(record, "mcp.initialize", {"protocolVersion": version}, probe.initialize)
                    require(welcome["protocolVersion"] == version, "legacy protocol was not negotiated")
                elif version == MODERN:
                    probe.protocol = version
                    discovery = captured(record, "mcp.server/discover", {"protocolVersion": version},
                                         lambda: probe.post("server/discover", {}))
                    require(version in discovery["supportedVersions"] and discovery["resultType"] == "complete",
                            "modern stateless discovery did not support the required version")
                else:
                    raise AssertionError("unrecognized native protocol " + version)
                catalog = captured(record, "mcp.tools/list", {"protocolVersion": version}, probe.catalog)
                require({n for n in catalog if n.startswith("sobol_")} == set(schemas),
                        "extra or missing Sobol operation")
                for tool, expected in schemas.items():
                    for field in ("inputSchema", "outputSchema"):
                        require(canonical(catalog[tool][field]) == canonical(expected[field]),
                                version + " " + tool + " differs in " + field)
                # A directly submitted, unlisted generic Sobol command must be rejected by dispatch.
                try:
                    native_call(record, probe, "sobol_command", {})
                except ProtocolFailure as exc:
                    require(re.search(r"not found|unknown tool", str(exc), re.I), "generic lookup failed unexpectedly")
                else:
                    raise AssertionError("native registry dispatched an unlisted generic command")
        client.initialize()

        def owner(record, operation, payload):
            tag = "sobol.officeCommand" if book[operation]["kind"] == "mutation" else "sobol.officeQuery"
            frame = {"tag": tag, "payload": {"operation": operation, "input": payload}}
            def invoke():
                message = {"origin": origin, "bootstrap": secret, **frame}
                proc = subprocess.run([args.kit / "generation/bin/node", HERE / "mcp_receiver_owner.mjs"],
                                      input=canonical(message), stdout=subprocess.PIPE, check=True, timeout=30)
                return json.loads(proc.stdout)
            reply = captured(record, "native.owner-rpc", frame, invoke)
            require(reply["_tag"] == "Success", "native owner RPC failed")
            return reply["value"]

        def create_request():
            return {**fixtures["organization.create"], "requestId": str(uuid4()), "expected": {"policyRevision": 1}}

        scope = None
        other_scope = None
        with evidence.attempt("MC-28") as record:
            create = create_request()
            denied(record, client, name("organization.create"), create, "FORBIDDEN")
            initial = owner(record, "organization.create", create)
            require(initial["status"] == "succeeded", "native owner bootstrap did not succeed")
            scope = initial["resultRef"]["scope"]
            require(owner(record, "organization.create", create) == initial, "bootstrap retry changed its receipt")
            branch = owner(record, "branches.list", snapshot(scope))["data"]["items"]
            require(len(branch) == 1 and branch[0]["executionState"] == "paused" and
                    branch[0]["activationGeneration"] == 0, "bootstrap created an active branch")
            wallet = owner(record, "resources.get", snapshot(scope))["data"]
            require(wallet["groups"] == [], "bootstrap supplied a funding account")
            query = "SELECT org,branch,advisor FROM sobol_control_branches ORDER BY org"
            before = db_rows(record, db, query)
            require(len(before) == 1 and list(before[0][:2]) == [scope["organizationId"], scope["branchId"]],
                    "duplicate bootstrap created a second organization")
            fresh = owner(record, "organization.create", create_request())
            require(fresh["status"] == "succeeded", "second independent bootstrap was rejected")
            other_scope = fresh["resultRef"]["scope"]
            after = db_rows(record, db, query)
            ids = [str(UUID(identifier)) for row in after for identifier in row[:2]]
            require(len(after) == 2 and len(set(ids)) == 4 and len({row[2] for row in after}) == 2 and
                    all(row[2] for row in after), "organization, branch or advisor IDs were not fresh")
        require(scope is not None, "native receiver did not obtain an organization")
        ops = ["organization.get", "workOrders.list", "operation.get", "workOrder.create", "branches.list",
               "resources.get", "events.read"]
        permissions = sorted({book[op]["neededPermission"] for op in ops})
        with evidence.attempt("MC-07", partial="Advisor, keeper and executor identities and filtered counts/links remain unmeasured.") as record:
            denied(record, client, name("organization.get"), snapshot(scope), "FORBIDDEN")
            grant = captured(record, "native.owner-http.grant", {"scope": scope, "permissions": permissions},
                lambda: change_grant(origin, token, client.http, session_id, scope, 1, "control.grant", permissions))
            require(grant["policyRevision"] > 1, "native grant did not advance policy")
            native_call(record, client, name("organization.get"), snapshot(scope))
            require(other_scope is not None, "second independent organization unavailable")
            denied(record, client, name("organization.get"), snapshot(other_scope), "FORBIDDEN")

        def read(record, operation, arg=None, point=None):
            return native_call(record, client, name(operation), snapshot(scope, arg, point))

        def new_work(record):
            branch = next(row for row in read(record, "branches.list")["data"]["items"] if row["id"] == scope["branchId"])
            head = read(record, "organization.get")["readPoint"]
            return {"scope": scope, "requestId": str(uuid4()), "expected": {
                "branchRevision": head["branchRevision"], "policyRevision": branch["policyRevision"],
                "activationGeneration": branch["activationGeneration"]},
                "args": {**fixtures["workOrder.create"]["args"], "title": "Receiver " + str(uuid4()), "assigneeId": None}}

        with evidence.attempt("MC-04") as record:
            observer = Mcp(origin, client.token)
            observer.initialize()
            work = new_work(record)
            tool = name("workOrder.create")
            def confirmed():
                receipt = native_call(record, observer, name("operation.get"),
                                      snapshot(scope, {"requestId": work["requestId"]}))["data"]["receipt"]
                require(receipt["status"] == "succeeded" and receipt["requestId"] == work["requestId"],
                        "independent connection did not see the commit while ACK remained unread")
                return receipt
            observed = captured(record, "mcp.unread-response-close", {"name": tool, "arguments": work},
                                lambda: client.lose_reply_after(tool, work, confirmed))
            require(native_call(record, observer, tool, work) == observed, "exact retry after lost ACK changed receipt")
            require([x["id"] for x in read(record, "workOrders.list")["data"]["items"]] == [observed["resultRef"]["id"]],
                    "lost ACK did not leave exactly one work order")

        with evidence.attempt("MC-05") as record:
            base = new_work(record)
            before = read(record, "organization.get")["data"]["entities"]
            start_cut = read(record, "organization.get")["readPoint"]
            payloads = [base, {**base, "requestId": str(uuid4()), "args": {**base["args"], "title": "Receiver " + str(uuid4())}}]
            barrier = threading.Barrier(2, timeout=15)
            def race(payload):
                runner = Mcp(origin, client.token)
                runner.initialize()
                barrier.wait()
                try:
                    result = native_call(record, runner, name("workOrder.create"), payload)
                except ProtocolFailure as exc:
                    require("STALE_REVISION" in str(exc), "concurrent CAS failed for the wrong reason")
                    return None
                require(result["status"] == "succeeded", "CAS winner did not receive its durable receipt")
                return result
            with ThreadPoolExecutor(max_workers=2) as pool:
                winners = [r for r in pool.map(race, payloads) if r is not None]
            require(len(winners) == 1, "expected exactly one admissible concurrent write")
            winner = winners[0]
            after = read(record, "organization.get")["data"]["entities"]
            old = {e["id"] for e in before}
            added = [e for e in after if e["id"] not in old]
            require(old <= {e["id"] for e in after} and len(added) == 2 and
                    winner["resultRef"]["id"] in {e["id"] for e in added},
                    "concurrent CAS partially mutated the canonical graph")
            fixed = {"mode": "at", "branchId": scope["branchId"], "commitSeq": start_cut["commitSeq"]}
            require(read(record, "organization.get", point=fixed)["data"]["entities"] == before,
                    "fixed cut changed after the competing commands")
            canonical_receipt = read(record, "operation.get", {"requestId": winner["requestId"]})["data"]["receipt"]
            require(canonical_receipt == winner, "CAS result differs from durable operation.get")
            loser = next(p for p in payloads if p["requestId"] != winner["requestId"])
            rejected = read(record, "operation.get", {"requestId": loser["requestId"]})["data"]["receipt"]
            require(rejected["status"] == "rejected" and rejected["error"]["code"] == "STALE_REVISION"
                    and rejected["resultRef"] is None, "loser acquired a domain result")
            rows = db_rows(record, db,
                           "SELECT request,operation_id,json_extract(receipt,'$.status') "
                           "FROM sobol_control_commits WHERE request IN (?,?) ORDER BY request",
                           [p["requestId"] for p in payloads])
            require(rows == sorted([(winner["requestId"], winner["operationId"], "succeeded"),
                                    (loser["requestId"], rejected["operationId"], "rejected")]),
                    "durable intents differ from the writer and denial receipts")

        with evidence.attempt("MC-25") as record:
            work = new_work(record)
            tool = name("workOrder.create")
            observer = Mcp(origin, client.token)
            observer.initialize()
            def cancel_after_commit():
                receipt = native_call(record, observer, name("operation.get"),
                                      snapshot(scope, {"requestId": work["requestId"]}))["data"]["receipt"]
                require(receipt["status"] == "succeeded", "intent not durable before transport cancellation")
                cancel = {"requestId": client.sequence, "reason": "receiver stops waiting after commit"}
                captured(record, "mcp.notifications/cancelled", cancel,
                         lambda: client.post("notifications/cancelled", cancel, notify=True))
                return receipt
            receipt = captured(record, "mcp.cancel-and-close-unread-response",
                               {"name": tool, "arguments": work},
                               lambda: client.lose_reply_after(tool, work, cancel_after_commit))
            require(read(record, "operation.get", {"requestId": work["requestId"]})["data"]["receipt"] == receipt
                    and sum(row["id"] == receipt["resultRef"]["id"]
                            for row in read(record, "workOrders.list")["data"]["items"]) == 1,
                    "transport cancellation changed a committed domain intent")

        with evidence.attempt("MC-06") as record:
            import runtime_health
            home = db.parent.parent
            argv = runtime_health.t3_args(args.kit / "generation", home, home, urlsplit(origin).port)[:2]
            issued = subprocess.run([*argv, "auth", "session", "issue", "--subject", "mcp-client",
                                     "--scope", "orchestration:read", "--scope", "orchestration:operate",
                                     "--json", "--base-dir", home], check=True, stdout=subprocess.PIPE, timeout=30)
            identity = json.loads(issued.stdout)
            require(identity["sessionId"] != session_id, "second native session reused the granted identity")
            record("native.cli.issue", subject=identity["subject"], distinctSession=True)
            outsider = Mcp(origin, identity["token"])
            outsider.initialize()
            valid = snapshot(scope)
            native_call(record, client, name("organization.get"), valid)
            denied(record, outsider, name("organization.get"), valid, "FORBIDDEN")
            for extra in [{"actor": {"principalId": "installation-owner"}}, {"role": "owner"},
                          {"grants": ["sobol:read"]}, {"sessionId": session_id}]:
                schema_denied(record, outsider, name("organization.get"), {**valid, **extra})
            denied(record, outsider, name("organization.get"), valid, "FORBIDDEN")

        with evidence.attempt("MC-12") as record:
            require(witness is not None and provider_count() == 0, "expected a fresh independent model witness")
            # The positive control proves the counter sees a real physical model request.
            control = captured(record, "receiver.standard-native-turn", {"modelBoundary": "loopback-deterministic"},
                               standard_turn)
            require(control["physicalRequests"] == provider_count() == 1, "model witness positive control failed")
            def measure():
                tables = ["sobol_org_events", "sobol_org_branches", "sobol_org_versions", "sobol_org_receipts",
                          "sobol_control_commits", "sobol_model_attempts", "sobol_tool_reservations",
                          "sobol_control_declared_effects", "orchestration_v2_effect_outbox",
                          "orchestration_v2_projection_run_attempts", "orchestration_v2_projection_runtime_requests",
                          "orchestration_v2_projection_turn_items"]
                with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                    conn.execute("BEGIN")
                    observations = {}
                    for table in tables:
                        cells = [canonical(list(row)) for row in conn.execute("SELECT * FROM " + table)]
                        rows = sorted(hashlib.sha256(cell).hexdigest() for cell in cells)
                        observations[table] = {"rows": len(rows), "rowDigests": rows}
                state = {"tables": observations, "physicalModelRequests": provider_count(),
                         "physicalRequestDigests": list(witness.request_digests)}
                record("receiver.replay-witness", **state)
                return state
            prior = measure()
            live = read(record, "organization.get")
            at = {"mode": "at", "branchId": scope["branchId"], "commitSeq": live["readPoint"]["commitSeq"]}
            for op in ("organization.get", "branches.list", "resources.get", "workOrders.list", "events.read"):
                params = {"afterCommitSeq": 0} if op == "events.read" else {}
                first = read(record, op, params, at)
                require(read(record, op, params, at) == first, op + " changed during read-only replay")
            require(read(record, "organization.get")["data"] == live["data"], "canonical live state changed")
            require(measure() == prior, "read-only replay changed canonical state, model, tools or outbox evidence")

        with evidence.attempt("MC-13", partial="Legacy ordinal-only native events and retained timestamp gaps are not present in this fresh organization.") as record:
            before_creation = {"mode": "time", "branchId": scope["branchId"],
                               "recordedAt": "1970-01-01T00:00:00.000Z", "resolution": "at_or_before"}
            denied(record, client, name("organization.get"), snapshot(scope, point=before_creation),
                   "HISTORY_TIME_UNAVAILABLE")
            events = read(record, "events.read", {"afterCommitSeq": 0})
            require(events["data"]["events"] and all(e["observation"] == "domain" and
                    e["sourceOccurredAt"] is None for e in events["data"]["events"]),
                    "fresh control history synthesized a native event or timestamp")

        with evidence.attempt("MC-18") as record:
            probe = Mcp(origin, client.token)
            welcome = captured(record, "mcp.initialize", {"protocolVersion": LEGACY}, probe.initialize)
            require(welcome["protocolVersion"] == LEGACY and
                    welcome["capabilities"]["resources"]["subscribe"] is False,
                    "this installed legacy profile did not advertise absent push")
            uri = address(descriptor(scope, "state", None))
            try:
                captured(record, "mcp.resources/subscribe", {"uri": uri},
                         lambda: probe.post("resources/subscribe", {"uri": uri}))
            except ProtocolFailure as exc:
                require(re.search(r"not supported|unavailable|not found|not enabled|does not support|unsupported", str(exc), re.I),
                        "subscription was refused for a reason unrelated to capability")
            else:
                raise AssertionError("legacy subscription unexpectedly succeeded")
            record("receiver.push-profile", protocol=LEGACY, capability=False, push="NOT_QUALIFIED", pollRequests=0)

        with evidence.attempt("MC-27") as record:
            good = new_work(record)
            native_call(record, client, name("organization.get"), snapshot(scope))
            schema_denied(record, client, name("organization.get"), {**snapshot(scope), "extra": "unexpected"})
            overlong = {**good, "args": {**good["args"], "description": "x" * 4097}}
            schema_denied(record, client, name("workOrder.create"), overlong)
            for value in (0.5, 9007199254740992):
                budget = copy.deepcopy(fixtures["budget.allocate"])
                budget.update(scope=scope, requestId=str(uuid4()), expected=good["expected"])
                budget["args"].update(sourceScope=scope, targetScope=other_scope,
                                      targetExpected=good["expected"])
                budget["args"]["amount"]["money"]["minorUnits"] = value
                schema_denied(record, client, name("budget.allocate"), budget)
            denied(record, client, name("organization.get"), snapshot(scope, point={
                "mode": "at", "branchId": other_scope["branchId"], "commitSeq": initial["commitSeq"]}),
                "READ_POINT_MISMATCH")
            require(read(record, "organization.get")["readPoint"]["branchRevision"] == good["expected"]["branchRevision"],
                    "rejected malformed parameters changed branch state")
        with evidence.attempt("MC-08", partial="Provider binding generation and subscription termination require a live provider and stream.") as record:
            native_call(record, client, name("organization.get"), snapshot(scope))
            branch = next(row for row in read(record, "branches.list")["data"]["items"] if row["id"] == scope["branchId"])
            captured(record, "native.owner-http.revoke", {"scope": scope, "permissions": permissions},
                     lambda: change_grant(origin, token, client.http, session_id, scope, branch["policyRevision"],
                                          "control.revoke", permissions))
            denied(record, client, name("organization.get"), snapshot(scope), "FORBIDDEN")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--runtime-sha256", required=True)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--output", type=Path, required=True, help="new directory for index and raw observations")
    parser.add_argument("--require-complete", action="store_true", help="also exit nonzero for missing/partial cases")
    args = parser.parse_args()
    args.kit = args.kit.resolve(strict=True)
    evidence = Evidence(args)
    try:
        qualify(args, evidence)
    except Exception as exc:
        evidence.global_error = {"type": type(exc).__name__, "reason": str(exc)[:450]}
        evidence.save()
        raise
    status = [c["status"] for c in evidence.cases.values()]
    print(json.dumps({"cases": {key: status.count(key) for key in sorted(set(status))},
                      "index": str(evidence.dir / "index.json")}))
    if "FAIL" in status or args.require_complete and any(s != "PASS" for s in status):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
