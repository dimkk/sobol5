"""Measure a clean whole-organization transfer between distinct installed Linux hosts."""
import contextlib
import copy
import hashlib
import json
import sqlite3
import subprocess
import time
import urllib.request

from handoff_host import (
    branch_expected, canonical, create_export, machine, restore, retired_mcp_denial,
    retired_resume_denial, verify_transport,
)
from installed import digest, launch
from native_mcp import Mcp, NoRedirect
from office_mcp_scenario import (
    administrative_token, change_grant, owner_command, request_id,
)
from execution_scenario import observe_settlement
from provider_mcp_scenario import prepare_provider_fork
from rendezvous import owner_rpc, public_rpc
import rendezvous

PAYLOAD = b"Installed clean organization transfer, recorded by the owner.\n"


def require(predicate, message):
    if not predicate:
        raise ValueError(message)


def session(origin, bootstrap):
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    return administrative_token(origin, bootstrap, http), http


def mcp_reader(mcp, names):
    def read(operation, scope, point=None, page=None):
        value = {"scope": scope, "readPoint": point or {"mode": "live"}, "args": {}}
        if page:
            value["page"] = page
        return mcp.call(names[operation], value)
    return read


def counts(database, witness):
    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        legacy = db.execute("SELECT COUNT(*) FROM sobol_model_attempts").fetchone()[0]
        rows = db.execute("""
            SELECT p.attempt, p.body_digest, c.settlement, p.work_order_id, j.activation
            FROM sobol_control_native_physical p
            LEFT JOIN sobol_control_charges c ON c.attempt = p.attempt
            LEFT JOIN sobol_control_native_orders j ON p.turn_attempt = j.attempt
            ORDER BY p.attempt
        """).fetchall()
        charge_count = db.execute("SELECT COUNT(*) FROM sobol_control_charges").fetchone()[0]
        orders = db.execute("SELECT COUNT(*) FROM sobol_control_native_orders").fetchone()[0]
        activations = db.execute("SELECT COUNT(*) FROM sobol_control_activations").fetchone()[0]
        ledger = db.execute("SELECT attempt, action, amount FROM sobol_control_charge_evidence ORDER BY rev, attempt, action").fetchall()
    return {"legacyAttempts": legacy, "wireRequests": list(witness.request_digests),
            "allArrivals": [{"ordinal": e["ordinal"], "bodySha256": e.get("sha256")} for e in witness.received],
            "nativeOrders": orders, "activations": activations, "walletCharges": charge_count,
            "walletHistory": [{"attemptId": k, "action": action, "amount": json.loads(amount)} for k, action, amount in ledger],
            "managedRequests": [{"attemptId": attempt, "bodySha256": body, "workOrderId": order, "activation": activation,
                "settlement": json.loads(price) if price is not None else None} for attempt, body, price, order, activation in rows]}


def clean_receiver():
    return {"legacyAttempts": 0, "nativeOrders": 0, "activations": 0, "wireRequests": [], "allArrivals": [],
            "walletCharges": 0, "walletHistory": [], "managedRequests": []}


def git_asset(gitdir):
    git = ["git", "-C", str(gitdir)]
    blob = subprocess.check_output(git + ["hash-object", "-w", "--stdin"], input=PAYLOAD).decode().strip()
    entry = ("100644 blob " + blob + "\treport.txt\n").encode()
    tree = subprocess.check_output(git + ["mktree"], input=entry).decode().strip()
    return {"tree": tree, "blob": blob, "sha256": hashlib.sha256(PAYLOAD).hexdigest()}


def source_organization(args, origin, bootstrap, database, witness, project):
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    owner = administrative_token(origin, bootstrap, http)
    def read(operation, scope):
        return owner_rpc(args, origin, bootstrap, "Query", operation,
                         {"scope": scope, "readPoint": {"mode": "live"}, "args": {}})
    def write(operation, scope, arguments):
        return owner_rpc(args, origin, bootstrap, "Command", operation,
                         {"scope": scope, "requestId": request_id(), "expected": branch_expected(read, scope), "args": arguments})
    definition = {"id": "lifecycle-transfer", "digest": "sha256:"+hashlib.sha256(b"lifecycle-transfer-9001").hexdigest()}
    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)) as db:
        policy = db.execute("SELECT policy FROM sobol_control_authority WHERE singleton=1").fetchone()[0]
    opened = owner_rpc(args, origin, bootstrap, "Command", "organization.create", {"requestId": request_id(),
                       "expected": {"policyRevision": policy}, "args": {"name": "Cross-host recovery 9001",
                       "initialState": "paused", "advisorDefinitionRef": definition}})
    if opened["status"] != "succeeded":
        raise AssertionError("owner did not create an isolated source organization")
    def fund(scope, amount):
        return owner_command(origin, owner, http, {"op":"control.fund", "requestId":request_id(), "scope":scope,
                    "expected":branch_expected(read,scope), "authorizationRef":definition, "amount":amount,
                    "tariff":{"inputTokenMinorUnits":1,"outputTokenMinorUnits":4}})
    model="t3."+hashlib.sha256(canonical(["opencode",witness.selection])).hexdigest()
    scope, _ = prepare_provider_fork(opened, model, read, write, fund)
    # The new fork has a whole-branch pause. Complete one ordinary, harmless native
    # order to release that exact fence before the owner records the Git tree.
    public_rpc(args,origin,bootstrap,"projects.mutate",{"type":"project.update","commandId":request_id(),
               "projectId":project,"defaultModelSelection":{"instanceId":"opencode","model":witness.selection}})
    draft=write("workOrder.create",scope,{"title":"Check the standalone recording installation",
            "description":witness.prompt,"priority":"normal","parentWorkOrderId":None,"assigneeId":None,
            "criteria":{"kind":"draft","draft":{"items":[{"id":"ready","description":"Respond to the local recorder",
            "verification":{"kind":"test","instruction":"Return the deterministic fixture response"},"required":True}]}}})
    if draft["status"]!="succeeded":
        raise AssertionError("source fixture could not create its first native order")
    order=draft["resultRef"]["id"]
    calls=[]
    def record(request,ordinal):
        calls.append(ordinal)
        return witness.response
    witness.routes[order]=record
    try:
        resume=write("scope.resume",scope,{"reason":"Release the initial whole-branch pause for the single calibration order"})
        if resume["status"]!="accepted":
            raise AssertionError("initial fixture whole-branch release was not admitted")
        observed=observe_settlement(database,order,resume["operationId"],time.monotonic()+120)
        if len(calls)!=1 or observed["run_status"]!="completed":
            raise AssertionError("initial native calibration did not settle once")
    finally:
        witness.routes.pop(order,None)
    return scope, {"workOrderId": order, "activation": resume["operationId"]}


def seed(args, origin, bootstrap, session_id, mcp, state, specs, scope):
    owner, http = session(origin, bootstrap)
    by_op = {op["operation"]: op for op in specs}
    needed = ["organization.get", "branches.list", "operation.get", "checkpoint.create", "state.export", "scope.pause"]
    policy = rendezvous.status(origin, owner, http, scope)["policyRevision"]
    change_grant(origin, owner, http, session_id, scope, policy, "control.grant",
                 sorted({by_op[op]["neededPermission"] for op in needed}))
    proof = git_asset(state / "artifacts.git")
    prefix = {"op": "view", "branch": scope["branchId"]}
    before = owner_command(origin, owner, http, prefix)
    record = {"key": "clean-transfer-record", "kind": "decision", "state": "recorded",
              "parent": None, "links": [], "refs": [{"kind": "workspace-tree", "oid": proof["tree"]}]}
    command = {"op": "put", "branch": scope["branchId"], "expected": before["at"],
               "request": request_id(), "entity": record}
    ack = owner_command(origin, owner, http, command)
    after = owner_command(origin, owner, http, prefix)
    observed = [item for item in after["entities"] if item.get("key") == record["key"]]
    require(len(observed) == 1 and observed[0]["refs"] == record["refs"] and
            after["at"] == before["at"] + 1 and ack["id"] == observed[0]["id"],
            "the owner's acknowledged Git record was not replayed")
    names = {op["operation"]: op["mcpName"] for op in specs}
    read = mcp_reader(mcp, names)
    paused = mcp.call(names["scope.pause"], {"scope": scope, "requestId": request_id(),
                     "expected": branch_expected(read, scope), "args": {"reason": "Seal the owner's Git record for a cold handover"}})
    require(paused["status"] == "succeeded", "whole source did not pause before its checkpoint")
    return scope, {**proof, "recordOrigin": observed[0]["origin"],
                   "beforeRevision": before["at"], "afterRevision": after["at"], "receipt": ack}


def donor(args, service, specs):
    origin, bootstrap, session_id, mcp, database, restart, standard_turn, _, witness = service
    state = database.parents[2]
    names = {op["operation"]: op["mcpName"] for op in specs}
    read = mcp_reader(mcp, names)
    standard = standard_turn()
    with rendezvous.use_owner_rpc_channel(args, origin, bootstrap):
        source, calibration = source_organization(args, origin, bootstrap, database, witness, standard["nativeProject"])
        scope, asset = seed(args, origin, bootstrap, session_id, mcp, state, specs, source)
    before = counts(database, witness)
    args.verified.append({"phase": "clean-donor-admissions-at-cut", "observed": before})
    wires = before["wireRequests"]
    require(before["allArrivals"] == [{"ordinal": i, "bodySha256": d} for i, d in enumerate(wires, 1)]
            and len(wires) == 2 and before["wireRequests"][0] == standard["requestSha256"]
            and len(before["managedRequests"]) == before["walletCharges"] == 1,
            "source calibration did not produce one ordinary and one managed physical request")
    managed = before["managedRequests"][0]
    require(managed["bodySha256"] == before["wireRequests"][1] and managed["settlement"] == [17, 5]
            and all(managed[k] == v for k, v in calibration.items())
            and [entry["action"] for entry in before["walletHistory"] if entry["attemptId"] == managed["attemptId"]] == ["reserve", "settle"],
            "managed source calibration was not settled for the observed physical body")
    portable_args = copy.copy(args)
    portable_args.rendezvous = None
    export_restart = None

    def restart_after_export():
        nonlocal export_restart
        require(export_restart is None, "more than one source restart at the export boundary")
        export_restart = restart()
        return export_restart

    pins = create_export(portable_args, origin, mcp, state, scope, names.__getitem__, read,
                         restart_after_export, bootstrap)
    require(export_restart is not None, "source export did not trigger a restart")
    packaged = json.loads((args.transport_out / "portable.json").read_bytes())
    objects = {o["oid"]: o["type"] for o in packaged["objects"]}
    require(objects.get(asset["blob"]) == "blob" and objects.get(asset["tree"]) == "tree",
            "the signed export omitted the source Git bytes")
    fresh = Mcp(origin, mcp.token)
    fresh.initialize()
    fresh_read = mcp_reader(fresh, names)
    owner, http = session(origin, bootstrap)
    pre_retire = rendezvous.status(origin, owner, http, scope)
    sealed = rendezvous.retire(origin, owner, http, scope, branch_expected(fresh_read, scope),
                               pins["bundleSha256"], args.rendezvous)
    signal = {**pins, "sealDigest": sealed["sealDigest"], "native": sealed}
    rendezvous.signal(args.rendezvous, "source.json", signal)
    result = rendezvous.await_signal(args.rendezvous, "activated.json")
    require(result["activated"]["authority"] == sealed["target"]["authority"] and
            result["activated"]["sealDigest"] == sealed["sealDigest"], "another receiver returned an activation")
    restarted = restart()
    owner, http = session(origin, bootstrap)
    retired = rendezvous.assert_retired(origin, owner, http, scope, sealed)
    fresh = Mcp(origin, mcp.token)
    fresh.initialize()
    denied = retired_mcp_denial(fresh, names["organization.get"], scope)
    expect = {"branchRevision": retired["branchRevision"], "policyRevision": retired["policyRevision"],
              "activationGeneration": retired["generation"]}
    denied_resume = retired_resume_denial(args, origin, bootstrap, scope, expect)
    final_counts = counts(database, witness)
    args.verified.append({"phase": "clean-donor-admissions-after-retirement", "observed": final_counts})
    require(before == final_counts,
            "source recovery acquired inference after the measured frozen cut")
    return {"scope": scope, "sourcePin": signal, "gitAsset": asset, "preRetireStatus": pre_retire, "postRestartStatus": retired,
            "exportRestart": export_restart, "restart": restarted, "oldSession": denied, "staleResume": denied_resume, "admissions": {"ordinaryRequest": standard["requestSha256"], "calibration": calibration, "atCut": before, "afterRetirement": final_counts}}


def recipient(args, service, specs):
    origin, bootstrap, session_id, mcp, database, _, _, _, witness = service
    before = counts(database, witness)
    owner, http = session(origin, bootstrap)
    reservation = rendezvous.reserve(origin, owner, http)
    rendezvous.signal(args.rendezvous, "target.json", {"target": reservation})
    pins = rendezvous.await_signal(args.rendezvous, "source.json")
    manifest, here = verify_transport(args.transport_in, pins["manifestSha256"], pins["signerSha256"], args, origin)
    native = pins["native"]
    require(native["target"] == reservation and native["seal"]["manifestDigest"] == "sha256:" + manifest["bundleSha256"]
            and native["seal"]["checkpointDigest"] == manifest["checkpoint"]["digest"], "seal is unrelated to target or export")
    state = database.parents[2]
    target, receipt, entities, owner, http, read, _ = restore(
        args, origin, bootstrap, session_id, mcp, state, specs, args.transport_in, manifest)
    initial = rendezvous.status(origin, owner, http, target)
    require(initial["phase"] == "restore-awaiting-cutover", "receiver became active before the owner's decision")
    activated = rendezvous.activate(origin, owner, http, target, branch_expected(read, target), native, pins["sealDigest"])
    after = rendezvous.status(origin, owner, http, target)
    rows = read("branches.list", target)["data"]["items"]
    branch, = [item for item in rows if item["id"] == target["branchId"]]
    require(branch["executionState"] == "paused" and branch["activationGeneration"] == after["generation"],
            "the activated owner branch is not paused at the observed generation")
    final_counts = counts(database, witness)
    require(after["phase"] == "receiver-authorized" and final_counts == before == clean_receiver(), "receiver activation admitted execution")
    graph = next(row for row in args.verified if row.get("phase") == "restored-native-semantic-graph")
    faults = next(row for row in args.verified if row.get("phase") == "incomplete-closure-refused")
    portable = json.loads((args.transport_in / "portable.json").read_bytes())
    records = [row for row in portable["snapshot"]["entities"] if row["key"] == "clean-transfer-record"]
    require(len(records) == 1, "wrong received owner history")
    tree, = [ref["oid"] for ref in records[0]["refs"] if ref["kind"] == "workspace-tree"]
    content = subprocess.check_output(["git", "-C", str(state / "artifacts.git"), "show", tree + ":report.txt"])
    require(content == PAYLOAD, "owner's Git content was lost on the recipient")
    out = {"scope": target, "producer": manifest["producer"], "receiver": here, "native": native,
           "activated": activated, "beforeActivation": initial, "afterActivation": after, "postActivationBranch": branch, "admissions": {"beforeRestore": before, "afterActivation": final_counts},
           "gitTree": tree, "payloadSha256": hashlib.sha256(content).hexdigest(), "manifestSha256": pins["manifestSha256"],
           "bundleSha256": manifest["bundleSha256"], "restoreReceipt": receipt, "restoredGraph": graph,
           "closureFaults": faults["faults"], "entityCount": len(entities)}
    rendezvous.signal(args.rendezvous, "activated.json", out)
    return out


def run(args):
    require(bool(args.rendezvous) and bool(args.transport_out) != bool(args.transport_in) and
            digest(args.archive) == args.runtime_sha256, "wrong release or transfer assignment")
    specs = json.loads(args.catalog.read_bytes())
    specs = specs if isinstance(specs, list) else specs["operations"]
    require(len(specs) == 36, "wrong source catalog")
    role = "donor" if args.transport_out else "receiver"
    with launch(args.kit, args.generation, True, managed_office_code_mode=(role == "donor")) as service:
        origin, secret, _, mcp, *_ = service
        mcp.initialize()
        if role == "donor":
            observation = donor(args, service, specs)
        else:
            with rendezvous.use_owner_rpc_channel(args, origin, secret):
                observation = recipient(args, service, specs)
        return {"format": "sobol.installed-clean-transfer.v1", "role": role, "runtimeSha256": args.runtime_sha256,
                "generation": args.generation, "seed": 9001, "machine": machine(origin), "result": "complete",
                "observation": observation}
