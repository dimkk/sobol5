"""Read the pinned Actions ZIPs in memory; report bounded diagnostic fields only."""
import ast
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path("subject/platform/greenfield/qualification/handoff2")
API = "repos/dimkk/sobol5/"
HEAD = "95848bec8f3e38d76b20ff16d72361549fc725e3"
RUN = 46578259232
PINS = [["h2-installed-office-donor-1",15454745851,358674,"cbd7822fd5ac9327fa95a87e4020900ac93b9df61848d2302045931c719bf6da"],["h2-installed-repair-api-1",15454735821,67497,"bdcd43c25fe708b8b6741617093f6c46670d0afdf77b63e295319b8aca1c1096"],["h2-installed-mcp-donor-1",15454416591,357989,"3f24113506d9f692f2590f3c0c10a731a1aca59bfd2ebb37e27758f8c402b660"],["h2-installed-repair-mcp-1",15454287050,67245,"7c27a98f8410517dd6382a503d126f8edc8a1041d0d1a217aa7f4faf4eee51e4"],["h2-installed-experiment-office-1",15454197628,7712112,"b1a51bf64ef09a02a321ea0f1b56501103fb741e41d88e8dff16353630f79632"],["h2-installed-experiment-1",15454113952,8238461,"28913b39ef691d255bf2df2f970fb8e3add504b914d5af5440eac27b609c5f4e"],["h2-installed-api-donor-1",15454089117,357473,"2397a3d821314d68fb82d7d5535663af753e3d7bc025cc47c85b10b0507f32c9"],["h2-installed-donor-1",15454082752,357880,"8ccb7fc70ff9808fe9dc69d12b58b0f19c17f937cf21d54048989c3117ea0c68"],["h2-installed-experiment-mcp-1",15453857944,8201463,"9a4f150341c7de400e626a274a879b31093497c018e691f69a162619d4c520c8"],["h2-installed-repair-office-1",15453704760,70028,"81bf8a2f95449df0e68062f4fd3561c554cbde0cf225811b3a04a76c002445a1"]]
RUNTIME = "a12998dc158caccf9359c658df367a92c7c2cb753b4c991831c840a493e35dcc"
GEN = "e7fb4adc616fbd418cd82eb0adc334da99182598bf167e1ab971ab8cbf158d7d"
STATUS = set("accepted ready running succeeded failed cancelled denied prohibited preparing queued submitted completed pending aborted partial hold rejected unknown passed pass fail done retry stalled active inactive PASS FAIL PARTIAL NOT_RUN".split())
TYPES = set("RuntimeError AssertionError TimeoutError CalledProcessError FileNotFoundError KeyError TypeError ValueError IndexError HTTPError ProtocolFailure ConnectionError OperationalError URLError PermissionError JSONDecodeError SystemExit BrokenPipeError".split())
FILES = {p.name for p in ROOT.rglob("*") if p.is_file()} | {"subprocess.py","contextlib.py","request.py","json.py","client.py","socket.py","selectors.py"}
CODES = set(json.loads((ROOT/"contracts/sobol-office-mcp-v1.schema.json").read_bytes())["$defs"]["ErrorCode"]["enum"])
LITERALS = set()
ASSERTS = {}
KEYS = set()
for p in ROOT.rglob("*.py"):
    tree = ast.parse(p.read_text(encoding="utf-8"))
    for n in ast.walk(tree):
        if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)): LITERALS.add(n.name)
        if isinstance(n,ast.Constant) and isinstance(n.value,str) and re.fullmatch(r"[a-zA-Z0-9._:/-]{1,82}",n.value):
            LITERALS.add(n.value)
        if isinstance(n,ast.Subscript) and isinstance(n.slice,ast.Constant) and isinstance(n.slice.value,str):
            KEYS.add(n.slice.value)
        if isinstance(n,ast.Call) and getattr(n.func,"id",None) in {"RuntimeError","ValueError","AssertionError","TimeoutError","require","ensure","ProtocolFailure","SystemExit"}:
            for a in n.args[:2]:
                while isinstance(a,ast.BinOp): a=a.left
                if isinstance(a,ast.JoinedStr) and a.values: a=a.values[0]
                if isinstance(a,ast.Constant) and isinstance(a.value,str) and len(a.value)>=10:
                    ASSERTS.setdefault(a.value,[]).append([p.name,n.lineno])

def sha(b):
    return hashlib.sha256(b).hexdigest()

def get(path):
    return subprocess.check_output(["gh","api","--method","GET","-H","Accept: application/vnd.github+json",API+path],stderr=subprocess.DEVNULL)

def enum(x,allowed):
    return x if isinstance(x,str) and x in allowed else None

def number(x):
    return x if type(x) in (float,int) and abs(x)<10**12 else None

def codefield(x):
    return enum(x,CODES|STATUS)

def bools(row,keys):
    return {k:row[k] for k in keys if type(row.get(k)) is bool}

def label(x):
    return x if isinstance(x,str) and (x in LITERALS or re.fullmatch(r"E2E-0[123][.]S[0-9]{2}",x)) else None

def digest_field(x):
    return x if isinstance(x,str) and re.fullmatch(r"[0-9a-f]{64}",x) else None

def failure(row):
    d=dict(file=enum(row.get("file"),FILES),line=number(row.get("line")),phase=label(row.get("phase")),kind=enum(row.get("errorType"),TYPES))
    for k in ("reason","check"):
        if isinstance(row.get(k),str):
            text=row[k]; d[k+"Sha256"]=sha(text.encode())
            if k=="reason":
                d["sourceLocations"]=[v for prefix,sites in ASSERTS.items() if text.startswith(prefix) for v in sites][:12]
                d["codes"]=sorted(set(re.findall(r"\b[A-Z][A-Z_]{3,48}\b",text)) & CODES)
                d["flags"]=[w for w in ("fork","advisor","model selection","catalog","request","approval","signed","keeper","repair","timeout","plan","route","budget","stale","scope","tree","rejected","worker","session","turn","artifact","money") if w in text.lower()]
                if len(text)>2 and text[0]==text[-1]=="'" and text[1:-1] in KEYS: d["missingSourceKey"]=text[1:-1]
    d["httpStatus"]=number(row.get("httpStatus")); d["errorCode"]=codefield(row.get("errorCode"));return d

def js(z,name,limit=32<<20):
    if name not in z.namelist():return {}
    x=z.getinfo(name)
    if z.namelist().count(name)!=1 or x.file_size>limit:raise ValueError("invalid pinned structured member")
    return json.loads(z.read(x))


PHASES={"playback.sample"}|{f"playback.{speed}.{phase}" for speed in (1,4,10) for phase in ("open","history","event-list","start","first-render","second-render","stop","canonical-facts","screenshot")}
def numeric_cut(x):
    return int(x) if isinstance(x,str) and re.fullmatch(r"[0-9]{1,10}",x) else number(x)

def secure_pngs(z,r):
    expected=[f"replay-{prefix}L{level}-{view}.png" for prefix in ("","r2-") for level in (1,2,3) for view in ("3d","graph","table")]+[f"replay-speed-{v}.png" for v in (1,4,10)]
    result={}
    for name in expected:
        n="public/historical-replay/"+name
        rows=[x for x in r.get("shots",[]) if x.get("file")==name]
        present=z.namelist().count(n)==1
        if present and z.getinfo(n).file_size>8<<20:raise ValueError("unbounded PNG")
        result[name]=[present,len(rows),present and len(rows)==1 and sha(z.read(n))==rows[0].get("sha256")]
    return result

def clock_rows(x):
    return [[number(v.get("seq")),number(v.get("ms"))] for v in (x or [])[:160] if isinstance(v,dict)]

def codes(text):
    return sorted(set(re.findall(r"(?<![A-Z_])[A-Z][A-Z_]{3,48}(?![A-Z_])",text)) & CODES)

def bounded_logs(z):
    out={}
    for n in ("supervisor.log","reviewer-control.log"):
        if n not in z.namelist() or z.namelist().count(n)!=1 or z.getinfo(n).file_size>1<<20:continue
        txt=z.read(n).decode(errors="replace")
        frames=[[p,int(line)] for p,line in re.findall(r'File "(?:[^"\n]*/)?([A-Za-z0-9_.-]+[.]py)", line ([0-9]{1,6})',txt) if p in {"scenario_surface.py","office_mcp_scenario.py","experiment_scenario.py","branch_barrier.py","execution_scenario.py","repair_scenario.py","native_mcp.py"}]
        active=[line for line in txt.splitlines() if re.match(r"^(?:native_mcp[.])?ProtocolFailure: sobol_scope_pause rejected a valid qualification call:",line)]
        out[n]={"frames":frames[-32:],"exactPauseRejections":len(active),"pauseErrorCodes":sorted({v for line in active for v in codes(line)})}
    return out

def repair_sample(s):
    if not isinstance(s,dict):return None
    d={k:v for k in ("exactIssuer","exactSelfRoot") if type(v:=s.get(k)) is bool}
    for key in ("producerPhysical","keeperContinuation"):
        val=s.get(key)
        rows=[row for row in (val if isinstance(val,list) else [val]) if isinstance(row,dict)]
        d[key]={"present":val is not None,"rows":len(rows),"settled":sum(bool(v.get("settlement")) for v in rows),
                "childCount":len(val) if isinstance(val,(dict,list)) else None,
                "holds":sum(bool(v.get("hold")) for v in rows),"rowsWithBody":sum(bool(v.get("body_digest")) for v in rows),
                "rootMatches":[v for row in rows[:8] for k,v in row.items() if k in {"exactSelfRoot","exactIssuer","rootMatches"} and type(v) is bool]}
    jobs=s.get("jobs") or []
    act=s.get("activation") or {}
    d["activation"]={"status":enum(act.get("status"),STATUS),"code":codefield(act.get("error_code")),"selfRoot":act.get("extent")=="self","allJobsMatchRoot":bool(jobs) and all(j.get("order_key") and act.get("root")==j.get("order_key") for j in jobs),"generation":number(act.get("generation"))}
    d["jobs"]=[{"usageProblemSha256":digest_field(j.get("usageProblemSha256")),"run_status":enum(j.get("run_status"),STATUS),
               "attempt_status":enum(j.get("attempt_status"),STATUS),"settled":number(j.get("settled")),
               "storePresent":any(bool(j.get(k)) for k in ("store","store_id","store_path","storePresent","storeResult")) if any(k in j for k in ("store","store_id","store_path","storePresent","storeResult")) else None,
               **bools(j,("exactSelfRoot","exactIssuer","rootMatches"))} for j in jobs[:8] if isinstance(j,dict)]
    d["presence"]={k:bool(s.get(k)) for k in ("store","storePresent","storeResult","providerStore","resultStore","jobs","producerPhysical","keeperContinuation") if k in s}
    return d


def matched_modes(rows):
    return [{"phase":label(r.get("phase")), "coverage":enum(r.get("coverage"),{"partial","full","complete","harness","observed"}),"status":enum(r.get("disposition"), STATUS|{"REQUIRED_FAULT_MISSING"}),
             "step":r["stepId"],"transportResponseLost":r.get("transportResponseLost") if type(r.get("transportResponseLost")) is bool else None,
             "boundary":enum(r.get("actualBoundary"),{"model","transport","client","proxy"}),"recoveredBranches":number(r.get("recoveredBranches")),
             "durableOperation":bool((r.get("queried") or {}).get("operationId"))} for r in rows if isinstance(r,dict) and r.get("scenarioId")=="E2E-02" and isinstance(r.get("stepId"),str) and re.fullmatch("S[0-9]{2}",r["stepId"])]

def logs(z):
    out=bounded_logs(z)
    for n,item in out.items():
        lines=z.read(n).decode(errors="replace").splitlines()
        frames=[[f,int(k)] for f,k in re.findall(r'File "(?:[^"\n]*/)?([A-Za-z0-9_.-]+[.]py)", line ([0-9]{1,6})',"\n".join(lines)) if f in FILES]
        item["frames"]=frames[-20:]
        failures=[]
        for line in lines:
            m=re.fullmatch(r'(?:[a-zA-Z0-9_.]+[.])?([A-Za-z_]+):\s*(.{0,14000})',line)
            if not m or m[1] not in TYPES:continue
            val=m[2]; failures.append({"kind":m[1],"reasonSha256":sha(val.encode()),"codes":codes(val),
                 "sites":[site for prefix,sites in ASSERTS.items() if val.startswith(prefix) for site in sites][:8]})
        item["failures"]=failures[-10:]
    return out

def raw_physical(sample):
    if not isinstance(sample, dict): return None
    d=repair_sample(sample); jobs=sample.get('jobs') or []
    d['childCharges']=[]
    for row in (sample.get('producerPhysical') or [])[:12]:
        job=jobs[0] if len(jobs)==1 else {}
        candidate=row.get('settlement')
        try:usage=json.loads(candidate) if isinstance(candidate,str) else candidate
        except ValueError:usage=None
        d['childCharges'].append({"turnMatch":bool(job) and (row.get("thread"),row.get("run"),row.get("turn_attempt"),row.get("session_id"),row.get("work_order_id"))==(job.get("thread"),job.get("run"),job.get("attempt"),job.get("native_session"),job.get("order_id")),
                          "primary":row.get("kind")=="primary","body":digest_field(row.get("body_digest")),
                          "usage":[number(x) for x in usage[:2]] if isinstance(usage,list) else None})
    return d

def world(z,rows):
    phases={x.get("phase"):x for x in rows if isinstance(x,dict)}
    steps=[i for i in range(1,22) if "E2E-01.S%02d"%i in phases]
    progress=phases.get("installed-signed-repair-resume") or {}; wires=progress.get("providerReservations") or []
    p16=phases.get("E2E-01.S16") or {}; work=p16.get("worker") or {}
    s13=phases.get("E2E-01.S13") or {}; s15=phases.get("E2E-01.S15") or {}
    d={"steps":steps,"firstMissing":next((i for i in range(1,22) if i not in steps),None),
      "actualWireCount":len(wires),"whileKeeperLive":raw_physical(progress.get("whileKeeperLive")),
      "lastOwnerObservation":raw_physical(progress.get("lastOwnerObservation")),"signedA":bool(s13.get("signedEvidenceRef")),
      "signedB":"E2E-01.S18" in phases,"keeperAdmitted":bool(progress.get("acceptedOperationId")),"earlyPlan":bool((phases.get("E2E-01.S11") or {}).get("actualPhysicalRequests")),
      "firstPNG":False,"originalSignedReport":False,"wire":[]}
    for wire in wires[:12]:
        ws=wire.get("committedReserves") or []; w=ws[0] if len(ws)==1 else {}; dest=wire.get("wireEndpoint") or {}
        amount=wire.get("settledAmount") or {}; d["wire"].append({"ordinal":number(wire.get("ordinal")),"uniqueReserve":len(ws)==1,
           "digestMatchesProvider":bool(digest_field(w.get("body_digest"))) and w["body_digest"]==wire.get("bodySha256")==dest.get("sha256"),
           "openAtPost":len(ws)==1 and w.get("settlement") is None,"amount":number((amount.get("money") or {}).get("minorUnits")),
           "tokens":number(amount.get("tokens")),"laterSettlement":number(wire.get("settledRevision")) is not None and number(w.get("rev")) is not None and wire["settledRevision"]>w["rev"]})
    if s15:
        d["budget"]={k:{key:number((s15.get(k) or {}).get(key)) for key in ("units","spent","available")} for k in ("before","after")}
    if p16:
        for name,rec,key,ext in (("firstPNG",work.get("capture") or {},"retainedPng","png"),("originalSignedReport",work.get("report") or {},"retainedReport","json")):
            b=rec.get(key) or {}; path=b.get("path"); digest=digest_field(b.get("sha256"))
            if not digest or path!="repair-artifacts/"+digest+"."+ext:continue
            obj="public/"+path
            if z.namelist().count(obj)!=1 or z.getinfo(obj).file_size>8<<20:continue
            raw=z.read(obj)
            d[name]=sha(raw)==digest and len(raw)==b.get("size") and ((raw.startswith(b"\x89PNG\r\n\x1a\n") and work.get("physicalPngSha256")==[digest]) if ext=="png" else
                              ("public/grading-a/verdict.json" in z.namelist() and raw==z.read("public/grading-a/verdict.json")))
    return d

def donor(rows):
    names={"fundedNativeWorkOrder","agentNativeMcp","independentResourceFamilies","installed-stock-provider-native-mcp","installed-standard-provider","fresh-external-resource-scenarios","instantiated-before-inference","funded-native-order-submitted","native-funded-work-order","installed-standard-provider-native","installed-signed-repair-resume","actual-external-effect-with-lost-reply"}
    result={"rows":[],"phaseCounts":{}}
    for r in rows:
        phase=r.get("phase"); tag=label(phase)
        if tag:result["phaseCounts"][tag]=result["phaseCounts"].get(tag,0)+1
        if phase not in names and not (r.get("disposition")=="hold"):continue
        model=r.get("modelRequestSha256") or []
        result["rows"].append({"phase":tag,"status":enum(r.get("disposition"),STATUS),"failure":failure(r),"denial":enum(r.get("denial"),CODES|{"-32602","bare","unclassified","ToolFailure"}),"modelRequests":len(model) if isinstance(model,list) else None,
             "hashesValid":bool(model) and all(bool(digest_field(d)) for d in model),"binding":all(r.get(k) for k in ("runId","attemptId","nativeSessionId","providerSessionId")),
             "distinctCalls":bool(r.get("allowedToolCallId")) and r.get("allowedToolCallId")!=r.get("deniedToolCallId")})
    return result

def summarize(z,name):
    receipt=js(z,"receipt.json"); rows=receipt.get("completed") if isinstance(receipt.get("completed"),list) else receipt.get("verified",[])
    s01=next((x for x in rows if x.get("phase")=="E2E-01.S01"),{})
    if receipt.get("runtimeSha256",s01.get("runtimeSha256"))!=RUNTIME or receipt.get("generation",s01.get("generationSha256"))!=GEN:raise ValueError("unexpected installed generation")
    common={"failure":failure(receipt),"logs":logs(z)}
    if "experiment" in name:
        hist=js(z,"public/historical-replay/office-historical-replay.json"); f=hist.get("playbackFailure") or {}
        return {**common,"steps":matched_modes(rows),"activeCheck":enum(hist.get("activeCheck"),PHASES),"failurePhase":enum(f.get("phase"),PHASES),
           "historicalCompleted":hist.get("completed") is True,"speeds":[[number(v.get("speed")),[number(x.get("seq")) for x in (v.get("facts") or [])[:40]]] for v in (hist.get("speeds") or [])[:8]]}
    if "repair" in name:return {**common,**world(z,rows)}
    if "donor" in name:return {**common,**donor(rows)}
    raise ValueError("unapproved artifact")

errors=0
for name,ident,size,digest in PINS:
    if "receiver" in name: continue
    try:
        meta=json.loads(get("actions/artifacts/%s"%ident))
        if (meta["name"],meta["id"],meta["size_in_bytes"],meta["digest"],meta["workflow_run"]["id"],meta["workflow_run"]["head_sha"],meta["expired"])!=(name,ident,size,"sha256:"+digest,RUN,HEAD,False):
            raise ValueError("upstream metadata changed")
        raw=get("actions/artifacts/%s/zip"%ident)
        if len(raw)!=size or sha(raw)!=digest:raise ValueError("archive verification failed")
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if len(z.infolist())>1024 or sum(f.file_size for f in z.infolist())>150<<20:raise ValueError("archive bounds exceeded")
            result=summarize(z,name)
        print("OBSERVATION",name,ident,digest,json.dumps(result,separators=(",",":"),sort_keys=True),flush=True)
    except Exception as error:
        errors+=1
        print("OBSERVER_ERROR",name,type(error).__name__,flush=True)
if errors: raise SystemExit(1)
