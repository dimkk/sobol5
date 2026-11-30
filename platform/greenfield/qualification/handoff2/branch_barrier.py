"""Measure two real branch-selected OpenCode requests across a native pause and a late reply."""
import concurrent.futures
import contextlib
import hashlib
import json
import sqlite3
import threading
import time

from execution_scenario import observe_settlement


def native_attempt(database, order, operation):
    query = """SELECT j.thread,j.run,j.attempt,j.native_session,j.provider_session,j.model,j.tree_oid,
                      j.order_id,j.instance,a.branch,a.generation+1 AS generation
               FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
               WHERE j.activation=? AND j.order_id=? AND j.native_session IS NOT NULL"""
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        rows=db.execute(query,(operation,order)).fetchall()
    if len(rows)!=1 or not all(rows[0][k] for k in ("thread","run","attempt","native_session","provider_session")):
        raise AssertionError("a physical deterministic request has no unique native T3 identity")
    return dict(rows[0])


def overlap_and_pause(witness, database, main, experiment, launch_main, launch_experiment, pause, read_paused,
                      main_reply, approve_main, main_wire, experiment_wire):
    """Both launch functions submit native funded canonical commands and return their receipts."""
    if not witness.alternate_selection or witness.selection==witness.alternate_selection:
        raise AssertionError("the stock provider registry needs two distinct permitted model selections")
    observations={}
    problems=[]
    guard=threading.Condition()
    released=threading.Event()
    def route(order, selection, branch):
        def respond(request, ordinal):
            if order == main and released.is_set() and order in observations:
                return main_reply(request, ordinal)
            stamp=time.monotonic_ns()
            with guard:
                if order in observations:
                    problems.append("unexpected duplicate provider request during branch barrier")
                if request.get("model")!=selection.split("/",1)[1]:
                    problems.append("physical provider used another model on "+branch)
                observations[order]={"branch":branch,"ordinal":ordinal,"model":request.get("model"),
                                     "enteredNs":stamp,"promptDigest":hashlib.sha256(
                                         json.dumps(request["messages"],ensure_ascii=False,sort_keys=True).encode()).hexdigest()}
                guard.notify_all()
            if not released.wait(30):
                problems.append("branch pause and provider-release barrier timed out")
            observations[order]["releasedNs"]=time.monotonic_ns()
            return main_reply(request, ordinal) if order == main else "FIXTURE_BRANCH_MODEL_ONLY_"+branch
        return respond
    witness.routes[main]=main_wire.receive(route(main,witness.selection,"main"))
    witness.routes[experiment]=experiment_wire.receive(route(experiment,witness.alternate_selection,"experiment"))
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            source=workers.submit(launch_main)
            child=workers.submit(launch_experiment)
            try:
                a,b=source.result(timeout=45),child.result(timeout=45)
                with guard:
                    if not guard.wait_for(lambda:len(observations)>=1,timeout=75):
                        raise TimeoutError("neither native funded branch reached its actual deterministic provider")
                    first=min(x["enteredNs"] for x in observations.values())
                    remaining=(first+8_000_000_000-time.monotonic_ns())/1e9
                    if not guard.wait_for(lambda:len(observations)==2,timeout=max(remaining,0)):
                        raise TimeoutError("second real provider POST missed the frozen eight-second barrier")
                if problems:
                    raise AssertionError("; ".join(problems))
                source_identity=native_attempt(database,main,a["operationId"])
                fork_identity=native_attempt(database,experiment,b["operationId"])
                if (source_identity["instance"] != witness.instance_id or fork_identity["instance"] != witness.alternate_instance_id
                        or source_identity["instance"] == fork_identity["instance"]):
                    raise AssertionError("both active jobs must use their separately authorized native provider instances")
                if any(source_identity[k]==fork_identity[k] for k in ("thread","run","attempt","native_session","provider_session")):
                    raise AssertionError("independent branches shared a live execution identity")
                if source_identity["model"]!=witness.selection or fork_identity["model"]!=witness.alternate_selection:
                    raise AssertionError("selected T3 model differs from the two observed HTTP requests")
                paused=pause()
                if paused["status"]!="succeeded" or paused["phase"]!="paused" or not read_paused(paused):
                    raise AssertionError("Office and MCP did not independently observe the committed branch pause")
                cut=time.monotonic_ns()
            finally:
                released.set()
        deadline=time.monotonic()+8
        while not all("releasedNs" in row for row in observations.values()) and time.monotonic()<deadline:
            time.sleep(.05)
        if len(observations)!=2 or any(not (r["enteredNs"]<=cut<=r.get("releasedNs",0)) for r in observations.values()):
            raise AssertionError("the two physical provider intervals do not overlap the acknowledged pause")
        observed=observe_settlement(database,main,a["operationId"],time.monotonic()+120,approve_main)
        if observed["thread"]!=source_identity["thread"]:
            raise AssertionError("pausing the experiment interrupted the main branch or admitted another physical request")
        return {"phase":"two-physical-provider-requests-across-pause","source":source_identity,"sourceSettlement":observed,"child":fork_identity,
                "nativeSourceActivation":a["operationId"],"nativeExperimentActivation":b["operationId"],
                "pauseCommitSeq":paused["commitSeq"],"pauseMonotonicNs":cut,
                "overlapNs":min(r["releasedNs"] for r in observations.values())-max(r["enteredNs"] for r in observations.values()),
                "observations":[{**r,"requestSha256":witness.request_digests[r["ordinal"]-1]} for r in observations.values()]}
    finally:
        released.set()
        witness.routes.pop(main,None)
        witness.routes.pop(experiment,None)
