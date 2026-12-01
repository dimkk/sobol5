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

def snapshot(s):
    if not isinstance(s,dict):return None
    a=s.get("activation") or {}; jobs=[]
    for j in (s.get("jobs") or [])[:3]:
        jobs.append({"prepared":number(j.get("prepared")),"submitted":number(j.get("submitted")),"settled":number(j.get("settled")),
                     "run":bool(j.get("run")),"attempt":bool(j.get("attempt")),"nativeSession":bool(j.get("native_session")),
                     "nativeRunStatus":enum(j.get("run_status"),STATUS),"nativeAttemptStatus":enum(j.get("attempt_status"),STATUS),
                     "hasMarker":bool(j.get("repair_marker")),"sameTree":bool(j.get("tree_oid")) and j.get("prior_tree")==j["tree_oid"]})
    return {"activation":enum(a.get("status"),STATUS),"code":codefield(a.get("error_code")),"generation":number(a.get("generation")),
            **bools(s,("exactIssuer","exactSelfRoot")),"jobs":jobs,
            "childPaid":len(s.get("childPhysical") or []),"keeperPaid":len(s.get("guardianPhysical") or [])}

def progress(row):
    d={"phase":label(row.get("phase")),"step":row.get("stepId") if re.fullmatch(r"S[0-9]{2}",str(row.get("stepId"))) else None,
       "coverage":label(row.get("coverage"))}
    if row.get("disposition")=="hold":d["failure"]=failure(row)
    if row.get("phase")=="installed-signed-repair-resume":
        d.update(operationAccepted=bool(row.get("acceptedOperationId")),keeperSettled=bool(row.get("keeperSettlement")),
                 reservations=len(row.get("providerReservations") or []),whileKeeperLive=snapshot(row.get("whileKeeperLive")),
                 final=snapshot(row.get("lastOwnerObservation")))
    if "requestId" in row and "transportResponseLost" in row:
        d.update(**bools(row,("transportResponseLost",)),actualBoundary=label(row.get("actualBoundary")),forkModelDelivery=bool(row.get("forkModelDelivery")))
    for k in ("recoveredBranches","physicalRequestDelta"):
        if k in row:d[k]=number(row[k])
    cut=row.get("readPoint") or {};result=row.get("result") or {}
    if d["step"]=="S06" and isinstance(result,dict):
        body=result.get("data") or {};d.update(studyCut=number(cut.get("commitSeq")),head=number(body.get("headCommitSeq")),delivered=number(body.get("deliveredThroughCommitSeq")))
    if d["step"]=="S05":d.update(externalUnchanged=row.get("externalBefore")==row.get("externalAfter") if "externalBefore" in row else None)
    if row.get("phase")=="installed-bounded-native-approval":
        d.update(**bools(row,("exactTextMatch","matchedParentOnSameTurn")))
    return d

def walk(x):
    if isinstance(x,dict):
        yield x
        for v in x.values():yield from walk(v)
    elif isinstance(x,list):
        for v in x:yield from walk(v)

def replay(z):
    p="public/historical-replay/office-historical-replay.json"; r=js(z,p)
    if not r:return {"missing":True}
    f=r.get("playbackFailure") or {}; png=[]
    references={v for o in walk(r) for v in o.values() if digest_field(v)}
    for n in z.namelist():
        if re.fullmatch(r"public/historical-replay/replay-(?:r2-)?L[123]-(?:3d|graph|table)[.]png",n):
            if z.getinfo(n).file_size>8<<20:raise ValueError("oversized image")
            png.append([n.rsplit("/",1)[1],sha(z.read(n)) in references])
    def speed(v):return number(v) if number(v) is not None else enum(v,{"0.25x","0.5x","1x","2x","4x","8x","0.25","0.5","1","2","4","8"})
    return {"completed":r.get("completed") if type(r.get("completed")) is bool else None,"activeCheck":label(r.get("activeCheck")),
            "failurePhase":label(f.get("phase")),"failureClass":enum(f.get("errorType"),TYPES),"pngs":png,
            "speeds":[[speed(i.get("speed")),[number(fact.get("seq")) for fact in (i.get("facts") or [])[:80] if isinstance(fact,dict)]] for i in (r.get("speeds") or [])[:12] if isinstance(i,dict)],
            "attempts":[[speed(i.get("speed")),[speed(v) for v in i["options"][:12]] if isinstance(i.get("options"),list) else None] for i in (r.get("playbackAttempts") or [])[:12] if isinstance(i,dict)],
            "levels":[[enum(i.get("level"),{"L1","L2","L3"}),number(i.get("repetition"))] for i in (r.get("spatial") or [])[:24] if isinstance(i,dict)]}

def summarize(z,name):
    if name=="installed-mcp-branches-raw":
        idx=js(z,"observed/index.json")
        return {"cases":{k:{"status":enum(idx["cases"][k].get("status"),STATUS),"details":failure(idx["cases"][k])} for k in ("MC-09","MC-10")}}
    if name=="installed-office-mcp-verdict":
        r=js(z,"installed-office-mcp.json")
        return {"agentNativeMcp":[failure(x) for x in (r.get("completed") or r.get("verified") or []) if x.get("phase")=="agentNativeMcp" and x.get("disposition")=="hold"]}
    r=js(z,"receipt.json"); rows=r.get("completed") or r.get("verified") or []
    d={"schema":label(r.get("schema")),"disposition":enum(r.get("disposition"),STATUS),"receiptPresent":bool(r),"receipt":failure(r),
       "runtimeMatches":r.get("runtimeSha256")==RUNTIME,"generationMatches":r.get("generation")==GEN,
       "stages":[progress(x) for x in rows[:200] if isinstance(x,dict)]}
    if "experiment" in name:
        try: d["historical"]=replay(z)
        except (KeyError,ValueError,TypeError,AttributeError) as e: d["historical"]={"summaryError":type(e).__name__}
    if "repair" in name:
        for lname in ("supervisor.log","reviewer-control.log"):
            if lname not in z.namelist() or z.getinfo(lname).file_size>524288:continue
            log=z.read(lname).decode(errors="replace")
            d[lname+"SourceFrames"]=[[base,int(line)] for base,line in re.findall(r'File "(?:[^"\n]*/)?([A-Za-z0-9_.-]+[.]py)", line ([0-9]{1,6})',log) if base in FILES][-14:]
    return d

errors=0
for name,ident,size,digest in PINS:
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
