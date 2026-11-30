"""Fresh, detached model of legal native WAL histories for the covered MODEL-02 races."""
import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import itertools
import json
from pathlib import Path
import subprocess


def check(ok, explanation):
    if not ok:
        raise ValueError(explanation)


def ticks(lane):
    values = {e["stage"]: e["tick"] for e in lane}
    check(len(values) == len(lane) and list(values.values()) == sorted(values.values()), "worker clock")
    return values


def order_entities(graph):
    entries = graph["entries"]
    identities = [row["id"] for row in entries]
    check(len(identities) == len(set(identities)), "duplicate entity")
    orders = {row["id"] for row in entries if row["kind"] == "order"}
    attached = [row["parent"] for row in entries if row["kind"] == "criteria"]
    check(Counter(attached) == Counter(orders), "partial order and criteria")
    return orders


def budget(view):
    groups = view["wallet"]["groups"]
    for group in groups:
        check(group["limit"]["money"]["currency"] == "XTS", "fixture currency")
        check(group["metrics"]["spent"] == group["metrics"]["reserved"] == {"currency": "XTS", "minorUnits": 0}, "unissued reserves")
    return sum(g["limit"]["money"]["minorUnits"] for g in groups)


def snapshot_balance(graph):
    total = 0
    for wallet in graph["wallets"]:
        for field in ("limit", "spent", "reserved"):
            amount = wallet[field]
            check(amount["money"]["currency"] == "XTS" and amount["tokens"] is None and amount["wallTimeMs"] is None, "wallet amount units")
        check(wallet["spent"]["money"]["minorUnits"] == wallet["reserved"]["money"]["minorUnits"] == 0, "unexpected wallet consumption")
        check(isinstance(wallet["revision"], int) and wallet["revision"] > 0, "wallet revision")
        total += wallet["limit"]["money"]["minorUnits"]
    return total


def model(record, order):
    tasks, scopes = record["tasks"], record["scopes"]
    revs = [v["rev"] for v in record["before"]]
    policy = tasks[0]["input"]["expected"]["policyRevision"]
    ids = [s["branchId"] for s in scopes]
    titles = [set() for _ in scopes]
    balances = [budget(v) for v in record["before"]]
    observer_allowed = record["family"] == "revoke"
    seen = {}
    outputs = {}
    for i in order:
        task = tasks[i]
        req, op = task["input"], task["op"]
        branch = ids.index(req["scope"]["branchId"])
        request = req["requestId"]
        if op == "control.revoke":
            status = "revoked"
            observer_allowed = False
            policy += 1
        elif task["caller"]["sessionId"] == "observer" and not observer_allowed:
            status = "FORBIDDEN"
        elif request in seen:
            outputs[i] = outputs[seen[request]]
            continue
        elif req["expected"]["policyRevision"] != policy:
            status = "POLICY_CHANGED"
        elif req["expected"]["branchRevision"] != revs[branch]:
            status = "STALE_REVISION"
        elif op == "workOrder.create":
            titles[branch].add(req["args"]["title"])
            revs[branch] += 2
            status = "succeeded"
        elif op == "budget.allocate":
            args = req["args"]
            dest = ids.index(args["targetScope"]["branchId"])
            transferred = args["amount"]["money"]["minorUnits"]
            check(0 < transferred <= balances[branch], "fixture financing")
            balances[branch] -= transferred
            balances[dest] += transferred
            revs[branch] += 1
            revs[dest] += 1
            status = "succeeded"
        else:
            raise ValueError("unmodeled command")
        seen[request] = i
        outputs[i] = status
    return outputs, titles, revs, balances


def classify(task, completion):
    if completion["stage"] == "refused":
        return completion["error"]
    receipt = completion["reply"]
    if task["op"] == "control.revoke":
        check(receipt["requestId"] == task["input"]["requestId"] and receipt["policyRevision"] == task["input"]["expected"]["policyRevision"] + 1, "revoke result")
        return "revoked"
    return receipt["error"]["code"] if receipt["status"] == "rejected" else receipt["status"]


def generated(seed, sequence):
    state = seed
    def next_word():
        nonlocal state
        state ^= (state << 13) & 0xffffffff
        state ^= state >> 17
        state ^= (state << 5) & 0xffffffff
        return state
    for _ in range(sequence * 40):
        next_word()
    return {"winner": next_word() % 2, "funding": 45 + next_word() % 45, "streamFirst": next_word() % 2 == 0}


def verify_case(r):
    check(r["plan"] == generated(r["seed"], r["sequence"]), "seed schedule")
    check(r["family"] == ["cas", "retry", "fork", "budget", "revoke"][r["sequence"] % 5], "wrong family")
    family, tasks, reports = r["family"], r["tasks"], r["replies"]
    a, b = r["plan"]["winner"], 1 - r["plan"]["winner"]
    logs = [ticks(lane) for lane in r["trace"]]
    all_ticks = [v for lane in logs for v in lane.values()] + [r["during"]["tick"], r["visible"]["tick"], r["stream"]["registration"]]
    check(len(set(all_ticks)) == len(all_ticks), "shared clock uniqueness")
    for i, lane in enumerate(r["trace"]):
        expected_principal = "installation-owner"
        if tasks[i]["caller"]["sessionId"] == "observer":
            expected_principal = "session:" + hashlib.sha256(b'"observer"').hexdigest()
        check(lane[1] == {"stage": "authenticated", "tick": logs[i]["authenticated"], "principal": expected_principal}, "actual authenticated principal")
    first, second = logs[a], logs[b]
    check(max(l["authenticated"] for l in logs) < first["writer"] < first["staged"] < second["writer"] < r["during"]["tick"] < first["committed"], "ordered writer race")
    second_end = second.get("reply", second.get("refused"))
    check(first["committed"] < r["stream"]["registration"] < r["visible"]["tick"] < first["reply"] and second_end < first["reply"], "retry before first reply")
    if second.get("committed"):
        # SQLite may hand its lock to the contender before the former
        # writer gets CPU time to timestamp its post-COMMIT callback.
        check(second["writer"] < second["staged"] < r["visible"]["tick"] < second["committed"], "second commit boundary")
    check(r["during"]["receipts"] == [] and r["during"]["graphs"] == [v["graph"] for v in r["before"]], "uncommitted state leaked")
    expected = [classify(task, completion) for task, completion in zip(tasks, reports)]
    tables = {x["request"]: x for x in r["ledger"]}
    check(len(tables) == len(r["ledger"]), "duplicate durable request")
    first_req = tasks[a]["input"]["requestId"]
    check(r["visible"]["receipts"] == [tables[first_req]], "post-commit pre-response visibility")
    committed = set()
    for i, (task, completion) in enumerate(zip(tasks, reports)):
        req = task["input"]["requestId"]
        if completion["stage"] == "refused":
            check(req not in tables, "unauthorized durable receipt")
            continue
        rec = completion["reply"]
        stored = tables[req]
        check(rec["operationId"] == stored["operation"] == stored["receipt"]["operationId"] and rec["commitSeq"] == stored["seq"] and rec["requestId"] == req, "receipt identity")
        if task["op"] != "control.revoke":
            check(stored["receipt"] == rec, "response differs from native receipt")
        committed.add(req)
    check(set(tables) == committed and len({t["operation"] for t in tables.values()}) == len(tables), "durable identity")
    if family == "retry":
        check(reports[0]["reply"] == reports[1]["reply"], "lost-ACK reply mismatch")

    # Enumerate both possible serializations, constrain by actual invocation/
    # completion clocks, then compare stored and returned business observations.
    possible = []
    for order in itertools.permutations(range(2)):
        left, right = order
        if logs[right].get("reply", logs[right].get("refused")) < logs[left]["invoke"]:
            continue
        outcomes, titles, revs, balances = model(r, order)
        if ([outcomes[0], outcomes[1]] == expected and revs == [v["rev"] for v in r["after"]] and
            titles == [{row[1] for row in v["orders"]} for v in r["after"]] and balances == [budget(v) for v in r["after"]]):
            possible.append(order)
    check((a, b) in possible, "unlinearizable history or outcome")
    prior_orders = [order_entities(x["graph"]) for x in r["before"]]
    check(not any(prior_orders), "pre-state contains prior work")
    mid_orders = [order_entities(x) for x in r["visible"]["graphs"]]
    after_orders = [order_entities(x["graph"]) for x in r["after"]]
    first_added = [set() for _ in r["scopes"]]
    for i in range(2):
        if expected[i] == "succeeded" and tasks[i]["op"] == "workOrder.create":
            slot = next(j for j, s in enumerate(r["scopes"]) if s == tasks[i]["input"]["scope"])
            ref = reports[i]["reply"]["resultRef"]
            check(ref["scope"] == r["scopes"][slot] and [ref["id"], tasks[i]["input"]["args"]["title"]] in r["after"][slot]["orders"], "work reference in observed branch")
            if i == a:
                first_added[slot].add(ref["id"])
    check(mid_orders == first_added, "partially published concurrent work")
    check(after_orders == [{row[0] for row in view["orders"]} for view in r["after"]], "partial published graph")
    if family == "fork":
        check(after_orders[0].isdisjoint(after_orders[1]) and r["visible"]["graphs"][b] == r["before"][b]["graph"], "foreign-branch write")
    if family == "budget":
        transfer = tasks[a]["input"]["args"]["amount"]["money"]["minorUnits"]
        expected_pair = [100 - transfer, transfer]
        mid_graphs = r["visible"]["graphs"]
        before_graphs = [view["graph"] for view in r["before"]]
        after_graphs = [view["graph"] for view in r["after"]]
        check([snapshot_balance(g) for g in before_graphs] == [100, 0] and
              [snapshot_balance(g) for g in mid_graphs] == expected_pair and
              [snapshot_balance(g) for g in after_graphs] == expected_pair, "half-published wallet transfer")
        # The second operation is stale and may record a receipt only. The
        # complete post-first-commit native graphs must survive unchanged.
        check(mid_graphs == after_graphs and all(g["hash"] != old["hash"] for g, old in zip(mid_graphs, before_graphs)), "intermediate wallet graph")
        check([t["input"]["args"]["amount"]["money"]["minorUnits"] for t in tasks] == [r["plan"]["funding"], 100 - r["plan"]["funding"]], "generated quantities")
        check([budget(v) for v in r["before"]] == [100, 0] and sum(budget(v) for v in r["after"]) == 100, "cross-branch conservation")

    # Project command receipts onto the source branch. An allocation creates
    # one notification on each affected branch, a child-only work order none on
    # the source. An early reply replay cannot add an event.
    event_kinds = {"control.revoke": "coverage.changed", "workOrder.create": "workOrder.changed", "budget.allocate": "budget.changed"}
    events = {}
    for i, task in enumerate(tasks):
        req = task["input"]
        if req["requestId"] not in tables or req["scope"] != r["scopes"][0]:
            continue
        row = tables[req["requestId"]]
        events[row["seq"]] = {"seq": row["seq"], "id": row["operation"], "transaction": row["operation"], "index": 0, "count": 1,
                               "branch": r["scopes"][0]["branchId"], "request": req["requestId"],
                               "kind": "operation.changed" if row["receipt"]["status"] == "rejected" else event_kinds[task["op"]]}
    frames = r["stream"]["frames"]
    cuts = [f["through"] for f in frames if f["kind"] == "events"]
    check(cuts == sorted(set(cuts)) and cuts[-1] == r["after"][0]["cut"], "stream high-water")
    observed = [e for f in frames for e in f.get("events", [])]
    check(observed == [events[k] for k in sorted(events)], "missing, duplicate or unrelated native stream row")
    for index, frame in enumerate(frames):
        if frame["kind"] == "resnapshot_required":
            check(frame["reason"] == "policy_changed" and family == "revoke" and index == 1 and len(frames) == 3 and frame["head"] == cuts[-1], "resnapshot and authorized recovery")
        else:
            check(frame["kind"] == "events" and all(e["seq"] <= frame["through"] for e in frame["events"]), "event cursor bound")
    return len(possible)


def negatives(cases):
    by_family = {r["family"]: r for r in cases}
    names = []
    def reject(family, label, change):
        mutant = deepcopy(by_family[family])
        change(mutant)
        try:
            verify_case(mutant)
        except (AssertionError, ValueError, KeyError, StopIteration, IndexError):
            names.append(label)
            return
        raise ValueError("counterexample survived: " + label)
    reject("cas", "third-state", lambda r: r["after"][0]["orders"].append(["unknown", "Extra"]))
    reject("retry", "second-receipt", lambda r: r["replies"][0]["reply"].update(operationId="replacement"))
    reject("fork", "source-child-alias", lambda r: r["after"][0].update(graph=r["after"][1]["graph"]))
    reject("budget", "created-money", lambda r: r["after"][1]["wallet"]["groups"][0]["limit"]["money"].update(minorUnits=100))
    reject("budget", "credit-before-debit", lambda r: r["visible"]["graphs"].__setitem__(0, r["before"][0]["graph"]))
    reject("budget", "debit-before-credit", lambda r: r["visible"]["graphs"].__setitem__(1, r["before"][1]["graph"]))
    reject("cas", "uncommitted-visibility", lambda r: r["during"]["receipts"].append(r["ledger"][0]))
    reject("cas", "dropped-domain-event", lambda r: next(f for f in r["stream"]["frames"] if f.get("events"))["events"].pop())
    reject("revoke", "wrong-principal", lambda r: r["trace"][1][1].update(principal="installation-owner"))
    reject("cas", "nonoverlapping-invocations", lambda r: r["trace"][1][0].update(tick=100000))
    return names


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--node", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = json.loads(args.report.read_bytes())
    root = Path(__file__).resolve().parents[5]
    def git(*words):
        return subprocess.check_output(["git", "-C", str(root), *words], text=True).strip()
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    fixture = Path(__file__).parents[1] / "fixtures" / "generated-campaign.v1.json"
    config = json.loads(fixture.read_bytes())["generator"]
    check(data["source"] == args.source == git("rev-parse", "HEAD") and data["productTree"] == git("rev-parse", "HEAD:product"), "exact source")
    status = subprocess.run(["git", "-C", str(root), "diff", "--quiet", "HEAD", "--", "product"], check=False)
    check(status.returncode == 0, "checkout product differs from observed source")
    check(data["test"] == digest(Path(__file__).with_name("concurrent-office.mjs")) and data["fixture"] == digest(fixture) and data["runtime"] == digest(args.node), "executed source bytes")
    expected = [(seed, i) for seed in config["seedSet"] for i in range(config["sequencesPerSeed"])]
    check([(r["seed"], r["sequence"]) for r in data["records"]] == expected, "frozen campaign coverage")
    verified = [verify_case(r) for r in data["records"]]
    counts = Counter((r["family"], r["plan"]["winner"]) for r in data["records"])
    check(len(counts) == 10 and all(v > 0 for v in counts.values()), "both physical commit orders in every family")
    controls = negatives(data["records"])
    result = {"format": "sobol.model02.concurrent-office.review.v1", "coverage": "partial",
              "source": args.source, "histories": len(verified), "raceCounts": {f"{k[0]}:{k[1]}": v for k, v in counts.items()},
              "negativeControls": controls, "observationSha256": digest(args.report)}
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
