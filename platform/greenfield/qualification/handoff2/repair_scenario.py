"""Material observations of a fresh, installed E2E-01 world."""
import base64
from copy import copy
import time
from collections import Counter
from contextlib import closing, ExitStack
import hashlib
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import urllib.parse
import urllib.request

from handoff_host import canonical


def sha(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def retain_bytes(args,raw,extension,oid):
    sha256=hashlib.sha256(raw).hexdigest()
    allowed={"png","mjs","py","json"}
    if extension not in allowed: raise ValueError("unknown public repair evidence type")
    if oid:
        kind="sha1" if len(oid)==40 else "sha256"
        check=hashlib.new(kind,b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()
        if check!=oid: raise AssertionError("public evidence does not match its exact Git blob")
    folder=args.output.with_name("repair-artifacts")
    folder.mkdir(exist_ok=True)
    name=sha256+"."+extension
    target=folder/name
    try:
        with target.open("xb") as dst: dst.write(raw)
    except FileExistsError:
        if target.is_symlink() or not target.is_file(): raise ValueError("unsafe public repair evidence path")
    if target.read_bytes()!=raw: raise AssertionError("independent repair evidence readback differs")
    return {"path":"repair-artifacts/"+name,"sha256":sha256,"gitOid":oid,"size":len(raw)}


def initial(args, installation):
    receipt = Path(installation["originalReceiptPath"])
    if receipt.is_absolute() or receipt.name != str(receipt):
        raise ValueError("unexpected installation receipt path")
    receipt = args.output.with_name(receipt.name)
    original=receipt.read_bytes()
    primary=json.loads(original)
    expected={k:v for k,v in installation.items() if k not in {"originalReceiptPath","originalReceiptSha256"}}
    if primary!=expected or primary.get("format")!="sobol.h2.clean-install.v1":
        raise AssertionError("signed lifecycle input differs from its clean-install bytes")
    fields = ("installationSha256", "bootSha256", "runtimeSha256", "generationSha256")
    counts = installation["initialCounts"]
    if (installation["databaseAbsentBeforeInstall"] is not True or set(counts) !=
            {"branches","grants","commits","nativeOrders","activations","charges","modelAttempts","providerRequests"}
            or any(type(v) is not int or v!=0 for v in counts.values())
            or any(len(bytes.fromhex(installation[k]))!=32 for k in fields)
            or hashlib.sha256(original).hexdigest()!=installation["originalReceiptSha256"]):
        raise AssertionError("installed clean-world receipt did not describe an unused native installation")
    args.verified.append({"phase":"E2E-01.S01", **installation})


def authenticate(args, origin, bootstrap, owner, http, mcp, session_id, specs, database):
    """Obtain a genuine grant on the selected channel while the organization table is empty."""
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        row=db.execute("SELECT policy FROM sobol_control_authority WHERE singleton=1").fetchone()
        if not row or db.execute("SELECT count(*) FROM sobol_control_branches").fetchone()[0]:
            raise AssertionError("pre-organization authentication requires an empty native graph")
        policy=row[0]
    presented="session:"+sha(session_id)
    if args.scenario_variant=="office":
        script=Path(__file__).with_name("repair_auth.mjs")
        run=subprocess.run([args.kit/"generation/bin/node",script,args.playwright_root,args.chromium],
            input=json.dumps({"origin":origin,"bootstrap":bootstrap}),text=True,capture_output=True,timeout=55)
        if run.returncode:
            raise AssertionError("fresh browser did not complete the native owner login and show organization creation")
        grant=json.loads(run.stdout)
        if grant["path"]!="/office" or grant["screen"]!="Создать организацию":
            raise AssertionError("Office owner was not at the pre-organization portal")
    elif args.scenario_variant=="api":
        req=urllib.request.Request(origin+"/api/auth/session",headers={"authorization":"Bearer "+owner.value})
        with http.open(req,timeout=20) as response:
            result=json.load(response)
        if result.get("authenticated") is not True:
            raise AssertionError("administrative API session was not authenticated")
        grant={k:result.get(k) for k in ("sessionId","scopes","permissions","sessionMethod")}
    elif args.scenario_variant=="mcp":
        if not mcp.protocol:
            mcp.initialize()
        catalog=mcp.catalog()
        if not all(row["mcpName"] in catalog for row in specs):
            raise AssertionError("new MCP client could not enumerate the canonical tool catalog")
        with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
            client=db.execute("SELECT subject,scopes FROM auth_sessions WHERE session_id=? AND revoked_at IS NULL AND julianday(expires_at)>julianday('now')",(session_id,)).fetchone()
        if not client or client[0]!="mcp-client":
            raise AssertionError("MCP credential is not a live native client")
        grant={"actorRef":presented,"scopes":json.loads(client[1]),"protocol":mcp.protocol,
               "catalogSha256":sha(sorted(catalog)),"tools":len(catalog)}
    else:
        raise ValueError("unknown fresh owner channel")
    if args.scenario_variant!="mcp":
        if "access:write" not in (grant.get("scopes") or []) or not grant.get("sessionId"):
            raise AssertionError("missing actual writable installation-owner session")
        grant["actorRef"]="installation-owner"
        grant["transportSessionSha256"]=sha(grant.pop("sessionId"))
    return policy,grant


def read_advisor_definition(args, database, fixture):
    raw = Path(__file__).with_name("advisor-definition.signed.json").read_bytes()
    original = Path(__file__).with_name("organization.fixture.v1.json").read_bytes()
    expected = {
        "schema": "sobol.advisor-definition.v1", "role": "advisor",
        "authorityProfile": fixture["authorityProfiles"]["advisor"],
        "node": next(n for n in fixture["organization"]["nodes"] if n["alias"] == "advisor"),
        "source": {"fixtureId": fixture["fixtureId"], "schemaVersion": fixture["schemaVersion"],
                   "seed": fixture["seed"]["default"], "fixtureSha256": hashlib.sha256(original).hexdigest()},
    }
    if json.loads(raw)["body"] != expected:
        raise AssertionError("signed advisor differs from the frozen role, seed or authority profile")
    signer = subprocess.check_output([args.kit/"generation/bin/node", Path(__file__).with_name("check_advisor_definition.mjs")],
                                     input=raw).decode()
    oid = subprocess.check_output(["git", "--git-dir", database.parents[2]/"artifacts.git", "hash-object", "--stdin"],
                                  input=raw).decode().strip()
    ref = {"id":"sobol.definition.git."+oid, "digest":"sha256:"+hashlib.sha256(raw).hexdigest()}
    return raw, ref, signer


def import_definition(args, origin, owner, http, database, definition):
    from office_mcp_scenario import owner_command
    raw, ref, signer = definition
    command = {"op":"control.importAssets", "files":[{"path":"advisor-definition.json", "executable":False,
               "contentBase64":base64.b64encode(raw).decode()}]}
    receipt = owner_command(origin, owner, http, command)
    [item] = receipt["inputs"]
    store = database.parents[2]/"artifacts.git"
    if (receipt["schemaVersion"] != "sobol.installation.assets.v1" or item["path"] != "advisor-definition.json" or
        ref != {"id":"sobol.definition.git."+item["oid"], "digest":item["digest"]} or item["size"] != len(raw) or
        subprocess.check_output(["git", "--git-dir", store, "show", "refs/sobol/assets/"+receipt["tree"]+":"+item["path"]]) != raw or
        owner_command(origin, owner, http, command) != receipt):
        raise AssertionError("installation failed to retain the signed advisor definition")
    return {"ref":ref,"signerSha256":signer,"tree":receipt["tree"],"blob":retain_bytes(args,raw,"json",item["oid"])}


def graph_counts(database):
    tables = ("sobol_org_branches", "sobol_org_events", "sobol_control_branches", "sobol_control_commits",
              "sobol_control_grants", "sobol_control_native_orders", "sobol_control_activations")
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        return {name:db.execute("SELECT count(*) FROM "+name).fetchone()[0] for name in tables}


def check_advisor_creation(database, created, definition):
    scope = created["resultRef"]["scope"]
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)) as db:
        creator, advisor = db.execute("SELECT creator,advisor FROM sobol_control_branches WHERE branch=? AND org=?",
                                     (scope["branchId"], scope["organizationId"])).fetchone()
        [row] = db.execute("""SELECT v.body FROM sobol_org_events e JOIN sobol_org_versions v ON v.digest=e.value
                WHERE e.branch=? AND e.subject=? AND e.kind='put' AND e.rev<=? ORDER BY e.rev""",
                (scope["branchId"], advisor, created["branchRevision"])).fetchall()
        grants = db.execute("SELECT count(*) FROM sobol_control_grants WHERE branch=?", (scope["branchId"],)).fetchone()[0]
    value = json.loads(row[0])
    metadata = json.loads(value["text"])["officeV1"]
    if (created["phase"] != "paused" or creator != "installation-owner" or grants or
        value["key"] != advisor or value["parent"] != scope["organizationId"] or metadata.get("role") != "advisor" or
        metadata.get("definitionRef") != definition["ref"] or
        {"kind":"advisor-definition","oid":definition["blob"]["gitOid"]} not in value["refs"]):
        raise AssertionError("bootstrap did not retain the owner-authorized advisor in the paused organization")
    return {"advisorKey":advisor, "actualCreator":creator, "definitionRef":metadata["definitionRef"],
            "retainedBlob":definition["blob"], "signerSha256":definition["signerSha256"], "grantsAtBootstrap":grants}


def catalog_model(providers, profile):
    instance = profile["instanceId"]
    selection = profile["selection"]
    matches = [p for p in providers if p["instanceId"] == instance]
    if len(matches) != 1:
        return {"registered":False, "matchingInstances":len(matches), "eligible":False}
    provider = matches[0]
    models = [m for m in provider["models"] if m["slug"] == selection]
    offline = {p["name"] for p in provider.get("subProviders", []) if p.get("unavailableReason")}
    requires_update = any(m["slug"] == selection for m in provider.get("updateRequiredModels", []))
    auth_status = provider["auth"]["status"]
    eligible = (provider["enabled"] and provider["installed"] and provider["status"] == "ready"
                and provider.get("availability") != "unavailable" and auth_status != "unauthenticated"
                and not provider.get("modelsRetained", False) and len(models) == 1
                and models[0].get("subProvider") not in offline and not requires_update)
    return {"registered":True, "matchingInstances":1, "enabled":provider["enabled"],
            "installed":provider["installed"], "status":provider["status"], "authStatus":auth_status,
            "availability":provider.get("availability"), "modelsRetained":provider.get("modelsRetained",False),
            "exactModelCount":len(models), "requiresUpdate":requires_update, "eligible":eligible}


def refresh_fixture_models(args, origin, bootstrap, profiles, observations):
    from rendezvous import public_rpc
    before = public_rpc(args, origin, bootstrap, "server.getConfig", {})["providers"]
    for profile in profiles:
        observations.append({"instanceId":profile["instanceId"], "selection":profile["selection"],
                             "before":catalog_model(before, profile)})
    for profile, row in zip(profiles, observations, strict=True):
        request = {"instanceId":profile["instanceId"], "refreshModels":True}
        row["request"] = request
        response = public_rpc(args, origin, bootstrap, "server.refreshProviders", request)
        row["reply"] = catalog_model(response["providers"], profile)
    after = public_rpc(args, origin, bootstrap, "server.getConfig", {})["providers"]
    for profile, row in zip(profiles, observations, strict=True):
        row["after"] = catalog_model(after, profile)
    if not all(row["reply"]["eligible"] and row["after"]["eligible"] for row in observations):
        raise AssertionError("stock provider refresh did not expose both exact fixture models")


def start_and_import(args, origin, bootstrap, owner, http, database, provider_start, files, definition):
    from office_mcp_scenario import owner_command
    profiles=provider_start()
    if len(profiles)!=2 or len({p["port"] for p in profiles})!=2 or len({p["instanceId"] for p in profiles})!=2:
        raise AssertionError("two independent fixture routes on distinct ports and instances are required")
    for p in profiles:
        url=urllib.parse.urlsplit(p["baseUrl"])
        if (url.scheme!="http" or url.hostname!="127.0.0.1" or url.port!=p["port"] or url.username or url.password
                or not all(isinstance(p.get(k),str) and p[k] for k in ("providerId","model","instanceId","selection"))):
            raise ValueError("invalid deterministic provider descriptor")
        with socket.create_connection((url.hostname,url.port),timeout=4) as peer:
            if peer.getpeername()[1]!=p["port"]: raise AssertionError("provider listener port differs")
    observations = []
    args.verified.append({"phase":"E2E-01.S03","profiles":profiles,"fixtureScriptVersion":"1",
                          "nativeCatalogRefresh":observations})
    refresh_fixture_models(args, origin, bootstrap, profiles, observations)
    command={"op":"control.importAssets","files":[{"path":name,"contentBase64":base64.b64encode(body).decode(),
        "executable":False} for name,body in files.items()]}
    before=graph_counts(database)
    receipt=owner_command(origin,owner,http,command)
    advisor=import_definition(args,origin,owner,http,database,definition)
    after=graph_counts(database)
    if any(before.values()) or after!=before or receipt["schemaVersion"]!="sobol.installation.assets.v1" or len(receipt["inputs"])!=len(files):
        raise AssertionError("pre-organization content import changed the native graph or lost an asset")
    store=database.parents[2]/"artifacts.git"
    def git(*argv):
        return subprocess.check_output(["git","--git-dir",store,*argv])
    tree=receipt["tree"]
    if git("rev-parse","refs/sobol/assets/"+tree).decode().strip()!=tree or owner_command(origin,owner,http,command)!=receipt:
        raise AssertionError("installation import did not retain an idempotent content-addressed tree")
    public_assets={}
    for item in receipt["inputs"]:
        body=files[item["path"]]
        if (git("cat-file","blob",item["oid"])!=body or git("show",tree+":"+item["path"])!=body
                or item["digest"]!="sha256:"+hashlib.sha256(body).hexdigest() or item["size"]!=len(body)):
            raise AssertionError("imported asset reference did not read back the actual frozen bytes")
        public_assets[item["path"]]=retain_bytes(args,body,Path(item["path"]).suffix[1:],item["oid"])
    receipt={**receipt,"retained":public_assets,"advisorDefinition":advisor}
    args.verified.append({"phase":"E2E-01.S04","assets":receipt,"graphBefore":before,"graphAfter":after})
    return profiles,receipt


def activation_binding(database,order,activation,deadline):
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        while time.monotonic()<deadline:
            job=db.execute("""SELECT j.thread,j.run,j.attempt,j.provider_session,j.native_session,j.provider_thread,
                j.order_id,j.activation,a.generation+1 AS generation,j.instance,j.model,
                r.status AS runStatus,t.status AS attemptStatus
                FROM sobol_control_native_orders j JOIN sobol_control_activations a ON j.activation=a.id
                JOIN sobol_control_native_grants n ON n.thread=j.thread AND n.turn_attempt=j.attempt
                JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
                JOIN orchestration_v2_projection_run_attempts t ON t.run_id=j.run AND t.attempt_id=j.attempt
                WHERE j.order_id=? AND j.activation=?""",(order,activation)).fetchall()
            if len(job)>1: raise AssertionError("one activation issued multiple native builder bindings")
            if job and all(job[0][k] for k in ("run","attempt","provider_session","native_session","thread","provider_thread")):
                if job[0]["runStatus"] in ("failed","cancelled") or job[0]["attemptStatus"] in ("failed","cancelled"):
                    raise AssertionError("scoped T3 work failed before a fresh bound activation was observed")
                return dict(job[0])
            time.sleep(.1)
    raise TimeoutError("the actual bound T3 producer did not appear after S10")


def root_budget(database,scope,opening):
    from signed_scenario import instance_key
    key=instance_key(opening["budgetId"])
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        row=db.execute("""SELECT v.body FROM sobol_org_events e JOIN sobol_org_versions v ON e.value=v.digest
            WHERE e.branch=? AND e.subject=? AND e.kind='put' ORDER BY e.rev DESC LIMIT 1""",(scope["branchId"],key)).fetchone()
        count=db.execute("SELECT COUNT(*) FROM sobol_control_opening WHERE branch=?",(scope["branchId"],)).fetchone()[0]
    if not row or count!=1: raise AssertionError("scoped setup did not retain precisely one opening")
    wallet=json.loads(json.loads(row[0])["text"])["officeBudget"]
    if wallet["key"]!=key or wallet["branch"]!=scope["branchId"] or wallet["source"] is not None:
        raise AssertionError("seed did not return the installation's original root wallet")
    return {"id":opening["budgetId"],"availableRevision":wallet["revision"],"opening":opening,"current":wallet}


def seed_organization_through_s10(args,origin,bootstrap,session_id,mcp,specs,database,standard,witness,*,installation,providers,seed=8017):
    """Real E2E-02 setup in its own fresh world. It retains the active scoped producer."""
    from execution_scenario import exercise
    from repair_worker_witness import forbidden_marker
    nested=copy(args)
    nested.verified=[]
    nested.scenario_id="E2E-01"
    try:
        initial(nested,installation)
        with ExitStack() as stack:
            fresh={"providers":providers,"arm":lambda:stack.enter_context(forbidden_marker(args.output)),
                   "seed":seed,"throughS10":True}
            result=exercise(nested,origin,bootstrap,session_id,mcp,specs,database,standard,witness,None,fresh=fresh)
    finally:
        args.verified.append({"phase":"experiment-nested-organization-seed","recipe":"E2E-01-through-S10","seed":seed,"steps":nested.verified})
    return {**result,"steps":nested.verified}


def exercise_fresh(args,origin,bootstrap,session_id,mcp,specs,database,standard,witness,*,installation,providers):
    from execution_scenario import exercise
    from repair_worker_witness import forbidden_marker
    initial(args,installation)
    if not args.rendezvous:
        raise ValueError("separate external independent reviewers are required")
    with ExitStack() as stack:
        fresh={"providers":providers,"arm":lambda:stack.enter_context(forbidden_marker(args.output))}
        result=exercise(args,origin,bootstrap,session_id,mcp,specs,database,standard,witness,None,fresh=fresh)
    world=next(v for v in args.verified if v.get("schema")=="sobol.h2.scenario-variant-world.v1" and v.get("scenarioId")=="E2E-01")
    terminal=next(v for v in args.verified if v.get("phase")=="E2E-01.S20")
    observation={"organization":terminal,"surfaceReceipts":fresh["surface"].observations,
        "awards":result["signedRepair"],"physical":[v for v in args.verified if v.get("phase") in (
            "installed-native-wallet-summary","E2E-01.S11","E2E-01.S16")],
        "worker":next(v["worker"] for v in args.verified if v.get("phase")=="E2E-01.S16"),
        "assets":fresh["assets"],"aliases":fresh["aliases"],"providers":fresh["profiles"],
        "effectiveOwnerGrant":fresh["grant"],"escrow":result["keeperDelegation"]}
    # Read every accepted model reservation in this fresh installation, including
    # keepers and both reviewers. Each authority must resolve to a supplied inert route.
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        attempts=[dict(v) for v in db.execute("""SELECT p.attempt,p.turn_attempt,p.work_order_id,p.session_id,p.generation,
            p.model,p.endpoint,p.kind,p.body_digest,w.account,w.hold,w.settlement,price.model_id,price.input_rate,price.output_rate,
            h.rev AS reservedRev,h.amount AS reservedAmount,z.rev AS settledRev,z.amount AS settledAmount
            FROM sobol_control_native_physical p
            LEFT JOIN sobol_control_charges w ON w.attempt=p.attempt
            LEFT JOIN sobol_control_native_prices price ON price.attempt=p.attempt
            LEFT JOIN sobol_control_charge_evidence h ON h.attempt=p.attempt AND h.account=w.account AND h.branch=w.branch AND h.action='reserve'
            LEFT JOIN sobol_control_charge_evidence z ON z.attempt=p.attempt AND z.account=w.account AND z.branch=w.branch AND z.action='settle'
            ORDER BY p.rowid""")]
    def origin_tuple(url):
        addr=urllib.parse.urlsplit(url)
        return addr.scheme,addr.hostname,addr.port
    profiles=fresh["profiles"]
    routes={(p["selection"],origin_tuple(p["baseUrl"])):p for p in profiles}
    external=[dict(e) for e in witness.received]
    if (not attempts or not external or len({r["attempt"] for r in attempts})!=len(attempts) or
            [e["ordinal"] for e in external]!=list(range(1,len(external)+1)) or
            sorted(e.get("acceptedOrdinal",0) for e in external)!=list(range(1,len(external)+1))):
        raise AssertionError("the fresh physical streams contain a missing, refused or duplicated dispatch")
    observed=Counter((e["providerId"],e["port"],e["sha256"]) for e in external)
    recorded=Counter()
    for row in attempts:
        p=routes.get((row["model"],origin_tuple(row["endpoint"])))
        if (not p or not all(row[k] is not None for k in ("reservedRev","settledRev","input_rate","output_rate","settlement"))
                or row["reservedRev"]>=row["settledRev"] or row["model_id"]!="t3."+sha([p["instanceId"],p["selection"]])):
            raise AssertionError("the native wallet is missing a unique funded model route")
        for name in ("hold","settlement","reservedAmount","settledAmount"):
            row[name]=json.loads(row[name])
        usage=row["settlement"]
        expected=usage[0]*row["input_rate"]+usage[1]*row["output_rate"]
        if (usage!=[17,5] or row["hold"]!=row["reservedAmount"] or
                row["settledAmount"]!={"money":{"currency":"XTS","minorUnits":expected},"tokens":sum(usage),"wallTimeMs":None}):
            raise AssertionError("physical fixture billing does not reconcile to the actual writer settlement")
        recorded[(p["providerId"],p["port"],row["body_digest"])]+=1
    if observed!=recorded or Counter(witness.request_digests)!=Counter(e["sha256"] for e in external):
        raise AssertionError("independently received physical POST hashes and both native accounting ledgers differ")
    observation["physicalRoutes"]=attempts
    observation["providerReceived"]=external
    observation["paidProviderCharge"]={"currency":"XTS","minorUnits":0,
        "basis":"all independently received model POSTs match local fixture ports and settled native reservations"}
    args.verified.append({"phase":"repair-world-comparison-input","sha256":sha(observation),"observation":observation})
    return {"schema":"sobol.h2.repair-world.v1","scenarioId":"E2E-01","variant":args.scenario_variant,"worldSha256":sha(world),
        "terminal":{"step":"S20","data":terminal,"sha256":sha(terminal)},
        "comparison":{"step":"S21","observation":observation,"sha256":sha(observation)}}


def terminal_channels(args,origin,secret,scope,cut,selected,surface,mcp,name,database):
    from rendezvous import owner_rpc
    def fetch(query):
        pages=[];cursor=None;seen=set()
        while True:
            request={"scope":scope,"readPoint":cut,"args":{"includeInactive":True},"page":{"limit":200}}
            if cursor:
                request["page"]["cursor"]=cursor
            result=query(request)
            pages.append({"request":request,"response":result})
            if not result["page"]["hasMore"]: return pages
            cursor=result["page"]["nextCursor"]
            if not cursor or cursor in seen: raise AssertionError("fixed native cursor did not advance")
            seen.add(cursor)
    api=fetch(lambda p:owner_rpc(args,origin,secret,"Query","organization.get",p))
    protocol=fetch(lambda p:mcp.call(name("organization.get"),p))
    run=subprocess.run([args.kit/"generation/bin/node",Path(__file__).with_name("repair_fixed_office.mjs"),args.playwright_root,args.chromium],
        input=json.dumps({"origin":origin,"bootstrap":secret,"scope":scope,"cut":cut}),
        text=True,capture_output=True,timeout=60)
    if run.returncode: raise AssertionError("Office failed to render and exhaust the frozen acceptance cut")
    office=json.loads(run.stdout)
    def cohort(pages):
        first=pages[0]["response"];entities=[]
        for row in pages:
            response=row["response"]
            if response["readPoint"]!=selected["readPoint"] or response["coverage"]!=first["coverage"] or response["data"]["summary"]!=first["data"]["summary"]:
                raise AssertionError("historical origin, coverage or aggregate changed within pagination")
            entities.extend(response["data"]["entities"])
        if len({e["id"] for e in entities})!=len(entities): raise AssertionError("duplicate historical entity")
        return {**first["data"],"entities":entities,"coverage":first["coverage"]}
    fixed=cohort(api)
    if cohort(protocol)!=fixed or cohort(office["pages"])!=fixed or selected["data"]!=api[0]["response"]["data"]:
        raise AssertionError("one physical channel returned a different frozen projection")
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        branch=db.execute("SELECT namespace,base,imported FROM sobol_org_branches WHERE branch=?",(scope["branchId"],)).fetchone()
        if not branch or branch[1:]!=(None,None):raise AssertionError("fresh source branch has an unexpected origin")
        revision=selected["readPoint"]["branchRevision"]
        events=db.execute("""SELECT e.rev,e.kind,e.subject,e.value,v.body FROM sobol_org_events e LEFT JOIN sobol_org_versions v
            ON e.kind='put' AND v.digest=e.value WHERE e.branch=? AND e.rev<=? ORDER BY e.rev""",(scope["branchId"],revision)).fetchall()
        native_observations=db.execute("""SELECT n.seq,n.thread,n.branch,n.subject,n.digest,n.body,c.rev
            FROM sobol_control_native_observations n JOIN sobol_control_commits c ON c.seq=n.seq
              AND c.branch=n.branch AND c.subject=n.subject AND c.digest=n.digest
              AND c.operation='native.order' AND c.event_type='workOrder.changed'
            WHERE n.branch=? AND n.seq<=? ORDER BY n.seq""",(scope["branchId"],cut["commitSeq"])).fetchall()
        count=db.execute("SELECT COUNT(*) FROM sobol_control_native_observations WHERE branch=? AND seq<=?",
            (scope["branchId"],cut["commitSeq"])).fetchone()[0]
        if len(native_observations)!=count:
            raise AssertionError("A retained native order state is detached from its committed event")
    def b64(value):
        return base64.urlsafe_b64encode(value).decode().rstrip("=")
    def native_id(k):
        return "s5."+b64(bytes.fromhex(branch[0]))+"."+b64(k.encode()) if k is not None else None
    observed_states=[]
    for seq,thread,source,subject,digest,raw,at in native_observations:
        body=json.loads(raw)
        if (body["thread"]!=thread or body["workOrder"]!=native_id(subject)
                or digest!="sha256:"+hashlib.sha256(canonical(body)).hexdigest() or at>revision):
            raise AssertionError("Native state evidence escaped its bound order, message or cut")
        observed_states.append({"seq":seq,"thread":thread,"branch":source,"subject":subject,"digest":digest,
                                "body":raw,"bodySha256":hashlib.sha256(raw.encode()).hexdigest(),"branchRevision":at})
    available={("native."+str(row["seq"]),row["digest"]) for row in observed_states}
    for entity in fixed["entities"]:
        ref=entity["stateEvidenceRef"]
        if ref and (ref["id"],ref["digest"]) not in available:
            raise AssertionError("The fixed public order evidence lacks its real native journal entry")
    by_key={}
    births=[]
    last_order_put={}
    for ordinal,(rev,kind,subject,digest,body) in enumerate(events,1):
        if rev!=ordinal: raise AssertionError("native historical revision gap")
        if kind=="put":
            entity=json.loads(body)
            if entity["key"]!=subject or hashlib.sha256(body.encode()).hexdigest()!=digest:
                raise AssertionError("native entity body differs from committed digest")
            if subject not in by_key:
                births.append({"revision":rev,"id":native_id(subject),"key":subject,"originId":entity["origin"],
                    "kind":entity["kind"],"parentId":native_id(entity["parent"]),"body":body,"bodySha256":digest})
            by_key[subject]=entity
            if entity["kind"]=="order":
                last_order_put[subject]={"order":native_id(subject),"key":subject,"revision":rev,
                                         "sha256":digest,"body":body}
    assignments=sorted(last_order_put.values(),key=lambda row:row["revision"])
    native={native_id(k):[v["origin"],v["kind"],native_id(v["parent"])] for k,v in by_key.items()}
    if len(events)!=revision or {e["id"]:[e["originId"],e["kind"],e["parentId"]] for e in fixed["entities"]}!=native:
        raise AssertionError("three physical views differ from the original SQLite entity, origin or parent")
    grant_input={"scope":scope,"readPoint":{"mode":"live"},"args":{}}
    grants={"api":{"request":grant_input,"response":owner_rpc(args,origin,secret,"Query","capabilities.get",grant_input)},
        "mcp":{"request":grant_input,"response":mcp.call(name("capabilities.get"),grant_input)},"office":office["capabilities"]}
    for value in grants.values():
        if value["request"]!=grant_input or not value["response"]["data"]["availableOperations"]:
            raise AssertionError("final unscoped or missing native capability observation")
    record=next(x for x in reversed(args.verified) if x.get("phase")=="E2E-01.S20")
    record.update({"organization":fixed,"apiPages":api,"mcpPages":protocol,"office":office,"nativeEntities":native,"nativeBirths":births,"nativeAssignments":assignments,"nativeOrderObservations":observed_states,"effectiveGrants":grants})
