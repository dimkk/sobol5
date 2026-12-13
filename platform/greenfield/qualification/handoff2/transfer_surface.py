"""Bind the selected donor/receiver surface to the actual native installation."""
import contextlib
import hashlib
import os
import sqlite3

from handoff_host import canonical


def connect(args, origin, bootstrap, state, mcp, session_id, specs, *, role):
    variant = os.environ.get("SOBOL_E2E03_SURFACE", "")
    if not variant:
        return None
    from scenario_surface import ScenarioSurface
    from handoff_host import branch_expected
    from office_mcp_scenario import change_grant, administrative_token
    from native_mcp import NoRedirect
    import rendezvous
    import urllib.request

    args.scenario_variant = variant
    database = state / "t3/userdata/statev2.sqlite"
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    def owner_call(kind, operation, payload):
        return rendezvous.owner_rpc(args, origin, bootstrap, kind, operation, payload)
    def owner_read(op, scope):
        return owner_call("Query", op, {"scope":scope, "args":{}, "readPoint":{"mode":"live"}})
    def grant(scope, permissions):
        principal = "session:" + hashlib.sha256(canonical(session_id)).hexdigest()
        with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            present = {r[0] for r in db.execute(
                "SELECT permission FROM sobol_control_grants WHERE principal=? AND branch=? AND root IN ('',?) AND epoch=0",
                (principal, scope["branchId"], scope["rootId"] or ""))}
        # Recovering a refusal must use the same issuing identity.
        lookup = next(row["neededPermission"] for row in specs if row["operation"] == "operation.get")
        missing = sorted((set(permissions) | {lookup}) - present)
        if missing:
            owner = administrative_token(origin, bootstrap, http)
            change_grant(origin, owner, http, session_id, scope, branch_expected(owner_read, scope)["policyRevision"],
                         "control.grant", missing)
    surface = ScenarioSurface(args, origin, bootstrap, database, mcp, specs, owner_call,
                              grant_mcp=grant, scenario_id="E2E-03", role=role)
    def approve_effect(input):
        from office_mcp_scenario import owner_command
        if role!="receiver" or variant!="mcp":
            raise AssertionError("Only the receiving MCP session can deliver this decision")
        owner=administrative_token(origin,bootstrap,http)
        permit=owner_command(origin,owner,http,{"op":"control.approveEffectDecision",
            "targetSessionId":session_id,"input":input})
        principal="session:"+hashlib.sha256(canonical(session_id)).hexdigest()
        digest="sha256:"+hashlib.sha256(canonical({"schemaVersion":"sobol.office-mcp.v1",
            "operation":"decision.record",**input})).hexdigest()
        if (permit["request"]!=input["requestId"] or permit["recipient"]!=principal or
                permit["digest"]!=digest or permit["revoked"] or not permit["live"] or permit["operation"]):
            raise AssertionError("Owner did not countersign this exact witnessed reconciliation")
        return principal,digest
    surface.approve_effect=approve_effect
    return surface


def receipt_query(surface, query, *, reconnected=None):
    """Read the original receipt as its own principal, including after restart."""
    if surface.variant == "mcp":
        return (reconnected or surface.mcp).call(surface.catalog["operation.get"]["mcpName"], query)
    return surface.owner_call("Query", "operation.get", query)


def product_command(surface, step, operation, scope, arguments, expected, default, *, expected_error=None):
    # The paused receiver cannot receive a branch grant. Only this signed
    # decision is approved, and it still traverses the exact real variant.
    settlement=(surface and surface.variant=="mcp" and step=="S18" and operation=="decision.record"
                and surface.scenario_id=="E2E-03")
    if surface and not settlement:
        surface.prepare(step, operation, scope)
    from office_mcp_scenario import request_id
    payload = {"requestId":request_id(), "scope":scope, "expected":expected(), "args":arguments}
    if surface:
        if settlement:
            surface._step(step,operation)
            principal,digest=surface.approve_effect(payload)
        result = surface.invoke(step, operation, payload, expected_error=expected_error)
        if settlement and (result.get("requestId")!=payload["requestId"] or result.get("intentDigest")!=digest
                           or result["audit"]["channel"]!="mcp" or result["audit"]["actorRef"]!=principal):
            raise AssertionError("Receiver did not deliver the approved decision as the bound MCP client")
        observed = surface.observations[-1]
        actual_id = result.get("requestId") or (observed.get("physical") or {}).get("uiRequestId") or payload["requestId"]
        # Persist the observed public envelope and result bytes in the receiver
        # receipt even when a later step fails, never pairing/owner credentials.
        observed["input"] = {**payload, "requestId":actual_id}
        observed["response"] = result
        return result, observed["input"]
    return default(payload), payload


def physical_workspace_tree(path, algorithm):
    """Hash the stopped worker's files using Git's tree format without changing its index or repository."""
    if algorithm not in ("sha1", "sha256"):
        raise AssertionError("unsupported installed Git object format")
    import stat
    def digest(kind, data):
        return hashlib.new(algorithm, kind+b" "+str(len(data)).encode()+b"\0"+data).digest()

    def directory(folder):
        entries = []
        for child in folder.iterdir():
            name = os.fsencode(child.name)
            if name == b".git":
                continue
            bits = child.lstat().st_mode
            if stat.S_ISDIR(bits):
                sort_key, mode, oid = name+b"/", b"40000", directory(child)
            elif stat.S_ISLNK(bits):
                sort_key, mode, oid = name, b"120000", digest(b"blob",os.fsencode(os.readlink(child)))
            elif stat.S_ISREG(bits):
                sort_key, mode = name, b"100755" if bits & 0o111 else b"100644"
                oid = digest(b"blob",child.read_bytes())
            else:
                raise AssertionError("unsupported entry in stopped work order")
            entries.append((sort_key,mode+b" "+name+b"\0"+oid))
        return digest(b"tree",b"".join(entry for _,entry in sorted(entries)))
    return directory(path).hex()


def admission_snapshot(state, branch):
    """Observable physical admission IDs and outstanding work for the paused source branch."""
    db_path = state / "t3/userdata/statev2.sqlite"
    with contextlib.closing(sqlite3.connect(db_path.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("BEGIN")
        rows = db.execute("""SELECT j.thread,j.attempt,j.settled FROM sobol_control_native_orders j
                JOIN sobol_control_activations a ON j.activation=a.id WHERE a.branch=? AND j.attempt IS NOT NULL
                ORDER BY j.thread,j.attempt""",(branch,)).fetchall()
        charges = db.execute("SELECT attempt, settlement FROM sobol_control_charges WHERE branch=? ORDER BY attempt",(branch,)).fetchall()
    return {"nativeAttempts":[[thread,attempt] for thread,attempt,_ in rows],
            "admittedCharges":[attempt for attempt,_ in charges],"runningThreads":[thread for thread,_,settled in rows if not settled],
            "openReservations":[attempt for attempt,settlement in charges if settlement is None]}


def stopped_effect_workspace(state, order, thread):
    import subprocess
    with contextlib.closing(sqlite3.connect((state/"t3/userdata/statev2.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        rows = db.execute("""SELECT workspace_key,sealed_tree FROM sobol_control_native_orders
                          WHERE order_id=? AND thread=? AND settled=1""",(order,thread)).fetchall()
    if len(rows) != 1 or not rows[0][1]:
        raise AssertionError("terminal effect worker has no single sealed workspace")
    key, sealed = rows[0]
    form = subprocess.check_output(["git","--git-dir",state/"artifacts.git","rev-parse","--show-object-format"],text=True).strip()
    observed = physical_workspace_tree(state/"work-orders"/thread,form)
    if observed != sealed:
        raise AssertionError("Git tree at the stopped worker differs from its native seal")
    return {"workspaceKey":key,"nativeSeal":sealed,"observedTree":observed,"objectFormat":form}


def observe_control(surface, step, operation, evidence):
    if surface:
        surface.args.verified.append({"phase":"frozen-harness-step","scenarioId":"E2E-03","stepId":step,
                "operation":operation,"surface":surface.variant,"worldSha256":surface.world_digest,"role":surface.world["role"],
                "evidenceSha256":hashlib.sha256(canonical(evidence)).hexdigest(),"evidence":evidence})
