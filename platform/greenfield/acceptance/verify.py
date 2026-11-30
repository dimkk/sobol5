"""Read-only acceptance of a frozen single-box Sokoban level by a trusted verifier."""
import argparse
import base64
from collections import deque
import json
from pathlib import Path
import re
import subprocess
import tempfile

from freeze import canonical, publish_once, sha


HASH = re.compile("[0-9a-f]{64}")
TUPLE = {"workOrderId", "generation", "artifact", "input", "criteria", "plan"}
CRITERION = "sokoban.single-box.goal-reachable.v1"


def validate_tuple(t):
    if (set(t) != TUPLE or not isinstance(t["workOrderId"], str) or not t["workOrderId"]
        or type(t["generation"]) is not int or t["generation"] < 1
        or not all(isinstance(t[k], str) and HASH.fullmatch(t[k])
                   for k in ("artifact", "input", "criteria", "plan"))):
        raise ValueError("invalid work-order artifact tuple")


def solve(data):
    """Return a shortest legal move sequence for a small, enclosed, single-box board."""
    rows = data.decode("ascii").splitlines()
    if not rows or not 3 <= len(rows) <= 16 or not 3 <= len(rows[0]) <= 16:
        raise ValueError("unsupported board dimensions")
    width = len(rows[0])
    if any(len(row) != width for row in rows):
        raise ValueError("ragged board")
    board = "".join(rows)
    if (set(board) - set("# @$.") or any(board.count(char) != 1 for char in "@$.") or
        rows[0] != "#" * width or rows[-1] != "#" * width or
        any(row[0] != "#" or row[-1] != "#" for row in rows)):
        raise ValueError("expected one player, crate and goal inside walls")
    player, box, target = map(board.index, "@$.")
    initial = (player, box)
    queue = deque([initial])
    parents = {initial: None}
    while queue:
        player, box = state = queue.popleft()
        if box == target:
            moves = []
            while parents[state]:
                state, move = parents[state]
                moves.append(move)
            return "".join(reversed(moves))
        for move, delta in (("U", -width), ("D", width), ("L", -1), ("R", 1)):
            new = player + delta
            if board[new] == "#":
                continue
            pushed = box + delta if new == box else box
            if board[pushed] != "#" and (new, pushed) not in parents:
                parents[(new, pushed)] = (state, move)
                queue.append((new, pushed))
    return None


def observe(entries, criterion):
    cid = criterion.get("id")
    if (cid != CRITERION or set(criterion) != {"id", "path", "maxMoves"} or
        not isinstance(criterion["path"], str)):
        return {"criterion": cid, "status": "blocked", "reason": "unsupported criterion"}
    limit = criterion["maxMoves"]
    if type(limit) is not int or not 1 <= limit <= 100:
        return {"criterion": cid, "status": "blocked", "reason": "unsupported move limit"}
    entry = entries.get(criterion["path"])
    if not entry or entry["type"] != "file":
        return {"criterion": cid, "status": "repair", "reason": "required level missing"}
    data = base64.b64decode(entry["base64"], validate=True)
    event = {"criterion": cid, "path": criterion["path"], "contentSha256": sha(data)}
    try:
        solution = solve(data)
    except ValueError as error:
        return {**event, "status": "repair", "reason": str(error)}
    if solution is None or len(solution) > limit:
        return {**event, "status": "repair", "reason": "goal unreachable within move limit"}
    return {**event, "status": "pass", "moves": solution}


def load_inputs(store, expected, criteria):
    validate_tuple(expected)
    path = Path(store) / (expected["artifact"] + ".json")
    if path.is_symlink():
        raise ValueError("symlink in trusted artifact store")
    data = path.read_bytes()
    if sha(data) != expected["artifact"] or sha(canonical(criteria)) != expected["criteria"]:
        raise ValueError("artifact or criteria no longer match the trusted tuple")
    snapshot = json.loads(data)
    if snapshot.get("format") != "sobol.snapshot.v1" or not isinstance(snapshot.get("entries"), dict):
        raise ValueError("unsupported artifact")
    if (set(criteria) != {"version", "criteria"} or type(criteria["version"]) is not int or criteria["version"] != 1 or
        not isinstance(criteria["criteria"], list) or not criteria["criteria"] or
        not all(isinstance(c, dict) and isinstance(c.get("id"), str) for c in criteria["criteria"]) or
        len({c["id"] for c in criteria["criteria"]}) != len(criteria["criteria"])):
        raise ValueError("empty, ambiguous or unversioned criteria")
    return snapshot["entries"]


def verdict(store, expected, criteria):
    entries = load_inputs(store, expected, criteria)
    evidence = [observe(entries, c) for c in criteria["criteria"]]
    statuses = {e["status"] for e in evidence}
    decision = "blocked" if "blocked" in statuses else "repair" if "repair" in statuses else "accepted"
    return {"format": "sobol.verdict.v1", "binding": expected, "decision": decision, "evidence": evidence}


def openssl(data, key, signature=None):
    mode = [] if signature is None else ["-pubin"]
    public = subprocess.run(["openssl", "pkey", *mode, "-in", str(key), "-pubout", "-outform", "DER"],
                            check=True, capture_output=True).stdout
    # RFC 8410 Ed25519 SubjectPublicKeyInfo, followed by the 32-byte point.
    if len(public) != 44 or not public.startswith(bytes.fromhex("302a300506032b6570032100")):
        raise ValueError("verifier requires an Ed25519 key")
    with tempfile.TemporaryDirectory() as d:
        msg = Path(d) / "verdict"
        msg.write_bytes(data)
        cmd = ["openssl", "pkeyutl", "-rawin", "-inkey", str(key), "-in", str(msg)]
        if signature is None:
            return subprocess.run([*cmd, "-sign"], check=True, capture_output=True).stdout
        sig = Path(d) / "signature"
        sig.write_bytes(signature)
        subprocess.run([*cmd, "-verify", "-pubin", "-sigfile", str(sig)], check=True, capture_output=True)


def issue(store, expected, criteria, key):
    body = verdict(store, expected, criteria)
    signature = openssl(canonical(body), key)
    return {"body": body, "signature": base64.b64encode(signature).decode("ascii")}


def check(store, expected, criteria, key, receipt):
    body = receipt["body"]
    openssl(canonical(body), key, base64.b64decode(receipt["signature"], validate=True))
    if body != verdict(store, expected, criteria):
        raise ValueError("stale, incomplete or inconsistent signed verdict")
    return body["decision"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("issue", "check"))
    for arg in ("store", "tuple", "criteria", "key", "receipt"):
        p.add_argument(arg)
    a = p.parse_args()
    expected, criteria = (json.loads(Path(f).read_bytes()) for f in (a.tuple, a.criteria))
    if a.command == "issue":
        result = issue(a.store, expected, criteria, a.key)
        publish_once(a.receipt, canonical(result))
        print(result["body"]["decision"])
    else:
        state = check(a.store, expected, criteria, a.key, json.loads(Path(a.receipt).read_bytes()))
        print(state)
        raise SystemExit(0 if state == "accepted" else 1)


if __name__ == "__main__":
    main()
