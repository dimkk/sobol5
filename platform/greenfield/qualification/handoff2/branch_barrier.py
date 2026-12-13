"""Measure two real branch-selected OpenCode requests across a native pause and a late reply."""
import concurrent.futures
import contextlib
import hashlib
import json
import sqlite3
import stat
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


def branch_admissions(database, branch):
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("BEGIN")
        jobs=db.execute("""SELECT j.order_id,j.thread,j.attempt FROM sobol_control_native_orders j
            JOIN sobol_control_activations a ON a.id=j.activation
            WHERE a.branch=? AND j.attempt IS NOT NULL ORDER BY j.thread""",(branch,)).fetchall()
        physical=db.execute("""SELECT p.work_order_id,p.turn_attempt,p.attempt FROM sobol_control_native_physical p
            JOIN sobol_control_charges c ON c.attempt=p.attempt WHERE c.branch=? ORDER BY p.attempt""",(branch,)).fetchall()
    return {"admittedWorkers":jobs,"physicalAttempts":physical}


def workspace_files(database, job):
    root=database.parents[2]/"work-orders"
    path=root/job["thread"]
    if path.parent!=root or path.is_symlink() or not path.is_dir():
        raise AssertionError("native thread has no separate host work directory")
    marker=json.loads((path/".git/sobol-origin").read_bytes())
    if marker!={"thread":job["thread"],"tree":job["tree_oid"]}:
        raise AssertionError("native private workspace does not name its issued job and prepared Git tree")
    def file_record(file):
        if file.is_symlink():
            raise AssertionError("a native workspace input or result is a link")
        if not file.exists():
            return None
        info=file.stat()
        if not stat.S_ISREG(info.st_mode):
            raise AssertionError("a native workspace input or result is not a regular file")
        return {"identity":[info.st_dev,info.st_ino],"sha256":hashlib.sha256(file.read_bytes()).hexdigest()}
    if (path/"results").is_symlink():
        raise AssertionError("native results directory escaped the private workspace")
    directory=path.stat()
    return {"marker":marker,"directory":[directory.st_dev,directory.st_ino],
            "input":file_record(path/"app.mjs"),"result":file_record(path/"results/app.mjs")}


def barrier_observation(database, receipts, entered):
    """Diagnose a missed deadline without recording prompts, identities or error text."""
    result = {}
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
        db.execute("BEGIN")
        db.row_factory = sqlite3.Row
        for label, (order, response) in receipts.items():
            status = response.get("status")
            error = (response.get("error") or {}).get("code")
            result[label] = {
                "accepted": status == "accepted",
                "entered": order in entered,
                "denial": error if error in {"FORBIDDEN", "BINDING_STALE", "STALE_REVISION",
                    "EXTERNAL_EFFECT_UNRESOLVED", "MODEL_NOT_ALLOWED", "INSUFFICIENT_BUDGET",
                    "BRANCH_NOT_PAUSED", "SCOPE_MISMATCH", "GENERATION_CHANGED"} else None,
                "jobs": [dict(row) for row in db.execute("""
                    SELECT a.status AS activation,j.prepared,j.submitted,j.settled,
                           j.attempt IS NOT NULL AS attempted,j.native_session IS NOT NULL AS attached,
                           j.usage_problem IS NOT NULL AS disputed,
                           (SELECT count(*) FROM sobol_control_native_physical p
                             WHERE p.work_order_id=j.order_id AND p.turn_attempt=j.attempt) AS requests
                    FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
                    WHERE j.activation=? AND j.order_id=?""", (response.get("operationId"),order))],
            }
    return result


def rebind_main(original, latest, before, current):
    """Keep the original paused obligation. Only its branch revision may advance."""
    earlier, later = original["expected"], latest["expected"]
    if (original["scope"] != latest["scope"] or original["args"] != latest["args"]
            or original["requestId"] == latest["requestId"]
            or earlier["policyRevision"] != later["policyRevision"]
            or earlier["activationGeneration"] != later["activationGeneration"]
            or later["branchRevision"] < earlier["branchRevision"]
            or not before["entities"] or before != current):
        raise AssertionError("main obligation, permissions or generation changed before parallel admission")
    return latest


def overlap_and_pause(witness, database, main, experiment, launch_main, launch_experiment, pause, read_paused, read_fixed_pause,
                      main_reply, approve_main, main_wire, experiment_wire, record):
    """Both launch functions submit native funded canonical commands and return their receipts."""
    if not witness.alternate_selection or witness.selection==witness.alternate_selection:
        raise AssertionError("the stock provider registry needs two distinct permitted model selections")
    alternate_port=next(row["port"] for row in witness.profiles if row["instanceId"]==witness.alternate_instance_id)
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
    record({"phase":"branch-overlap-fault-armed","scenarioId":"E2E-02","stepId":"S12","surface":"harness",
            "coverage":"operation_and_assertions","fault":"F-08","armedNs":time.monotonic_ns(),
            "workOrders":[main,experiment],"instances":[witness.instance_id,witness.alternate_instance_id]})
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
            # The advisor lives in the source branch. Its native MCP call can
            # advance that branch before the owner can submit a conditional
            # resume. Bind the owner command after the child admission ACK.
            # The provider barrier is already armed. Neither POST is released.
            child=workers.submit(launch_experiment)
            try:
                b=child.result(timeout=45)
                if b.get("status")!="accepted":
                    raise AssertionError("advisor failed to admit the experiment")
                a=workers.submit(launch_main).result(timeout=45)
                if a.get("status")!="accepted":
                    raise AssertionError("owner failed to admit the main branch")
                with guard:
                    if not guard.wait_for(lambda:len(observations)>=1,timeout=75):
                        raise TimeoutError("neither native funded branch reached its actual deterministic provider")
                    first=min(x["enteredNs"] for x in observations.values())
                    remaining=(first+8_000_000_000-time.monotonic_ns())/1e9
                    if not guard.wait_for(lambda:len(observations)==2,timeout=max(remaining,0)):
                        try:
                            detail = barrier_observation(database, {"source":(main,a),"child":(experiment,b)}, observations)
                            record({"phase":"physical-overlap-timeout","deadlineMs":8000,"branches":detail})
                        except (sqlite3.Error, KeyError, TypeError, AttributeError):
                            record({"phase":"physical-overlap-observation-unavailable"})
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
                if b["audit"]["channel"]!="mcp" or not b["audit"]["actorRef"].startswith("native:") or fork_identity["generation"]!=b["audit"]["actual"]["activationGeneration"]+1:
                    raise AssertionError("experimental worker did not bind the native advisor's explicit generation")
                record({"phase":"advisor-resumed-portable-experiment","scenarioId":"E2E-02","stepId":"S13","surface":"mcp_native",
                        "coverage":"operation_and_assertions","receipt":b,"observedNativeBinding":fork_identity})
                before={name:workspace_files(database,job) for name,job in (("main",source_identity),("experiment",fork_identity))}
                left,right=before["main"],before["experiment"]
                if (left["directory"]==right["directory"] or not left["input"] or not right["input"] or
                    left["input"]["identity"]==right["input"]["identity"] or left["input"]["sha256"]!=right["input"]["sha256"] or
                    left["result"] is not None or right["result"] is not None):
                    raise AssertionError("the isolated funded branches did not start with separate copies of the frozen input")
                first,second=sorted(item["enteredNs"] for item in observations.values())
                if second-first>8_000_000_000:
                    raise AssertionError("physical requests exceeded the frozen eight-second arrival deadline")
                record({"phase":"two-live-distinct-native-posts","scenarioId":"E2E-02","stepId":"S14","surface":"harness",
                        "coverage":"operation_and_assertions","firstEnteredNs":first,"lastEnteredNs":second,"deadlineMs":8000,
                        "source":source_identity,"child":fork_identity,"workspaces":before})
                admitted=branch_admissions(database,fork_identity["branch"])
                if ((experiment,fork_identity["thread"],fork_identity["attempt"]) not in admitted["admittedWorkers"]
                    or len(admitted["physicalAttempts"])!=1):
                    raise AssertionError("the child native ledger did not contain the single in-flight branch attempt")
                alternate_before=[row.copy() for row in witness.received if row["port"]==alternate_port]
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
        after={name:workspace_files(database,job) for name,job in (("main",source_identity),("experiment",fork_identity))}
        alternate_after=[row for row in witness.received if row["port"]==alternate_port]
        after_admission=branch_admissions(database,fork_identity["branch"])
        if after_admission!=admitted or alternate_after!=alternate_before:
            raise AssertionError("a third-party physical delivery or issued native attempt entered the paused experiment")
        pause_record={"phase":"no-new-branch-admission-through-late-reply","scenarioId":"E2E-02","stepId":"S15",
                "surface":"harness","coverage":"partial","pauseReceipt":paused,"before":admitted,"after":after_admission,
                "physicalBefore":alternate_before,"physicalAfter":alternate_after,"observedAfterNs":time.monotonic_ns()}
        # The provider responses have already been released. A browser startup never extends the fault interval.
        try:
            pause_record["pauseReads"]=read_fixed_pause(paused)
        finally:
            record(pause_record)
        if (after["experiment"]!=before["experiment"] or after["main"]["input"]!=before["main"]["input"]
                or after["main"]["result"] is None or after["main"]["result"]["sha256"]!=before["main"]["input"]["sha256"]):
            raise AssertionError("main output did not remain separate from the paused child's private workspace")
        record({"phase":"main-and-paused-workspaces-after-release","scenarioId":"E2E-02","stepId":"S16","surface":"harness",
                "coverage":"partial","before":before,"after":after,"releasedNs":{k:r["releasedNs"] for k,r in observations.items()},
                "sourceSettlement":observed})
        return {"phase":"two-physical-provider-requests-across-pause","source":source_identity,"sourceSettlement":observed,"child":fork_identity,
                "nativeSourceActivation":a["operationId"],"nativeExperimentActivation":b["operationId"],
                "pauseCommitSeq":paused["commitSeq"],"pauseMonotonicNs":cut,
                "overlapNs":min(r["releasedNs"] for r in observations.values())-max(r["enteredNs"] for r in observations.values()),
                "observations":[{**r,"requestSha256":witness.request_digests[r["ordinal"]-1]} for r in observations.values()]}
    finally:
        released.set()
        witness.routes.pop(main,None)
        witness.routes.pop(experiment,None)
