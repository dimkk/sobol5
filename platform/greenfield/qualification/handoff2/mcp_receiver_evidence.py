"""Assertions and lossless case-scoped observations shared by the installed MCP receivers."""
import contextlib
import gzip
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import threading

from installed import digest
from native_mcp import ProtocolFailure

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE / "contracts"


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
            HERE / "office_mcp_scenario.py", HERE / "resource_scenario.py", HERE / "mcp_receiver_owner.mjs",
            HERE / "mcp_receiver_office.mjs", HERE / "mcp_receiver_push.py", HERE / "mcp_receiver_branches.py", HERE / "mcp_receiver_scale.py", HERE / "installed_mcp_cases.py",
            Path(__file__).resolve(),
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


