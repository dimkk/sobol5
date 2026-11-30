"""Read and compare immutable native execution records for an independent verifier."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys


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
        query="""SELECT j.order_id,j.thread,j.run,j.attempt,j.native_session,j.sealed_tree,j.prompt,a.generation+1 AS generation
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
                        or prompt["plan"]["digest"]!="sha256:"+issue["plan"]):
                    raise ValueError("reviewer could not verify the issued product, input, criteria, plan or settled workspace")
    actual=subprocess.check_output(["git","--git-dir",database.parents[2]/"artifacts.git","cat-file","blob",packet["artifactOid"]])
    if actual!=base64.b64decode(packet["artifactBase64"],validate=True) or hashlib.sha256(actual).hexdigest()!=native["binding"]["artifact"]:
        raise ValueError("independent native artifact observation differs from transferred source")


if __name__=="__main__":
    main()
