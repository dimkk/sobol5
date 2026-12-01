"""Twice read the existing private Actions ZIPs and report only allowlisted diagnostic fields."""
import ast
import hashlib
import json
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
Q = json.loads((HERE / "request.json").read_text())
RUN, SOURCE = Q["run"], Q["source"]
API = "repos/dimkk/sobol5"

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def get(path, pages=False):
    cmd = ["gh","api","--method","GET"]
    if pages:
        cmd += ["--paginate","--slurp"]
    return json.loads(subprocess.check_output([*cmd,path]))

PATTERN = re.compile(Q["filter"])
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,100}")
SCHEMA_KEYS = set("status state result outcome conclusion disposition ok success kind phase stage activeCase case caseId name scenario surface variant verdict reason error errorType type message where file line code errno exception invariant check checked checks observed expected completed verified failure failures errors currentPhase lastPhase lastCompletedPhase procedures procedure operation client artifact statusCode expectedStatus actualStatus assertion failureCode firstFailure sourceFile sourceLine finalStatus stoppedAt process exitCode cases reached passed failed identified exactTextMatch phaseName grade metric label".split())
NUM_KEYS = set("line sourceLine exitCode statusCode expectedStatus actualStatus sent completed nonSuccessExits applicationRefusals disconnectedBeforeExit outstanding mean max p50 p95 p99 samples medianWriterOverheadPct scheduled successful skipped throughputPerSecond observedCut renderedCut commitSeq rev seq".split())
PROFILE_KEYS = NUM_KEYS | set("clients client slowed phases phase procedures procedure roundTripMs firstCompleted observedCut renderedCut lastRenderedCut lastObservedCut latestObserved latestRendered".split())
CANNED = {"No such file or directory", "Permission denied", "Operation not permitted", "Connection refused", "Address already in use", "timed out", "TimeoutError", "FileNotFoundError", "ENOENT", "EACCES", "ECONNREFUSED", "NOT_FOUND", "FAIL", "PASS", "PASS_MEASURED", "HOLD", "not_run", "offline runtime ended or timed out before grade-a", "offline runtime ended or timed out before grade-b", "installed verifier returned HOLD"}
SAFE_EXEC = set("sh bash env node python python3 sobol sobol-cli codex t3 t3code git chmod mount unshare unprivileged-child setsid sudo timeout cp mkdir exec execve open openat chdir stat lstat unlink spawn posix_spawn subprocess.Popen".split())
source_names = set()
symbols = set()
phrases = set(CANNED)
for f in Path("subject").rglob("*"):
    if not f.is_file() or f.suffix not in {".py", ".sh", ".ts", ".tsx", ".mjs", ".js", ".yml", ".yaml", ".json"} or f.stat().st_size > 1000000:
        continue
    source_names.add(f.name)
    if f.suffix == ".json" or any(p in {"fixtures","fixtures-data","node_modules",".git"} for p in f.parts):
        continue
    code = f.read_text(errors="replace")
    symbols.update(re.findall(r"(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9_.-]{1,70}(?![A-Za-z0-9_.-])", code))
    if f.suffix == ".py":
        try:
            parts = [n.value for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Constant) and isinstance(n.value,str)]
        except SyntaxError:
            parts = []
    else:
        parts = re.findall(r"""(?:"([^"\n]{5,240})"|'([^'\n]{5,240})')""", code)
        parts = [a or b for a,b in parts]
    for part in parts:
        if IDENT.fullmatch(part):
            symbols.add(part)
phrases.update(("unexpected product database for independent signing", "identity differs from its observed terminal native run", "reviewer could not verify the issued product, input, criteria, plan or settled workspace", "independent native artifact observation differs from transferred source", "native approval does not identify the exact running producer attempt", "native approval does not identify the exact bounded fixture command", "installed T3 registry did not expose the selected stock deterministic model", "the canonical T3 work order failed following admission", "native attempt did not reach matching terminal run, attempt and Sobol budget settlement", "scoped T3 work failed before a fresh bound activation was observed", "work order requested an unplanned or repeated native permission"))
phrase_index = {}
for phrase in phrases:
    first = re.search(r"[A-Za-z][A-Za-z0-9_]*", phrase)
    if first:
        phrase_index.setdefault(first.group().lower(), set()).add(phrase)

def sha(b):
    return hashlib.sha256(b).hexdigest()

def pub(v):
    return isinstance(v,str) and IDENT.fullmatch(v) and (v in symbols or v in CANNED or v in source_names or bool(re.fullmatch(r"(?:[A-Z]+[_A-Z0-9]{2,55}|OF-[0-9]{2}|LIFE-[0-9]{2})",v)))

def matches(v):
    words = {s.lower() for s in re.findall(r"[A-Za-z][A-Za-z0-9_]*",v)}
    candidates = set().union(*(phrase_index.get(w,set()) for w in words))
    return sorted((p for p in candidates if p in v),key=lambda p:(-len(p),p))[:4]

def safe_message(v):
    out = {"sha256":sha(v.encode())}
    known = matches(v)
    if known:
        out["recognized"] = known
    codes = sorted({s for s in re.findall(r"\b(?:[A-Z][A-Z_]{3,48}|[A-Z][A-Za-z0-9]{3,55}(?:Error|Exception))\b",v) if pub(s)})
    if codes:
        out["codes"] = codes[:8]
    frames = [(f,int(l)) for f,l in re.findall(r'([A-Za-z0-9_.-]+\.(?:py|ts|sh|mjs))(?::|["\x27], line )([0-9]+)',v) if f in source_names]
    if frames:
        out["frames"] = frames[-4:]
    return out

def profile(v):
    if isinstance(v,list):
        return [profile(i) for i in v[:100]]
    if isinstance(v,dict):
        return {k:profile(val) for k,val in v.items() if k in PROFILE_KEYS or (k in symbols and "cut" in k.lower())}
    if isinstance(v,(int,float,bool)) or v is None:
        return v
    return v if pub(v) else None

def diagnostic(v, parent="", depth=0):
    if depth > 12:
        return None
    if isinstance(v,list):
        vals=[]
        for i in v[:110]:
            x=diagnostic(i,parent,depth+1)
            if x is not None and x not in vals:
                vals.append(x)
        return vals or None
    if isinstance(v,dict):
        vals={}
        for k,w in v.items():
            if k == "browserRpcProfile":
                vals[k]=profile(w)
            elif k in {"signature", "body", "payload","keys","challenge","input","output","graph","entities","events","args","arguments","annotations","metadata","stdout","stderr","raw","environment","proofs","history","values","artifactBytes","data","content","sourceBytes"}:
                continue
            elif k in SCHEMA_KEYS or k in NUM_KEYS or (isinstance(w,(dict,list)) and (k in symbols or re.fullmatch(r"[A-Z]{2,12}-[0-9]{2}",k))):
                val=diagnostic(w,k,depth+1)
                if val is not None:
                    vals[k]=val
        return vals or None
    if isinstance(v,bool):
        return v if parent in SCHEMA_KEYS or parent in NUM_KEYS else None
    if isinstance(v,(int,float)):
        return v if parent in NUM_KEYS else None
    if not isinstance(v,str) or parent not in SCHEMA_KEYS:
        return None
    if pub(v):
        return v
    if parent in {"file","sourceFile","where"} and Path(v).name in source_names:
        return Path(v).name
    if parent in {"error","reason","message","failure","exception","assertion"}:
        return safe_message(v[:16000])
    return None

def inspect_supervisor(data):
    lines=data.decode(errors="replace").splitlines()
    out=[]
    for i,line in enumerate(lines):
        if "No such file or directory" not in line:
            continue
        neighborhood="\n".join(lines[max(0,i-2):i+1])
        words=re.findall(r"[a-zA-Z0-9_.-]+",neighborhood)
        names=[w for w in words if w in SAFE_EXEC or w in source_names]
        recognized=matches(line)
        out.append({"marker":"No such file or directory","basenameOrSyscall":list(dict.fromkeys(names))[-10:],
                    "knownPhase":[p for p in ("grade-a","grade-b","supervisor","receiver","bootstrap","reviewer","stage","start") if p in neighborhood],
                    "knownMessage":recognized})
    return out[:8]

def inspect(item,path):
    members=[]
    info={}
    with zipfile.ZipFile(path) as z:
        for zi in z.infolist():
            if zi.is_dir() or zi.file_size>128<<20:
                continue
            bn=Path(zi.filename).name
            # A member path may contain caller-owned names. Expose only static source names and known public filenames.
            if not (bn in source_names or bn in symbols or bn.rsplit(".",1)[0] in symbols or re.fullmatch(r"(?:public|supervisor|receipt|verdict|worker|delivery|report|trace|replay|grade-[ab]|office-(?:pressure|visual)|installed-native-physical)(?:[-.](?:result|report|receipt|verdict|proof|observation|timestamp|frame|[0-9]+))*\.(?:json|png|log|webm|txt)",bn) or
                    (item["name"]=="installed-office-browser-timestamp" and re.fullmatch(r"(?:[a-z][a-z0-9_-]{0,55}|[a-f0-9]{64})\.(?:json|png|log|webm|txt)",bn))):
                name="member-sha256-"+sha(zi.filename.encode())[:16]
            else:
                name=bn
            with z.open(zi) as stream:
                digest=hashlib.sha256()
                while chunk:=stream.read(1<<20):
                    digest.update(chunk)
            members.append({"name":name,"bytes":zi.file_size,"sha256":digest.hexdigest()})
            if zi.file_size > 2<<20:
                continue
            if bn.endswith(".json") and (len(members)<160 or "pressure" in bn):
                try:
                    val=json.loads(z.read(zi))
                except (ValueError,UnicodeError):
                    continue
                found=diagnostic(val)
                if found is not None:
                    info.setdefault(name,[]).append(found)
            elif bn in {"supervisor.log","reviewer-control.log","worker.log"}:
                value=z.read(zi)
                message=safe_message(value.decode(errors="replace")[-32000:])
                info.setdefault(name,[]).append({"failure":message,"ENOENT":inspect_supervisor(value)})
    return {"members":members,"public":info}

def index(run,source):
    official = get(f"{API}/actions/runs/{run}")
    require(official["head_sha"]==source and official["run_attempt"]==1, "wrong upstream producer")
    pages=get(f"{API}/actions/runs/{run}/artifacts?per_page=100", pages=True)
    return official,{a["id"]:a for page in pages for a in page["artifacts"]}

def verify(pin,inventory,run,source):
    ident,name,size,digest=pin
    a=inventory[ident]
    require(not a["expired"] and [a["id"],a["name"],a["size_in_bytes"],a["digest"]]==[ident,name,size,"sha256:"+digest]
            and a["workflow_run"]["id"]==run and a["workflow_run"]["head_sha"]==source,"wrong immutable ZIP")
    return a

def read_original(a,path):
    path.write_bytes(subprocess.check_output(["gh","api","--method","GET","-H","Accept: application/vnd.github+json",f"{API}/actions/artifacts/{a['id']}/zip"]))
    require(path.stat().st_size==a["size_in_bytes"] and sha(path.read_bytes())==a["digest"][7:],"Actions byte mismatch")

def main(work):
    official,inventory=index(RUN,SOURCE)
    require(official["head_branch"]=="qualification/offline-bundle","wrong product branch")
    for pin in Q["pins"]:
        verify(pin,inventory,RUN,SOURCE)
    selected=sorted((v for v in inventory.values() if PATTERN.fullmatch(v["name"])), key=lambda a:(0 if a["name"] in ("installed-office-mcp-verdict","installed-native-physical","h2-installed-repair-api-1","installed-office-browser-pressure") else 1,a["name"]))
    h=Q["separateSupervisor"]
    _,old=index(h["run"],h["source"])
    historical={}
    for pin in h["pins"]:
        a=verify(pin,old,h["run"],h["source"])
        path=work/(str(a["id"])+".zip")
        read_original(a,path)
        with zipfile.ZipFile(path) as z:
            item={}
            for name in ("supervisor.log","reviewer-control.log"):
                if name not in z.namelist():
                    continue
                raw = z.read(name)
                content=raw.decode(errors="replace")
                item[name]={"ENOENT":inspect_supervisor(raw),"known":matches(content),
                            "frames":[[f,int(l)] for f,l in re.findall(r'File "[^"\\n]*/([A-Za-z0-9_]+[.]py)", line ([0-9]+)',content) if f in source_names or f=="subprocess.py"][-20:],
                            "classes":sorted({v for v in re.findall(r'\\b[A-Z][A-Za-z0-9]+(?:Error|Exception)\\b',content) if v in symbols or v in CANNED})}
            historical[str(a["id"])]=item
    print("H2_SEPARATE_SUPERVISOR",h["source"],h["run"],json.dumps(historical,sort_keys=True),flush=True)
    rows=[]
    for a in selected:
        pin=[a["id"],a["name"],a["size_in_bytes"],a["digest"][7:]]
        verify(pin,inventory,RUN,SOURCE)
        path=work/(str(a["id"])+"-"+a["name"]+".zip")
        read_original(a,path)
        second=work/"original-second.zip"
        read_original(a,second)
        require(path.read_bytes()==second.read_bytes(),"different bytes on repeat read")
        row={"id":a["id"],"name":a["name"],"bytes":path.stat().st_size,"sha256":a["digest"][7:]}
        public=inspect(row,path)
        print("H2_ORIGINAL",json.dumps(row,sort_keys=True),flush=True)
        if a["name"] in {"installed-office-browser-timestamp","installed-office-mcp-verdict","installed-native-physical","installed-office-browser-pressure","installed-office-browser-visual"}:
            print("H2_INVENTORY",a["name"],json.dumps(public["members"],separators=(",",":"))[:14000],flush=True)
        for member,detail in public["public"].items():
            print("H2_DIAGNOSTIC",a["name"],member,json.dumps(detail,sort_keys=True,separators=(",",":"))[:32000],flush=True)
        rows.append(row)
        path.unlink()
        second.unlink()
    expected={"installed-office-mcp-verdict","installed-native-physical","installed-office-browser-pressure","installed-office-browser-visual"}
    for surface in ("api","office","mcp"):
        expected.add("h2-installed-repair-"+surface+"-1")
        for role in ("donor","receiver"):
            expected.add(f"h2-installed-{surface}-{role}-1")
    missing=sorted(expected-{r["name"] for r in rows})
    state="incomplete" if missing or official["status"]!="completed" else "captured"
    print("H2_EARLY_END",state,json.dumps(missing),flush=True)

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
