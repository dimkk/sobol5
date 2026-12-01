"""Public receipts exchanged by independent Linux receivers; the product stays offline."""
import contextlib
import json
import os
from pathlib import Path
import re
import time
import threading
import urllib.error
from uuid import UUID

from office_mcp_scenario import owner_command, owner_browser, receive, request_id, send


def signal(directory, name, value):
    path = directory / "out" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".partial")
    with temporary.open("x") as out:
        json.dump(value, out, sort_keys=True)
    if path.exists():
        raise AssertionError("rendezvous output already exists")
    os.replace(temporary, path)


def await_signal(directory, name):
    path = directory / "in" / name
    timeout = time.monotonic() + 900
    while not path.exists():
        if name in {"graded-a.json", "graded-b.json"} and (directory / "in/reviewer-failed").is_file():
            raise AssertionError("independent host failed before issuing " + name)
        if time.monotonic() >= timeout:
            raise TimeoutError("independent host did not supply " + name)
        time.sleep(.5)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 131072:
        raise ValueError("invalid public control receipt")
    return json.loads(path.read_bytes())


def validate_target(handle):
    if (set(handle) != {"schemaVersion", "authority", "reservation"}
            or handle["schemaVersion"] != "sobol.cutover.target.v1"
            or not re.fullmatch(r"[0-9a-f]{32}", handle["authority"])
            or str(UUID(handle["reservation"])) != handle["reservation"]):
        raise AssertionError("native owner returned an invalid receiving reservation")


def reserve(origin, owner, http):
    request = {"op": "cutover.target", "requestId": request_id()}
    target = owner_command(origin, owner, http, request)
    validate_target(target)
    if owner_command(origin, owner, http, request) != target:
        raise AssertionError("retry changed the installation's reserved receiver identity")
    return target


def status(origin, owner, http, scope):
    return owner_command(origin, owner, http, {"op": "cutover.status", "scope": scope})


def reject_owner(origin, owner, http, body, reason):
    try:
        owner_command(origin, owner, http, body)
    except urllib.error.HTTPError as exc:
        result = json.loads(exc.read(16384))
        if exc.code != (403 if reason == "FORBIDDEN" else 409) or result.get("error") != reason:
            raise AssertionError("cutover refused with a different HTTP status or reason") from exc
        return {"request":body, "httpStatus":exc.code, "response":result}
    else:
        raise AssertionError("native owner accepted conflicting host authority")


def assert_retired(origin, owner, http, scope, sealed):
    current = status(origin, owner, http, scope)
    if current["phase"] != "source-retired" or current["sealDigest"] != sealed["sealDigest"]:
        raise AssertionError("retired state or seal digest disappeared after restart")
    return current


def retire(origin, owner, http, scope, expected, sha, directory):
    envelope = await_signal(directory, "target.json")
    handle = envelope["target"]
    validate_target(handle)
    body = {"op": "cutover.retire", "scope": scope, "expected": expected,
            "manifestDigest": "sha256:" + sha, "target": handle}
    result = owner_command(origin, owner, http, body)
    current = assert_retired(origin, owner, http, scope, result)
    if (current["authority"] == handle["authority"] or current["generation"] <= expected["activationGeneration"]
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", result["sealDigest"])):
        raise AssertionError("source retirement did not advance or did not bind a different receiver")
    return {"target": handle, "seal": result["seal"], "sealDigest": result["sealDigest"],
            "retiredGeneration": current["generation"]}


def activate(origin, owner, http, scope, expected, native, pinned_seal):
    before = status(origin, owner, http, scope)
    if before["phase"] != "restore-awaiting-cutover" or before["authority"] != native["target"]["authority"]:
        raise AssertionError("cold target did not remain fenced pending owner handover")
    if native["sealDigest"] != pinned_seal:
        raise AssertionError("independent donor receipt differs from transported native seal")
    body = {"op": "cutover.activate", "scope": scope, "expected": expected,
            "seal": native["seal"], "expectedSealDigest": pinned_seal}
    result = owner_command(origin, owner, http, body)
    after = status(origin, owner, http, scope)
    if (result["phase"] != "paused" or after["phase"] != "receiver-authorized"
            or after["sealDigest"] != pinned_seal or after["generation"] <= before["generation"]):
        raise AssertionError("authorized target did not advance exactly its own paused lineage")
    return {"phase": after["phase"], "authority": after["authority"], "generation": after["generation"],
            "sealDigest": after["sealDigest"]}


def owner_rpc(args, origin, secret, tag, operation, input_value, denied=None):
    return public_rpc(args, origin, secret, "sobol.office" + tag, {"operation": operation, "input": input_value}, denied)


@contextlib.contextmanager
def owner_rpc_channel(args, origin, secret):
    with owner_browser(args, origin, secret, rpc_only=True) as browser:
        if receive(browser) != {"ready": True}:
            raise AssertionError("owner browser did not establish a native RPC identity")
        lock = threading.Lock()
        def exchange(tag, payload):
            with lock:
                send(browser, {"tag": tag, "payload": payload})
                return receive(browser)["exit"]
        yield exchange
        send(browser, {"stop": True})
        if browser.wait(timeout=30):
            raise AssertionError("owner RPC browser did not shut down normally")


@contextlib.contextmanager
def use_owner_rpc_channel(args, origin, secret):
    with owner_rpc_channel(args, origin, secret) as exchange:
        previous = getattr(args, "owner_channel", None)
        args.owner_channel = (origin, secret, exchange)
        try:
            yield
        finally:
            args.owner_channel = previous


def rpc_exit(args, origin, secret, tag, payload):
    current = getattr(args, "owner_channel", None)
    if current and current[:2] == (origin, secret):
        return current[2](tag, payload)
    with owner_rpc_channel(args, origin, secret) as exchange:
        return exchange(tag, payload)


def public_rpc(args, origin, secret, tag, payload, denied=None):
    reply = rpc_exit(args, origin, secret, tag, payload)
    if denied:
        error = reply.get("cause") if reply["_tag"] == "Failure" else (reply.get("value") or {}).get("error")
        if not error or denied not in json.dumps(error):
            raise AssertionError("native owner mutation did not receive the required denial")
        return None
    if reply["_tag"] != "Success":
        raise AssertionError("authorized owner RPC failed for " + tag)
    return reply["value"]
