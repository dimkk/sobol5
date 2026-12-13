"""Fault injection for the installed Hermes workspace handler, in an isolated process."""
import contextlib
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys
from uuid import uuid4

root = Path(sys.argv[1]).resolve()
spec = importlib.util.spec_from_file_location("shim", root / "sobol_hermes.py")
shim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shim)
thread = str(uuid4())
work = root.parent / "work-orders" / thread
grant = dict(nativeSession="session", model=shim.MODEL, effort=shim.PROFILE["effort"], thread=thread,
             turnAttempt="attempt", workOrderId="order", generation=1, bearer="a" * 64,
             instanceId=shim.INSTANCE, shimDigest=shim.SHIM_DIGEST,
             profileDigest=hashlib.sha256(shim.PROFILE_BYTES).hexdigest(),
             endpoint="http://127.0.0.1:43344/api/sobol/v1/admit", mcpAuthorization="Bearer " + "X" * 43)


class Agent:
    interrupted = False

    def hard_interrupt(self):
        self.interrupted = True


class Response:
    @property
    def headers(self):
        return self

    def get_content_type(self):
        return "text/plain" if fault == "mime" else "application/json"

    def read(self, n):
        self.length = len(self.body[n:]) + int(fault == "short")
        return self.body[:n]


def digest(value):
    return hashlib.sha256(shim.encode(value)).hexdigest()


@contextlib.contextmanager
def post(url, wire, headers, timeout):
    request = json.loads(wire)
    assert request["kind"] == "office.tool.reserve"
    receipt = dict(thread=thread, workOrderId="order", generation=1, turnAttempt="attempt", sessionID="session",
                   context="this-turn", invocation=request["invocation"], allowed=False, error="tool_forbidden",
                   actionDigest=digest(["write_result", "deny.txt"]),
                   eventId="managed-tool." + digest([thread, "attempt", request["invocation"]]))
    response = Response()
    response.status = 200 if fault == "status" else 403
    if fault == "wire":
        raise OSError()
    if fault in receipt:
        receipt[fault] = "mismatch"
    elif fault == "extra":
        receipt["extra"] = True
    elif fault == "generic":
        receipt = {"allowed": False}
    elif fault == "missing":
        del receipt["actionDigest"]
    elif fault == "generation-bool":
        receipt["generation"] = True
    elif fault == "allowed-zero":
        receipt["allowed"] = 0
    response.body = shim.encode(receipt)
    if fault == "duplicate":
        response.body = b'{"allowed":false,' + response.body[1:]
    elif fault == "malformed":
        response.body = b'{'
    elif fault == "oversize":
        response.body += b' ' * 66000
    yield response


shim.post = post
cases = ["exact", "thread", "sessionID", "workOrderId", "generation", "turnAttempt", "context", "invocation",
         "actionDigest", "eventId", "allowed", "error", "generic", "generation-bool", "allowed-zero", "status",
         "extra", "missing", "duplicate", "malformed", "oversize", "mime", "wire", "short"]
work.parent.mkdir(mode=0o700, exist_ok=True)
assert not work.parent.is_symlink() and work.parent.stat().st_mode & 0o077 == 0
work.mkdir(mode=0o700)
try:
    for fault in cases:
        turn = shim.Turn(dict(grant), "session")
        turn.plan, turn.tools, turn.settled, turn.agent = {"context": "this-turn"}, {"write_result": {}}, 1, Agent()
        reply = json.loads(turn.handler("write_result")(dict(filename="deny.txt", content="not-authorized")))
        assert reply["ok"] is False
        assert (reply["error"] == "tool_forbidden") == (fault == "exact"), fault
        assert ("eventId" in reply) == (fault == "exact"), fault
        assert turn.failed == turn.agent.interrupted == (fault != "exact"), fault
        assert not (work / "results").exists()
    print("PASS", len(cases), "tool receipts, zero writes")
finally:
    shutil.rmtree(work)
