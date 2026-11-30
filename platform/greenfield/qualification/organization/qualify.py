#!/usr/bin/env python3
"""Independent black-box checks against the native organization's JSON command entry point."""
import argparse
import hashlib
import importlib.util
import json
import os
import platform
import resource
from pathlib import Path
import selectors
import signal
import sqlite3
import statistics
import subprocess
import time

HERE = Path(__file__).resolve().parent
PORTABLE = HERE.parents[1] / "ops/organization/portable.py"
CRITERIA = HERE / "criteria.json"
SOURCE = "original"
CHILD = "strategy-b"
SUB = "custody-fork"
MAX_ORDER_KEY = "edge-" + "x" * 35
WORKSPACE_ENTRY = b"console.log(JSON.stringify({computed: 6 * 7}));\n"


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def run(argv, *, data=None, allow_failure=False, timeout=60):
    result = subprocess.run(list(map(str, argv)), input=data, capture_output=True, timeout=timeout)
    if not allow_failure and result.returncode:
        raise RuntimeError(f"{Path(str(argv[0])).name}: {result.stderr.decode(errors='replace')[-1400:]}")
    return result


def entity(key, kind, parent=None, *, text=None, model=None, state=None, links=(), refs=()):
    v = {"key": key, "kind": kind, "parent": parent, "links": list(links), "refs": list(refs)}
    for name, value in (("text", text), ("model", model), ("state", state)):
        if value is not None:
            v[name] = value
    return v


def records(view):
    by_key = {e["key"]: e for e in view["entities"]}
    require(len(by_key) == len(view["entities"]), "duplicate origin key in projection")
    return by_key


def portable_entity(e):
    return {k: e[k] for k in ("key", "origin", "kind", "parent", "refs", "model", "state", "text") if k in e} | {
        "links": [{"rel": link["rel"], "to": link["to"]} for link in e["links"]]
    }


class Native:
    def __init__(self, t3, db, node="node"):
        self.t3, self.db, self.node = t3, db, node
        self.cli = t3 / "apps/server/src/sobol/orgCli.ts"
        self.requests = 0

    def call(self, op, *, rejected=False, **payload):
        response = run([self.node, self.cli, self.db], data=encoded({"op": op, **payload}), allow_failure=True)
        if rejected:
            require(response.returncode != 0, f"{op} unexpectedly succeeded")
            if isinstance(rejected, str):
                require(rejected in response.stderr.decode(errors="replace"), f"{op} rejected for unexpected reason")
            return True
        require(response.returncode == 0,
                f"{op} failed: {(response.stderr or response.stdout).decode(errors='replace')[-1400:]}")
        return json.loads(response.stdout)

    def change(self, op, *, request=None, **payload):
        self.requests += 1
        return self.call(op, request=request or f"qual-{self.requests}", **payload)

    def put(self, branch, ent, *, rejected=False, expected=None):
        if expected is None:
            expected = self.call("view", branch=branch)["at"]
        return self.change("put", branch=branch, expected=expected, entity=ent, rejected=rejected)

    def current(self, branch):
        return records(self.call("view", branch=branch))

    def checkpoint(self, branch, root=None, scope="subtree"):
        arg = {"branch": branch, "scope": scope}
        if root is not None:
            arg["root"] = root
        return self.change("checkpoint", **arg)["checkpoint"]

    def admission(self, instance_id):
        script = """
          import {DatabaseSync} from 'node:sqlite';
          import {pathToFileURL} from 'node:url';
          const [module,file,id] = process.argv.slice(1);
          const {runOrg,orgAdmissionProgram} = await import(pathToFileURL(module).href);
          const db = new DatabaseSync(file,{readOnly:true});
          db.exec('BEGIN');
          try { console.log(JSON.stringify(runOrg(db,{},orgAdmissionProgram(id)))); }
          finally { db.exec('ROLLBACK'); db.close(); }
        """
        return json.loads(run([self.node, "--input-type=module", "-e", script,
                               self.cli.with_name("orgTime.ts"), self.db, instance_id]).stdout)

    def fork(self, branch, checkpoint, *, request=None):
        return self.change("fork", branch=branch, checkpoint=checkpoint, request=request)


def git(repo, *cmd, data=None, check=True):
    return run(["git", "-c", "core.hooksPath=/dev/null", "-C", repo, *cmd],
               data=data, allow_failure=not check)


def setup_assets(folder):
    folder.mkdir()
    git(folder, "init", "--quiet")
    bodies = {kind: f"Synthetic qualification fixture: {kind}\n".encode()
              for kind in ("artifact", "criteria", "evidence", "knowledge", "skill", "instruction", "workspace", "session")}
    refs = {kind: git(folder, "hash-object", "-w", "--stdin", data=body).stdout.decode().strip()
            for kind, body in bodies.items()}
    code = git(folder, "hash-object", "-w", "--stdin", data=WORKSPACE_ENTRY).stdout.decode().strip()
    tree = git(folder, "mktree", data=f"100644 blob {code}\tindex.mjs\n".encode()).stdout.decode().strip()
    commit = (f"tree {tree}\nauthor Qualification <fixture@example.invalid> 1 +0000\n"
              "committer Qualification <fixture@example.invalid> 1 +0000\n\nSynthetic workspace\n").encode()
    refs["workspace"] = git(folder, "hash-object", "-w", "-t", "commit", "--stdin", data=commit).stdout.decode().strip()
    bodies["workspace"] = commit
    return refs, {k: digest(v) for k, v in bodies.items()}


def seed(company, refs):
    company.call("init", branch=SOURCE)
    ref = lambda k: [{"kind": k, "oid": refs[k]}]
    rows = [entity("org", "organization"), entity("adviser", "matryoshka", "org", model="inert"),
            entity("north", "matryoshka", "adviser"), entity("south", "matryoshka", "adviser"),
            entity("south-worker", "matryoshka", "south"), entity("south-order", "order", "south-worker"),
            entity(MAX_ORDER_KEY, "order", "south-worker"),
            entity("north-worker", "matryoshka", "north"), entity("north-order", "order", "north-worker",
                links=[{"rel": "depends", "to": "south-order"}]),
            entity("criteria", "criteria", "north-order", text="Keep the measured criterion", refs=ref("criteria")),
            entity("plan", "plan", "north-order", text="Plan A", links=[{"rel": "criteria", "to": "criteria"}]),
            entity("message", "message", "north-order", text="Acknowledge the outstanding obligation"),
            entity("obligation", "obligation", "north-order", state="open"),
            entity("result", "artifact", "north-order", state="accepted", refs=ref("artifact")),
            entity("decision", "decision", "north-order", text="Measured decision"),
            entity("accepted", "acceptance", "north-order", state="accepted", refs=ref("artifact"),
                   links=[{"rel": "verifies", "to": "result"}]),
            entity("reference", "knowledge", "north", refs=ref("knowledge")),
            entity("skill", "skill", "north", refs=ref("skill")),
            entity("instruction", "instruction", "north", refs=ref("instruction")),
            entity("session", "session", "north-order", model="inert", refs=ref("session")),
            entity("workspace", "workspace", "north-order", refs=ref("workspace")),
            entity("payment", "effect", "north-order", state="unknown"),
            entity("settled-effect", "effect", "north-order", state="settled"),
            entity("lease", "lease", "north-order", state="active"),
            entity("authority", "authority", "north-order", state="granted"),
            entity("credit", "budget", "north-order", state="reserved")]
    for e in rows:
        company.put(SOURCE, e)
    return rows


def test_graph(c, refs, receipts):
    before = c.call("view", branch=SOURCE)
    old = records(before)
    whole = c.checkpoint(SOURCE)
    c.fork(CHILD, whole)
    child = c.current(CHILD)
    require(child.keys() == old.keys(), "whole fork omitted organization members")
    for key, a in old.items():
        b = child[key]
        require(a["kind"] == b["kind"] and b["id"] != a["id"], "identity collision or kind changed")
        require(a["id"] == a.get("origin") == b.get("origin"), "origin identity changed at fork")
        require(a["refs"] == b["refs"], "versioned reference changed at fork")
        if a["parent"]:
            require(b["parentId"] == child[a["parent"]]["id"], "parent not remapped")
        for link in b["links"]:
            require(link["id"] == child[link["to"]]["id"], "internal dependency not remapped")
    spec = importlib.util.spec_from_file_location("sobol_worker", HERE.parents[1] / "worker/worker.py")
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    longest = child[MAX_ORDER_KEY]["id"]
    _, labels = worker.binding(longest, "1")
    require(labels[worker.ORDER_LABEL] == longest and c.admission(longest)["allowed"],
            "maximal valid lineage key cannot enter a worker")
    receipts["01"] = {"maximumOrderKeyBytes":len(MAX_ORDER_KEY), "workerInstanceIdBytes":len(longest), "origins": len(child), "distinctIds": len({x["id"] for x in old.values()} |
                                                                 {x["id"] for x in child.values()})}

    scoped = c.checkpoint(SOURCE, "north")
    c.fork(SUB, scoped)
    subtree = c.current(SUB)
    require({"north", "north-worker", "north-order", "criteria", "plan"} <= subtree.keys(),
            "subtree lost an internal descendant")
    require(not ({"adviser", "south", "south-worker", "south-order"} & subtree.keys()),
            "out-of-scope neighbor copied")
    boundary = next(x for x in subtree["north-order"]["links"] if x["to"] == "south-order")
    require(boundary["id"] is None and boundary["external"] is True, "external dependency falsely rebound")
    inner = subtree["plan"]["links"][0]
    require(inner["id"] == subtree["criteria"]["id"], "internal dependency disconnected")
    c.change("pause", branch=SOURCE, root="north", scope="subtree")
    c.put(SOURCE, entity("paused-write", "decision", "north-order", text="blocked"), rejected="scope paused")
    crossing = portable_entity(old["south-worker"])
    crossing["parent"] = "north"
    c.put(SOURCE, crossing, rejected="scope paused")
    c.put(SOURCE, entity("neighbor-progress", "decision", "south-order", text="neighbor proceeded"))
    c.change("resume", branch=SOURCE, root="north", scope="subtree")
    require("neighbor-progress" in c.current(SOURCE), "scoped fence stalled independent work")
    c.put(SUB, entity("south-order", "order", "north", text="independent local homonym"))
    preserved = next(x for x in c.current(SUB)["north-order"]["links"] if x["to"] == "south-order")
    require(preserved == boundary and preserved["source"] == c.call("export",checkpoint=scoped)["sourceId"], "reused local key captured an external dependency")
    receipts["02"] = {"members": len(subtree), "external": boundary["to"], "neighborAdvanced": True}

    moved = portable_entity(old["north-worker"])
    moved["parent"] = "south"
    c.put(SOURCE, moved)
    live_before = c.call("view", branch=SOURCE)
    require(records(live_before)["north-worker"]["parent"] == "south", "hierarchy change did not apply")
    def state_digest():
        with sqlite3.connect(c.db.as_uri()+"?mode=ro", uri=True) as db:
            return digest("\n".join(db.iterdump()).encode())
    live_digest = state_digest()
    history = c.call("view", branch=SOURCE, at=before["at"])
    replay = c.call("replay", branch=SOURCE, at=before["at"])
    repeat = c.call("replay", branch=SOURCE, at=before["at"])
    require(records(history) == old and records(replay) == old and records(repeat) == old,
            "historical state does not equal the previously observed point")
    require(state_digest() == live_digest, "replaying altered durable SQLite rows")
    require(c.call("view", branch=SOURCE) == live_before, "historical replay changed the live state")
    receipts["03"] = {"beforeRevision": before["at"], "currentRevision": live_before["at"],
                      "historicalGraphSha256": digest(encoded(old)), "secondReplayMatched": True}

    for label, root, scope, included, excluded in [
            ("order", "north-order", "subtree", {"plan"}, {"north-worker"}),
            ("individual", "north", "self", {"reference"}, {"north-worker", "north-order"}),
            ("subtree", "north", "subtree", {"north-worker", "north-order"}, {"south"}),
            ("organization", "org", "subtree", {"north-worker", "south-worker"}, set())]:
        branch = "scope-" + label
        c.change("pause", branch=CHILD, root=root, scope=scope)
        anchor = "north" if label == "individual" else "north-order"
        attempt = entity("continued-" + label, "decision", anchor, text="continued after scoped pause")
        c.put(CHILD, attempt, rejected="scope paused")
        cp = c.checkpoint(CHILD, root, scope)
        c.fork(branch, cp)
        c.change("resume", branch=CHILD, root=root, scope=scope)
        c.put(CHILD, attempt)
        keys = c.current(branch).keys()
        require(all(e.get("origin") == child[k]["origin"] for k,e in c.current(branch).items() if k in child),
                "nested fork changed original ancestry")
        require(attempt["key"] not in keys and attempt["key"] in c.current(CHILD),
                "resume mutated an existing branch or failed to continue")
        require(included <= keys and not (excluded & keys), "incorrect selected scope: " + label)
    receipts["04"] = {"continuedScopes": ["order", "individual", "subtree", "organization"]}

    switched = portable_entity(child["adviser"])
    switched["model"] = "inert-alt"
    c.put(CHILD, switched)
    require(c.current(CHILD)["adviser"]["model"] == "inert-alt" and c.current(SOURCE)["adviser"]["model"] == "inert",
            "fork model change leaked or failed")
    require(c.current(CHILD)["session"]["refs"] == old["session"]["refs"], "saved context ref changed")
    for branch, route in ((SOURCE,"inert"), (CHILD,"inert-alt")):
        adm = c.admission(c.current(branch)["south-order"]["id"])
        require(adm.get("allowed") and adm.get("model") == route, "execution admission ignores the chosen model")
    receipts["05"] = {"sourceModel": "inert", "childModel": "inert-alt",
                      "routeEvidence": "native model admission for each branch; no external inference sampled"}

    for branch, text in ((SOURCE, "source-only"), (CHILD, "fork-only")):
        plan = portable_entity(c.current(branch)["plan"])
        plan["text"] = text
        c.put(branch, plan)
    require(c.current(SOURCE)["plan"]["text"] == "source-only" and c.current(CHILD)["plan"]["text"] == "fork-only",
            "independent plan writes leaked")
    for key in ("message", "obligation", "decision", "accepted", "reference", "instruction", "skill", "workspace", "result"):
        require(c.current(CHILD)[key]["refs"] == old[key]["refs"], f"{key} version mismatched")
        require(c.current(CHILD)[key].get("text") == old[key].get("text"), f"{key} text lost")
    receipts["06"] = {"sourcePlan": "source-only", "childPlan": "fork-only", "unchangedVersionedRecords": 9}

    expected = {"payment": "reconcile", "settled-effect": "historical", "credit": "unfunded",
                "lease": "ungranted", "authority": "ungranted", "session": "portable", "workspace": "detached"}
    for key, state in expected.items():
        require(child[key]["state"] == state, "unsafe state in fork: " + key)
        require(c.current(SOURCE)[key].get("state") == old[key].get("state"), "source authority changed: " + key)
    blocked = c.admission(child["north-order"]["id"])
    require(not blocked["allowed"] and blocked["reason"] == "reconcile", "pending effect admitted for execution")
    pending = portable_entity(child["payment"])
    c.put(CHILD, {**pending,"state":"cancelled"}, rejected="use evidenced reconciliation")
    c.change("reconcile", branch=CHILD, expected=c.call("view",branch=CHILD)["at"], key="payment",
             state="cancelled", refs=[{"kind":"evidence","oid":refs["evidence"]}])
    c.fork("reconciled",c.checkpoint(CHILD,"north-order"))
    require(c.current("reconciled")["payment"]["state"] == "historical" and
            c.current(SOURCE)["payment"]["state"] == "unknown", "reconciliation leaked or a cancelled effect reopened")
    require(c.current("reconciled")["credit"]["state"] == "unfunded",
            "reconciling one effect funded a descendant branch")
    receipts["07"] = {"fork": expected, "unsettledAdmission": blocked["reason"], "evidencedCancellation": True, "sourceReservation": old["credit"]["state"],
                      "evidenceScope": "real SQLite organization state; native external admission is qualified separately"}
    return whole


def test_crash(c, checkpoint, receipts):
    target = "crash-child"
    command = {"op": "fork", "branch": target, "request": "crash-retry", "checkpoint": checkpoint}
    # Hold the actual SQLite transaction after the complete native mutation. SIGKILL
    # at this barrier exercises database recovery, including uncommitted fixture writes.
    script = """
      import {DatabaseSync} from 'node:sqlite';
      import {pathToFileURL} from 'node:url';
      const [module, file, json] = process.argv.slice(1);
      const {runOrg} = await import(pathToFileURL(module).href);
      const db = new DatabaseSync(file);
      db.exec('PRAGMA foreign_keys=ON; BEGIN IMMEDIATE');
      await runOrg(db, JSON.parse(json));
      process.stdout.write('PRE_COMMIT\\n');
      setInterval(() => {}, 60000);
    """
    proc = subprocess.Popen([c.node, "--input-type=module", "-e", script,
                             str(c.cli.with_name("orgTime.ts")), str(c.db), encoded(command).decode()],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            require(bool(sel.select(timeout=30)), "native fork never reached the pre-commit barrier")
        ready = proc.stdout.readline().decode().strip()
        if ready != "PRE_COMMIT":
            reason = proc.stderr.read(1500).decode() if proc.poll() is not None else "worker ended early"
            raise AssertionError("failed to interrupt a real pending transaction: " + reason)
        os.killpg(proc.pid, signal.SIGKILL)
        require(proc.wait(timeout=10) == -signal.SIGKILL, "fork did not actually crash")
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
        proc.stdout.close()
        proc.stderr.close()
    c.call("view", branch=target, rejected="unknown branch")
    source = c.call("view", branch=SOURCE)
    c.fork(target, checkpoint, request=command["request"])
    first = c.call("view", branch=target)
    c.fork(target, checkpoint, request=command["request"])
    require(c.call("view", branch=target) == first, "repeated fork created a new revision or changed identities")
    require(c.call("view", branch=SOURCE) == source, "crash/retry changed source")
    altered = c.checkpoint(SOURCE, "south")
    c.change("fork", branch=target, request=command["request"], checkpoint=altered, rejected="request id reused with different command")
    receipts["08"] = {"signal": "SIGKILL", "barrier": "native SQLite fork mutated, before COMMIT",
                      "reopenedBeforeRetry": True, "targetRevision": first["at"],
                      "matchingRetryIds": len(records(first)), "changedPayloadRejected": True}


def test_transfer(c, refs, receipts):
    for key, state in (("select-result", "accepted"), ("draft-result", "draft")):
        c.put(CHILD, entity(key, "artifact", "north-order", text=key, state=state,
                            refs=[{"kind": "artifact", "oid": refs["artifact"]}]))
    target_before = c.call("view", branch=SOURCE)

    def promote(key, source_at, *, decision="release-decision", target_at=None, rejected=False):
        return c.change("transfer", branch=SOURCE, **{"from": CHILD}, key=key, sourceAt=source_at,
                        decision=decision, expected=target_before["at"] if target_at is None else target_at,
                        rejected=rejected)

    marked = c.call("view", branch=CHILD)
    promote("select-result", marked["at"], decision="no-attestation",
            rejected="accepted immutable artifact and its decision required")
    fake = entity("forged", "acceptance", "north-order", state="verified-accepted",
                  refs=[{"kind": "evidence", "oid": refs["evidence"]}])
    c.put(CHILD, fake, rejected="use an explicit acceptance decision")
    issued = c.change("accept", branch=CHILD, expected=marked["at"], key="release-decision",
                      result="select-result", criteria="criteria", evidence={"kind":"evidence","oid":refs["evidence"]})
    require(issued["decisionMode"] == "owner", "owner decision impersonated independent verification")
    criteria = portable_entity(c.current(CHILD)["criteria"])
    c.put(CHILD, {**criteria, "text": "changed common criterion"})
    promote("select-result", c.call("view", branch=CHILD)["at"], rejected="stale decision binding")
    c.put(CHILD, criteria)
    source_before = c.call("view", branch=CHILD)
    diff = c.call("compare", branch=SOURCE, other=CHILD)
    require({"select-result", "draft-result"} <= set(diff["added"]), "branch comparison lost distinct products")
    promote("select-result", source_before["at"] - 1, rejected="stale source revision")
    promote("draft-result", source_before["at"], rejected="stale decision binding")
    promote("select-result", source_before["at"], target_at=target_before["at"] - 1, rejected="stale target revision")
    response = promote("select-result", source_before["at"])
    require(response["decisionMode"] == "owner" and response["decisionDigest"] == issued["digest"],
            "transfer lost explicit decision provenance")
    target_after = c.current(SOURCE)
    previous = records(target_before)
    require(set(target_after) - set(previous) == {"select-result"}, "unrequested sibling transferred")
    for key, old in previous.items():
        require(target_after[key] == old, "selective transfer modified unrelated " + key)
    origin = records(source_before)["select-result"]
    moved = target_after["select-result"]
    require(moved["refs"] == origin["refs"] and moved["id"] != origin["id"] and moved["origin"] == origin["origin"],
            "selective transfer lost immutable content or origin")
    require(c.call("view", branch=CHILD) == source_before, "selective transfer changed its source")
    updated = portable_entity(moved)
    updated["text"] = "independent target revision"
    c.put(SOURCE,updated)
    rev = c.call("view",branch=SOURCE)["at"]
    promote("select-result",source_before["at"],target_at=rev,rejected="target result conflict")
    require(c.current(SOURCE)["select-result"]["text"] == updated["text"], "rejected promotion overwrote target")
    receipts["10"] = {"acceptedKey":"select-result", "targetConflictRejected":True, "acceptedObject":refs["artifact"],
                      "decisionMode":response["decisionMode"], "decisionDigest":response["decisionDigest"],
                      "draftRejected":True, "staleCriteriaRejected":True, "staleRevisionsRejected":True,
                      "labelOnlyRejected":True, "forgedDecisionRejected":True, "otherTargetRecordsPreserved":len(previous)}


def sql_metrics(path, marker):
    # SQLite's logical pages include indexes; compact payloads may fit free pages.
    # Count marker bytes in every stored cell separately to measure material sharing too.
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        free = db.execute("PRAGMA freelist_count").fetchone()[0]
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        occurrences = 0
        def quote(x):
            return '"' + x.replace('"', '""') + '"'
        for table in tables:
            for row in db.execute(f"SELECT * FROM {quote(table)}"):
                for cell in row:
                    if isinstance(cell, bytes):
                        occurrences += cell.count(marker.encode())
                    elif isinstance(cell, str):
                        occurrences += cell.count(marker)
        return {"allocatedBytes": page_size * pages, "livePageBytes": page_size * (pages - free),
                "databaseBytes": path.stat().st_size, "payloadMarkerCopies": occurrences}


def scale_profile(t3, node, output, receipts):
    samples = []
    for count, shape in ((8, "binary"), (32, "binary"), (128, "binary"), (64, "chain")):
        db = output / f"scale-{count}.sqlite"
        native = Native(t3, db, node)
        branch = "scale"
        native.call("init", branch=branch)
        native.put(branch, entity("company", "organization"))
        marker = "SOBOL-COW-MEASURE-"
        for index in range(count):
            # Each member of the synthetic hierarchy has its own recoverable payload.
            ancestor = (index - 1) // 2 if shape == "binary" else index - 1
            parent = "company" if not index else f"member-{ancestor}"
            native.put(branch, entity(f"member-{index}", "matryoshka", parent,
                                      text=f"{marker}{index:04d} " + (f"{index:04d} " * 180)))
        checkpoint = native.checkpoint(branch)
        before = sql_metrics(db, marker)
        require(before["payloadMarkerCopies"] >= count, "scale fixture did not persist distinct large inputs")
        replay_ms, fork_ms = [], []
        for index in range(3):
            start = time.perf_counter_ns()
            view = native.call("replay", branch=branch)
            replay_ms.append((time.perf_counter_ns() - start) / 1e6)
            require(len(records(view)) == count + 1, "scale replay omitted members")
            start = time.perf_counter_ns()
            native.fork(f"replica-{index}", checkpoint)
            fork_ms.append((time.perf_counter_ns() - start) / 1e6)
            require(len(native.current(f"replica-{index}")) == count + 1, "scale fork lost members")
        after = sql_metrics(db, marker)
        require(after["payloadMarkerCopies"] == before["payloadMarkerCopies"], "fork copied immutable member payloads")
        samples.append({"members": count, "sourceRevision": view["at"], "shape": shape, "depth": count.bit_length() if shape == "binary" else count,
                        "before": before, "afterThreeForks": after,
                        "forkMs": [round(t, 3) for t in fork_ms],
                        "replayMs": [round(t, 3) for t in replay_ms],
                        "medianForkMs": round(statistics.median(fork_ms), 3),
                        "medianReplayMs": round(statistics.median(replay_ms), 3)})
    receipts["11"] = {"scope": "wall time including a fresh native CLI process per operation, SQLite reopened each time",
                      "repetitions": 3, "samples": samples}


def runner_fingerprint():
    # Only the digest is emitted. The second job cannot count a same-host round trip as a cross-host pass.
    return digest(Path("/proc/sys/kernel/random/boot_id").read_bytes())


def code_hashes(t3):
    sources = [HERE / "qualify.py", PORTABLE, HERE.parents[1] / "worker/worker.py"] + [t3 / "apps/server/src/sobol" / f for f in
                                                ("orgTime.ts", "orgSchema.ts", "orgCli.ts")]
    return {p.name: digest(p.read_bytes()) for p in sources}


def pack_for_restore(c, repo, git_hashes, transfer, checkpoint):
    transfer.mkdir()
    snapshot = c.call("export", checkpoint=checkpoint)
    evidence = c.db.parent / "checkpoint.json"
    evidence.write_bytes(encoded(snapshot))
    bundle = transfer / "checkpoint.bundle"
    result = json.loads(run(["python3", PORTABLE, "pack", evidence, repo, bundle]).stdout)
    raw = digest(bundle.read_bytes())
    require(result["bundleSha256"] == raw, "published portable receipt disagrees with transmitted bytes")
    manifest = {"schema": "sobol.org-cross-host.v1", "criteriaSha256": digest(CRITERIA.read_bytes()),
                "sourceBootDigest": runner_fingerprint(), "codeHashes": code_hashes(c.t3), "checkpoint": checkpoint,
                "snapshotDigest": snapshot["digest"], "bundleSha256": raw,
                "objectContentSha256": git_hashes,
                "expectedProjectionSha256": digest(encoded(sorted([portable_entity(e) for e in snapshot["entities"]],
                                                                 key=lambda e: e["key"])))}
    (transfer / "manifest.json").write_bytes(encoded(manifest))
    return digest((transfer / "manifest.json").read_bytes())


def restore_stage(args):
    transfer, run_dir = args.transfer, args.run_dir
    m = (transfer / "manifest.json").read_bytes()
    require(digest(m) == args.manifest_sha, "transport manifest differs from separately supplied digest")
    require({p.name for p in transfer.iterdir()} == {"manifest.json", "checkpoint.bundle"}, "unexpected transfer input")
    manifest = json.loads(m)
    require(manifest["criteriaSha256"] == digest(CRITERIA.read_bytes()), "criteria changed between machines")
    require(manifest["codeHashes"] == code_hashes(args.t3), "code changed between producer and restore")
    # Assets are recovered entirely from archive and original Git directory is never passed.
    assets = run_dir / "restored-assets"
    assets.mkdir()
    git(assets, "init", "-q", "--bare")
    bundle = transfer / "checkpoint.bundle"
    altered = run_dir / "damaged.bundle"
    damaged = bytearray(bundle.read_bytes())
    damaged[len(damaged) // 2] ^= 1
    altered.write_bytes(damaged)
    bad_output = run_dir / "bad-checkpoint.json"
    bad = run(["python3", PORTABLE, "unpack", altered, manifest["bundleSha256"], assets, bad_output], allow_failure=True)
    require(bad.returncode != 0 and not bad_output.exists(), "damaged bundle accepted or partially published")
    pruned = json.loads(bundle.read_bytes())
    listed = {r["oid"] for e in pruned["snapshot"]["entities"] for r in e["refs"]}
    intermediate = next(x for x in pruned["objects"] if x["oid"] not in listed)
    pruned["objects"].remove(intermediate)
    absent = run_dir / "missing-object.bundle"
    absent.write_bytes(encoded(pruned))
    missing = run(["python3", PORTABLE, "unpack", absent, digest(absent.read_bytes()), assets, bad_output],
                  allow_failure=True)
    require(missing.returncode != 0 and not bad_output.exists(), "valid outer digest hid a missing Git dependency")
    require(not git(assets,"show-ref",check=False).stdout, "failed import published Git refs")
    recovered = run_dir / "verified.json"
    run(["python3", PORTABLE, "unpack", bundle, manifest["bundleSha256"], assets, recovered])
    snapshot = json.loads(recovered.read_bytes())
    require(snapshot["digest"] == manifest["snapshotDigest"], "restored snapshot digest differs")
    views = sorted([portable_entity(e) for e in snapshot["entities"]], key=lambda e: e["key"])
    require(digest(encoded(views)) == manifest["expectedProjectionSha256"], "restored versioned projection differs before native adoption")
    verified = {}
    for e in views:
        for ref in e["refs"]:
            kind = "commit" if ref["kind"] == "workspace" else "blob"
            body = git(assets, "cat-file", kind, ref["oid"]).stdout
            require(digest(body) == manifest["objectContentSha256"][ref["kind"]], "restored Git bytes differ")
            verified[ref["kind"]] = ref["oid"]
    workspace = run_dir / "restored-working-copy"
    workspace.mkdir()
    entry = git(assets, "cat-file", "blob", verified["workspace"] + ":index.mjs").stdout
    require(entry == WORKSPACE_ENTRY, "workspace entry point differs from the trusted fixture")
    (workspace / "index.mjs").write_bytes(entry)
    observed = json.loads(run([args.node, workspace / "index.mjs"]).stdout)
    require(observed == {"computed": 42}, "restored workspace cannot execute the expected code")
    native = Native(args.t3, run_dir / "new-native.sqlite", args.node)
    def limit_output_size():
        resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    first = subprocess.run([args.node, native.cli, native.db], capture_output=True, timeout=30,
                           input=encoded({"op":"restore","branch":"restored","request":"restore-retry",
                                          "snapshot":snapshot}), preexec_fn=limit_output_size)
    require(first.returncode != 0 and not native.db.exists(),
            "failed initialization left a partially published destination")
    native.change("restore", branch="restored", request="restore-retry", snapshot=snapshot)
    foreign_path = run_dir / "foreign.sqlite"
    with sqlite3.connect(foreign_path) as foreign:
        foreign.execute("CREATE TABLE existing(v TEXT PRIMARY KEY)")
        foreign.execute("INSERT INTO existing VALUES ('preserve')")
    Native(args.t3, foreign_path, args.node).change("restore",branch="restored",snapshot=snapshot,rejected=True)
    with sqlite3.connect(foreign_path.as_uri() + "?mode=ro",uri=True) as foreign:
        require(foreign.execute("SELECT v FROM existing").fetchall() == [("preserve",)],
                "restore clobbered an unrelated pre-existing database")
    before = native.current("restored")
    require(set(before) == {e["key"] for e in views}, "restored native organization incomplete")
    require(all(before[e["key"]]["origin"] == e["origin"] for e in views), "restore changed ancestry")
    require(not ({e["id"] for e in before.values()} & {e["origin"] for e in views}),
            "detached recovery reused active source instance IDs")
    duplicate = Native(args.t3, run_dir / "another-installation.sqlite", args.node)
    duplicate.change("restore", branch="restored", snapshot=snapshot)
    replica = duplicate.current("restored")
    require(all(replica[k]["origin"] == before[k]["origin"] and replica[k]["id"] != before[k]["id"] for k in before),
            "two independent installations with the same branch label alias their instance IDs")
    collision_db = run_dir / "source-label.sqlite"
    collision = run([args.node, native.cli, collision_db],
                    data=encoded({"op":"restore", "request":"same-label", "branch":snapshot["source"],
                                  "snapshot":snapshot}), allow_failure=True)
    if collision.returncode == 0:
        same_label = Native(args.t3, collision_db, args.node).current(snapshot["source"])
        require(all(same_label[k]["id"] != same_label[k]["origin"] for k in same_label),
                "restoring under the source label impersonated the live source")
    require(before["credit"]["state"] == "unfunded" and before["payment"]["state"] == "reconcile",
            "restore reissued external obligations")
    native.put("restored", entity("after-restore", "decision", "north-order", text="restore proceeded"))
    require("after-restore" in native.current("restored"), "unable to continue restored branch")
    distinct = manifest["sourceBootDigest"] != runner_fingerprint()
    if not args.allow_same_host:
        require(distinct, "producer and restore executed on the same booted machine")
    return {"09": {"scope": "separate runners" if distinct else "same-host diagnostic",
                   "distinctMachines": distinct, "archivedGitObjectsVerified": verified,
                   "recoveredNodes": len(before), "consistentCheckpoint": snapshot["digest"],
                   "damagedArchiveRejected": True, "missingGitObjectRejected": True,
                   "restoredWorkspaceOutput": observed, "nativeContinuation": True,
                   "independentInstallationsWithSameAlias": True,
                   "failedFreshInstallRetried": True, "unrelatedDatabasePreserved": True}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("produce", "restore"))
    parser.add_argument("--t3", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--transfer", type=Path, required=True)
    parser.add_argument("--manifest-sha", help="expected manifest SHA-256 from producer job output")
    parser.add_argument("--allow-same-host", action="store_true", help="local round trip only, labeled diagnostic in receipt")
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    args.t3, args.run_dir, args.transfer = (p.resolve() for p in (args.t3, args.run_dir, args.transfer))
    args.run_dir.mkdir(parents=True, exist_ok=False)
    receipts = {}
    status = "FAILED"
    try:
        if args.stage == "produce":
            company = Native(args.t3, args.run_dir / "native.sqlite", args.node)
            assets = args.run_dir / "assets"
            refs, hashes = setup_assets(assets)
            seed(company, refs)
            checkpoint = test_graph(company, refs, receipts)
            test_crash(company, checkpoint, receipts)
            test_transfer(company, refs, receipts)
            scale_profile(args.t3, args.node, args.run_dir, receipts)
            transfer_sha = pack_for_restore(company, assets, hashes, args.transfer, checkpoint)
            print(json.dumps({"manifestSha256": transfer_sha}))
            if os.environ.get("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a") as outputs:
                    outputs.write(f"manifest_sha={transfer_sha}\n")
            status = "PRODUCER_CHECKS_PASSED"
        else:
            require(args.manifest_sha is not None, "--manifest-sha required")
            receipts.update(restore_stage(args))
            status = "CROSS_MACHINE_RESTORE_PASSED" if receipts["09"]["distinctMachines"] else "LOCAL_RESTORE_PASSED"
    finally:
        report = {"codeHashes": code_hashes(args.t3),
                  "environment": {"kernel": platform.release(), "arch": platform.machine(),
                                  "node": run([args.node, "--version"]).stdout.decode().strip(),
                                  "gitHubCommit": os.environ.get("GITHUB_SHA"), "ciRun": os.environ.get("GITHUB_RUN_ID")},
                  "schema": "sobol.org-qualification.receipt.v1", "stage": args.stage,
                  "status": status, "criteriaSha256": digest(CRITERIA.read_bytes()), "scenarios": receipts}
        (args.run_dir / "receipt.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
