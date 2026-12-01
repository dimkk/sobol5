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
HEAD = "9e4325f153dbe836726f3e70db8fcec630b348cf"
RUN = 46573609935
RUNTIME = "a7466f311da952db0e16b74a9acf89111d159fdb5af27b87e5ae02bb8e701134"
GEN = "06719897487d75005f8b8a9f1dac4bc10e2f75230c810e025175341c9be3fadf"
PINS = [["h2-installed-repair-api-1",15452033125,65868,"ad30304f735e3c5b0f4fa803faccca1a36b6375e7ee55f02d08dab87e9a6b559"],["h2-installed-repair-mcp-1",15451722466,66611,"08459138c2663868bbc8de6d0f97f225dcb43b99305f22e03a12f7824a8ecd4d"],["h2-installed-repair-office-1",15452532146,68836,"ef3bc4189c42436c9f4a17d232f2012af7e79339232f90299ab66f08c5ff70a5"],["h2-installed-experiment-1",15452795212,8222087,"084cfcaf802135a2af587cbd6952b1b100e788f6044df725c0d21489558087f1"],["h2-installed-experiment-mcp-1",15451973401,8264830,"34b51940b5c3fa45299089b4b0845822ed0bc176ce8bab5460e21ca720915d5b"],["h2-installed-experiment-office-1",15452332029,7785124,"92ce9a0d5a0798384688bcbbad3833765e724b970a9516e5fbc8a8ee10d4088b"],["h2-installed-api-donor-1",15451484305,357075,"24976dc0317fb6f10fff85ba639e3afcb237b3ed508ab35dd8b85c2be1a44d03"],["h2-installed-api-receiver-1",15452760565,823,"e1ac1f37e278c6681df5c991d24a0b637ab0fbd36bcf0ad2c24e83e0aaa55696"],["h2-installed-mcp-donor-1",15452053120,358524,"c0bc5770edc6f5f09cc1cb7d9b9f13d1a76000aa8228f96ae0cc65cb776630ee"],["h2-installed-mcp-receiver-1",15452447634,824,"436d60fbd3367d4f00fd164c1469c879b8442ba1b5195090f384076e2b70f38d"],["h2-installed-office-donor-1",15451333065,357615,"fcf33c29823ee1894ff1e1a83eba217d8f5eecf79c43113961c4afd8a4a3e171"],["h2-installed-office-receiver-1",15452173181,826,"168eb1e63d6ac842ded03a9f76e60e285a2d613ce4a4facaa31b4ff153fc5aa7"],["installed-office-mcp-verdict",15451634292,39809,"a4ee9ff5bf3593efb02620546bbb65958775da2119e67ec4937211358c5a5960"],["installed-mcp-branches-raw",15451907580,82777,"fe80982e64ec5775b2b9ccb701055fee7d00c94c4752f2d906733371de98942d"]]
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

def mc09(z):
    import gzip
    idx=js(z,"observed/index.json")["cases"]["MC-09"]; name="observed/MC-09.json.gz"
    if z.namelist().count(name)!=1 or z.getinfo(name).file_size>2<<20:raise ValueError("compressed member")
    raw=z.read(name)
    if sha(raw)!=idx["sha256"]:raise ValueError("case hash")
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream: b=stream.read((8<<20)+1)
    if len(b)>8<<20:raise ValueError("case bounds")
    actions=[]; names={x for x in LITERALS if isinstance(x,str) and re.fullmatch(r"sobol_[a-z0-9_]{2,44}",x)}
    for row in json.loads(b):
        action=enum(row.get("action"),{"mcp.tools/call","native.t3-registered-project-control"}|LITERALS)
        req=row.get("request") or {}; resp=row.get("response") or {}
        if not isinstance(req,dict):req={}
        if not isinstance(resp,dict):resp={}
        metadata={"i":number(row.get("ordinal")),"action":action,"name":enum(req.get("name"),names)}
        if req.get("name")=="sobol_scope_resume":
            expected=(req.get("arguments") or {}).get("expected") or {}
            metadata.update(status=enum(resp.get("status"),STATUS),phase=label(resp.get("phase")),code=codefield((resp.get("error") or {}).get("code")),
                            exceptionCodes=codes(str((row.get("error") or {}).get("message",""))),resultRefPresent=bool(resp.get("resultRef")),
                            expected={k:number(expected.get(k)) for k in ("branchRevision","policyRevision","activationGeneration")})
        if req.get("name")=="sobol_resources_get":
            gr=(resp.get("data") or {}).get("groups") or []
            metadata["groups"]=[]
            for g in gr[:30] if isinstance(gr,list) else []:
                vals={}; metrics=g.get("metrics") or {}
                for k in ("reserved","spent","available"):
                    item=metrics.get(k) or {}
                    if isinstance(item,dict):vals[k]=numeric_cut(item.get("minorUnits"))
                lim=g.get("limit") or {}; money=lim.get("money") or {} if isinstance(lim,dict) else {}
                vals["limit"]=numeric_cut(money.get("minorUnits")) if isinstance(money,dict) else None
                metadata["groups"].append(vals)
        if action=="native.t3-registered-project-control":
            metadata.update(physicalRequests=number(resp.get("physicalRequests")),nativeProject=bool(resp.get("nativeProject")))
        actions.append(metadata)
    return {"caseHash":idx["sha256"],"status":enum(idx.get("status"),STATUS),"actions":actions[:120]}

def summarize(z,name):
    if name=="installed-mcp-branches-raw": return mc09(z)
    if "experiment" in name:
        r=js(z,"public/historical-replay/office-historical-replay.json")
        f=r.get("playbackFailure") or {}; b=f.get("browser") or {}; s=r.get("playbackSample") or {}
        receipt=js(z,"receipt.json"); rows=receipt.get("completed") or receipt.get("verified") or []
        return {"activeCheck":enum(r.get("activeCheck"),PHASES),"failurePhase":enum(f.get("phase"),PHASES),"errorType":enum(f.get("errorType"),TYPES),
                "complete":r.get("completed") is True,"pngs":secure_pngs(z,r),"sample":[number(v) for v in s.get("positions",[])[:200]],
                "browser":{"urlCut":numeric_cut(b.get("urlCut")),"renderedCut":number(b.get("renderedCut")),"speed":number(b.get("speed")),"options":[number(n) for n in (b.get("options") or [])[:12]],"eventCount":number(b.get("eventCount")),"rendered":clock_rows(b.get("rendered")),**bools(b,("historyOpen","playEnabled","playing")),"alerts":[enum(t,CODES|{"unclassified"}) for t in (b.get("alerts") or [])[:8]]},
                "speeds":[[number(v.get("speed")),[[number(w.get("seq")),number(w.get("displayMs"))] for w in (v.get("facts") or [])[:40]]] for v in (r.get("speeds") or [])[:12]],
                "logs":bounded_logs(z),"barrier":[{"orders":len(row.get("workOrders") or []),"instances":len(row.get("instances") or []),"distinctInstances":len(set(row.get("instances") or [])),"armedNs":row.get("armedNs") if type(row.get("armedNs")) is int else None} for row in rows if row.get("phase")=="branch-overlap-fault-armed"]}
    if "repair" in name:
        receipt=js(z,"receipt.json");rows=receipt.get("completed") or receipt.get("verified") or []
        return {"logs":bounded_logs(z),"signed":[{"whileKeeperLive":repair_sample(x.get("whileKeeperLive")),"lastOwnerObservation":repair_sample(x.get("lastOwnerObservation"))} for x in rows if x.get("phase")=="installed-signed-repair-resume"]}
    if "donor" in name or name=="installed-office-mcp-verdict":
        r=js(z,"receipt.json" if "donor" in name else "installed-office-mcp.json"); rows=r.get("completed") or r.get("verified") or []
        kinds={"-32602","FORBIDDEN","BINDING_STALE","bare","ToolFailure","unclassified"}
        return {"agentNativeMcp":[{"disposition":enum(x.get("disposition"),STATUS),"retainedReplyClassification":enum(x.get("classification"),kinds),
                **bools(x,("containsProtectedTitle","containsOriginId","containsResourceEnvelope"))} for x in rows if x.get("phase")=="agentNativeMcp"]}
    return {}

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
