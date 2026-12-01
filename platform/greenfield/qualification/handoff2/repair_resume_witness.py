"""Read the signed repair activation, its native grants, and physical settlements."""
import contextlib
import hashlib
import sqlite3
import time


def resume_snapshot(database, order, operation):
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN")
        activation=db.execute("""
            SELECT a.status,a.generation,a.branch,a.org,a.root,a.extent,a.principal,
                   json_extract(ar.receipt,'$.error.code') AS error_code
            FROM sobol_control_activations a LEFT JOIN sobol_control_activation_receipts ar
              ON ar.operation=a.id AND ar.seq=(SELECT max(seq) FROM sobol_control_activation_receipts WHERE operation=a.id)
            WHERE a.id=?""",(operation,)).fetchone()
        jobs=db.execute("""
            SELECT j.thread,j.previous_thread,j.repair_marker,j.order_id,j.order_key,j.run,j.attempt,j.native_session,
                   j.tree_oid,prior.sealed_tree AS prior_tree,j.prepared,j.submitted,j.settled,
                   r.status AS run_status,t.status AS attempt_status,j.usage_problem
            FROM sobol_control_native_orders j
            LEFT JOIN sobol_control_native_orders prior ON prior.thread=j.previous_thread AND prior.order_id=j.order_id
            LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
            LEFT JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run AND t.thread_id=j.thread
            WHERE j.activation=? AND j.order_id=?""",(operation,order)).fetchall()
        def physical(sql,bindings):
            records=db.execute("""SELECT p.attempt,p.turn_attempt,p.work_order_id,p.session_id,p.generation,p.kind,
                      p.body_digest,c.hold,c.settlement,price.model_id,price.input_rate,price.output_rate,
                      j.thread,j.run
                FROM sobol_control_native_physical p JOIN sobol_control_native_orders j ON j.attempt=p.turn_attempt
                JOIN sobol_control_charges c ON c.attempt=p.attempt
                LEFT JOIN sobol_control_native_prices price ON price.attempt=p.attempt """+sql,bindings).fetchall()
            return [dict(row) for row in records]
        child=physical("WHERE j.activation=? AND p.work_order_id=? ORDER BY p.rowid",(operation,order))
        keeper=physical("JOIN sobol_control_keeper_continuations k ON k.attempt=p.attempt WHERE k.operation=?",(operation,))
        outcome={"activation":dict(activation) if activation else None,"jobs":[dict(j) for j in jobs],
                 "producerPhysical":child,"keeperContinuation":keeper}
        for job in outcome["jobs"]:
            # The problem blob can contain process output. Retain its identity independently.
            problem=job.pop("usage_problem")
            job["usageProblemSha256"]=hashlib.sha256(str(problem).encode()).hexdigest() if problem else None
        return outcome


def await_repair_admission(database, order, operation, prior, signed, keeper, progress, deadline):
    while True:
        state=resume_snapshot(database,order,operation)
        progress["whileKeeperLive"]=state
        activation=state["activation"]
        jobs=state["jobs"]
        if not activation or len(jobs)!=1:
            raise AssertionError("keeper receipt does not identify one native repair activation and job")
        job=jobs[0]
        if (activation["extent"]!="self" or activation["root"]!=job["order_key"] or
                activation["principal"]!="native:"+keeper["threadId"] or job["previous_thread"]!=prior["thread"] or
                job["tree_oid"]!=prior["sealed_tree"] or job["prior_tree"]!=prior["sealed_tree"] or
                job["repair_marker"]!=signed["receipt"]["resultRef"]["id"]):
            raise AssertionError("keeper receipt points at a different root, signed return, or sealed producer")
        if activation["status"] in {"cancelled","failed"} or job["run_status"] in {"failed","cancelled"}:
            raise AssertionError("native signed repair activation ended before it admitted the continued producer")
        if (all(job[k] for k in ("thread","run","attempt","native_session")) and
                job["run_status"] in {"running","completed"} and job["attempt_status"] in {"running","completed"}):
            if job["attempt"]==prior["attempt"] or job["thread"]==prior["thread"]:
                raise AssertionError("signed repair reused the first native producer attempt")
            return job
        if time.monotonic()>=deadline:
            raise TimeoutError("signed repair did not admit its exact continued producer while the keeper was live")
        time.sleep(.2)
