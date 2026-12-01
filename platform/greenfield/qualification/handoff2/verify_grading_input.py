"""Read and compare immutable native execution records for an independent verifier."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def verifies_producer_plan(db, job, prompt, expected):
    review_input = prompt["reviewInput"]
    managed = db.execute("""
        SELECT 1 FROM sobol_control_input_imports
        WHERE json_extract(response,'$.purpose')='managed-work-plan'
          AND json_extract(response,'$.workOrderId')=? AND json_extract(response,'$.reviewInputPath')=?
          AND EXISTS (SELECT 1 FROM json_each(response,'$.inputs') f WHERE json_extract(f.value,'$.path')=?
                      AND json_extract(f.value,'$.oid')=? AND json_extract(f.value,'$.digest')=?)
        LIMIT 1
        """, (job["order_id"], review_input["path"], review_input["path"], review_input["oid"], review_input["digest"])).fetchone()
    if not managed:
        plan = prompt.get("plan")
        return isinstance(plan, dict) and plan.get("digest") == "sha256:" + expected
    # Managed producers commit the actual plan during the native turn, after the admission prompt.
    # Select the producer's latest version BEFORE checking its digest. An earlier matching revision is insufficient.
    plan = db.execute("""
        SELECT revision, digest, body, graph_key FROM sobol_control_plan_versions
        WHERE thread=? AND order_id=? ORDER BY revision DESC LIMIT 1
        """, (job["thread"], job["order_id"])).fetchone()
    if not plan or plan["digest"] != expected or hashlib.sha256(plan["body"].encode()).hexdigest() != expected:
        return False
    physical = db.execute("""
        SELECT 1 FROM sobol_control_native_plan_posts p
        JOIN sobol_control_plan_snapshots s ON s.thread=p.thread AND s.context=p.context
        JOIN sobol_control_native_physical a ON a.attempt=p.attempt
        JOIN sobol_control_charges c ON c.attempt=a.attempt
        WHERE p.thread=? AND s.revision=? AND s.digest=? AND s.body=?
          AND a.turn_attempt=? AND a.session_id=? AND a.work_order_id=?
          AND a.kind='primary' AND c.settlement IS NOT NULL LIMIT 1
        """, (job["thread"], plan["revision"], expected, plan["body"], job["attempt"], job["native_session"], job["order_id"])).fetchone()
    if not physical:
        return False
    graph = db.execute("""
        SELECT e.value,b.body FROM sobol_org_events e JOIN sobol_org_versions b ON b.digest=e.value
        WHERE e.branch=? AND e.kind='put' AND e.subject=? ORDER BY e.rev DESC LIMIT 1
        """, (job["branch"], plan["graph_key"])).fetchone()
    if not graph or hashlib.sha256(graph["body"].encode()).hexdigest() != graph["value"]:
        return False
    entity = json.loads(graph["body"])
    if (entity.get("key"),entity.get("kind"),entity.get("parent"),entity.get("state")) != (
            plan["graph_key"],"plan",job["order_key"],"committed"):
        return False
    details = json.loads(entity["text"])
    return (details.get("revision") == plan["revision"] and details.get("sha256") == expected and
            details.get("plan") == json.loads(plan["body"]))


def main():
    packet=json.load(sys.stdin)
    database=Path(packet["database"])
    if (not database.is_absolute() or database.resolve()!=database or database.name!="statev2.sqlite"
            or database.parent.name!="userdata" or database.parents[1].name!="t3" or database.parents[3]!=Path("/tmp")
            or not database.parents[2].name.startswith("h2-receiver-") or database.stat().st_uid!=os.getuid()):
        raise ValueError("unexpected product database for independent signing")
    native=packet["native"]
    with sqlite3.connect(database.as_uri()+"?mode=ro",uri=True) as db:
        db.row_factory=sqlite3.Row
        query="""SELECT j.order_id,j.order_key,j.thread,j.run,j.attempt,j.native_session,j.sealed_tree,j.prompt,a.branch,a.generation+1 AS generation
                 FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
                 JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread AND r.status='completed'
                 JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run AND t.status='completed'
                 WHERE j.thread=? AND j.settled=1"""
        for role in ("producer","reviewer"):
            identity=native[role]
            row=db.execute(query,(identity["threadId"],)).fetchone()
            if not row or tuple(row[k] for k in ("order_id","generation","run","attempt","native_session"))!=tuple(
                    identity[k] for k in ("workOrderId","generation","runId","attemptId","nativeSessionId")):
                raise ValueError("claimed " + role + " identity differs from its observed terminal native run")
            if role=="producer":
                prompt=json.loads(row["prompt"])
                issue=native["binding"]
                result=db.execute("SELECT oid FROM sobol_control_native_results WHERE thread=? AND path='results/app.mjs'",(row["thread"],)).fetchone()
                if (not result or result["oid"]!=packet["artifactOid"] or row["sealed_tree"]!=packet["workspaceTree"]
                        or prompt["reviewInput"]["digest"]!="sha256:"+issue["input"] or prompt["criteria"]["digest"]!="sha256:"+issue["criteria"]
                        or not verifies_producer_plan(db, row, prompt, issue["plan"])):
                    raise ValueError("reviewer could not verify the issued product, input, criteria, plan or settled workspace")
    actual=subprocess.check_output(["git","--git-dir",database.parents[2]/"artifacts.git","cat-file","blob",packet["artifactOid"]])
    if actual!=base64.b64decode(packet["artifactBase64"],validate=True) or hashlib.sha256(actual).hexdigest()!=native["binding"]["artifact"]:
        raise ValueError("independent native artifact observation differs from transferred source")


if __name__=="__main__":
    main()
