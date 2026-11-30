"""Observe two live installed continuations at the same provider boundary, with and without a committed pause."""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from uuid import uuid4


def ensure(ok, why):
    if not ok:
        raise ValueError(why)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(args):
    path = args.output.with_suffix(".partial")
    path.write_text(json.dumps(args.report, indent=2, ensure_ascii=False) + "\n")
    path.replace(args.output)


def query_turn(database, order):
    with contextlib.closing(sqlite3.connect(database.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        turns = [dict(r) for r in db.execute("""
            SELECT j.thread,j.run,j.attempt,j.native_session,a.status AS activation,
                   r.status AS runStatus,t.status AS attemptStatus
              FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
              LEFT JOIN orchestration_v2_projection_runs r ON r.thread_id=j.thread AND r.run_id=j.run
              LEFT JOIN orchestration_v2_projection_run_attempts t ON t.thread_id=j.thread AND t.attempt_id=j.attempt
             WHERE j.order_id=?""",(order,))]
        attempts = []
        if db.execute("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_physical'").fetchone():
            attempts = [dict(r) for r in db.execute("""
                SELECT p.attempt,p.logical_id,p.body_digest,c.settlement,h.rev AS reserveRevision
                  FROM sobol_control_native_physical p JOIN sobol_control_charges c ON c.attempt=p.attempt
                  JOIN sobol_control_charge_evidence h ON h.attempt=p.attempt AND h.action='reserve'
                 WHERE p.work_order_id=? ORDER BY h.rev,p.attempt""",(order,))]
    return {"turns":turns,"attempts":attempts}


def terminal(value):
    return len(value["turns"]) == 1 and all(value["turns"][0][k] in ("cancelled","completed","failed","interrupted")
                                           for k in ("runStatus","attemptStatus"))


def observe_case(args, env, mode, policy, fixture):
    from handoff_host import branch_expected
    from office_mcp_scenario import NoRedirect, administrative_token, owner_command
    from physical_request_witness import PhysicalRequestWitness
    from rendezvous import owner_rpc

    url, secret, _, _, database, _, _, _, provider = env
    caller = lambda tag, op, value: owner_rpc(args, url, secret, tag, op, value)
    def read(op, scope, point=None, arguments=None):
        return caller("Query",op,{"scope":scope,"readPoint":point or {"mode":"live"},"args":arguments or {}})
    def write(op, scope, fields):
        return caller("Command",op,{"scope":scope,"requestId":str(uuid4()),"expected":branch_expected(read,scope),"args":fields})
    ref = {"id":"model02-"+mode,"digest":"sha256:"+hashlib.sha256(("model02-"+mode).encode()).hexdigest()}
    opened = caller("Command","organization.create",{"requestId":str(uuid4()),"expected":{"policyRevision":policy},
                    "args":{"name":"Concurrent "+mode,"initialState":"paused","advisorDefinitionRef":ref}})
    ensure(opened["status"]=="succeeded","organization bootstrap")
    scope = opened["resultRef"]["scope"]
    observations = {"mode":mode,"scope":scope,"bootstrapCommit":opened["commitSeq"],"wire":[],"boundaries":[]}
    args.report["cases"].append(observations)
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    owner = administrative_token(url,secret,http)
    rates = fixture["pricing"]["ratesPerToken"]["inert"]
    wallet = owner_command(url,owner,http,{"op":"control.fund","requestId":str(uuid4()),"scope":scope,
             "expected":branch_expected(read,scope),"authorizationRef":ref,
             "amount":{"money":{"currency":fixture["pricing"]["currency"],"minorUnits":fixture["pricing"]["rootBudgetMinorUnits"]},"tokens":100000,"wallTimeMs":None},
             "tariff":{"inputTokenMinorUnits":rates["inputMinorUnits"],"outputTokenMinorUnits":rates["outputMinorUnits"]}})
    observations["budget"] = wallet["budgetId"]
    work = write("workOrder.create",scope,{"title":"Inspect files "+mode,"description":provider.prompt+" List the visible fixture inventory once.",
                 "criteria":{"kind":"draft","draft":{"items":[{"id":"inventory","description":"Read the inventory.",
                   "verification":{"kind":"test","instruction":"Check that a file listing was returned."},"required":True}]}},
                 "assigneeId":read("organization.get",scope)["data"]["advisorId"],"priority":"normal","parentWorkOrderId":None})
    ensure(work["status"]=="succeeded","genuine native work order")
    order = observations["workOrder"] = work["resultRef"]["id"]
    seen, release = threading.Event(), threading.Event()
    problems = []
    witness = PhysicalRequestWitness(database,order,provider,observations["wire"])
    def stamp(phase):
        observations["boundaries"].append({"phase":phase,"ns":time.monotonic_ns()})
    def answer(request, ordinal):
        try:
            probe = observations["wire"][-1]
            ensure(probe["ordinal"] == ordinal and len(probe["committedReserves"]) == 1,"provider received bytes without one actual earlier wallet hold")
            if not seen.is_set():
                ensure("glob" in {t["function"]["name"] for t in request.get("tools",[])},"compiled core did not offer file glob")
                stamp("first-enter");seen.set()
                ensure(release.wait(90),"provider release timed out")
                stamp("first-release")
                return {"name":"glob","arguments":{"pattern":"*.json"}}
            stamp("next-enter")
            ensure(len(observations["wire"]) == 2,"extra model POST")
            return "Finished."
        except Exception as e:
            problems.append(str(e));seen.set()
            return "Stopped."
    def await_state(label, predicate):
        end = time.monotonic()+120
        while time.monotonic() < end:
            state = query_turn(database,order)
            if predicate(state):
                return state
            if terminal(state):
                raise AssertionError("native turn terminated before "+label)
            time.sleep(.10)
        raise TimeoutError(label)
    start = len(provider.request_digests)
    provider.routes[order] = witness.receive(answer)
    try:
        stamp("submit")
        resumed = write("scope.resume",scope,{"reason":"Start a fresh funded native inventory."})
        ensure(resumed["status"] == "accepted","native activation")
        observations["activationId"] = resumed["operationId"]
        save(args)
        await_state("first managed POST",lambda state: seen.is_set())
        ensure(not problems,str(problems))
        observations["prePause"] = query_turn(database,order)
        if mode == "pause":
            paused = write("scope.pause",scope,{"reason":"Fence new requests before this tool continuation."})
            ensure(paused["status"]=="succeeded" and paused["phase"]=="paused","authenticated committed pause")
            stamp("fence-committed")
            observations["fence"] = {"commit":paused["commitSeq"],"operation":paused["operationId"],"expected":branch_expected(read,scope)}
            observations["atFence"] = query_turn(database,order)
        release.set()
        done = await_state("terminal native run and attempt",terminal)
        stamp("terminal")
        ensure(not problems,str(problems))
        wanted = 2 if mode == "continue" else 1
        ensure(len(done["attempts"]) == len(observations["wire"]) == wanted,"wrong native attempt or provider send count")
        ensure(provider.request_digests[start:] == [v["bodySha256"] for v in observations["wire"]] ==
               [v["body_digest"] for v in done["attempts"]],"unattributed physical send or wallet row")
        if mode == "continue":
            ensure(done["turns"][0]["runStatus"] == done["turns"][0]["attemptStatus"] == "completed","unpaused control failed")
            witness.verify(fixture)
        else:
            before, after = observations["prePause"]["attempts"], observations["atFence"]["attempts"]
            ensure(len(before)==len(after)==1 and before[0]["attempt"]==after[0]["attempt"]==done["attempts"][0]["attempt"]
                   and done["turns"][0]["activation"]=="cancelled","new admission survived committed pause")
            witness.verify(fixture,request_count=1,allow_unsettled=True)
        observations["resources"] = read("resources.get",scope)["data"]["total"]
        return read("capabilities.get",scope)["data"]["policyRevision"]
    finally:
        release.set()
        observations["lastJournal"] = query_turn(database,order)
        observations["providerBodyDigests"] = provider.request_digests[start:]
        provider.routes.pop(order,None)
        save(args)


def main():
    p = argparse.ArgumentParser()
    for name in ("kit","archive","delivery","playwright-root","chromium","output"):
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--source", help="Git checkout verified by the receiving job before entering its isolated home")
    args = p.parse_args()
    sources = Path(__file__).resolve().parents[1]
    source = args.source or subprocess.check_output(["git","-C",str(sources),"rev-parse","HEAD"],text=True).strip()
    delivery = json.loads(args.delivery.read_bytes())
    generation = delivery["generation"]
    ensure(args.archive.stat().st_size == delivery["tarBytes"] and digest(args.archive) == delivery["tarSha256"], "original archive bytes")
    ensure(json.loads((args.kit/"kit.json").read_bytes())["generation"] == generation,"kit generation")
    fixture = sources/"fixtures/organization.fixture.v1.json"
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.report = {"format":"sobol.model02.installed.pause.v1","harnessSource":source,
                   "generation":generation,"archiveSha256":delivery["tarSha256"],"deliverySha256":digest(args.delivery),
                   "stockElf":digest(args.kit/"generation/bin/opencode"),"node":digest(args.kit/"generation/bin/node"),
                   "fixtureSha256":digest(fixture),"observerSha256":digest(Path(__file__)),"cases":[],"status":"running"}
    save(args)
    try:
        with tempfile.TemporaryDirectory(prefix="model02-installed-") as area:
            root = Path(area)
            for path in [*sources.glob("*.py"),*sources.glob("*.mjs")]:
                shutil.copy2(path,root/path.name)
            shutil.copy2(fixture,root/fixture.name)
            sys.path.insert(0,str(root))
            from installed import launch
            from rendezvous import public_rpc, use_owner_rpc_channel
            with launch(args.kit.resolve(),generation,True) as env:
                origin,secret,_,_,_,_,ordinary,_,provider = env
                baseline = args.report["ordinary"] = ordinary()
                save(args)
                with use_owner_rpc_channel(args,origin,secret):
                    selection = {"instanceId":"opencode","model":provider.selection}
                    project = public_rpc(args,origin,secret,"projects.mutate",{"type":"project.update","commandId":str(uuid4()),
                                         "projectId":baseline["nativeProject"],"defaultModelSelection":selection})
                    ensure(project["defaultModelSelection"]==selection,"ordinary native registry selection")
                    policy = 1
                    for mode in ("continue","pause"):
                        policy = observe_case(args,env,mode,policy,json.loads(fixture.read_bytes()))
            args.report["status"] = "observed"
    except Exception as exc:
        args.report.update(status="failed",error=type(exc).__name__+": "+str(exc));raise
    finally:
        save(args)


if __name__ == "__main__":
    main()
