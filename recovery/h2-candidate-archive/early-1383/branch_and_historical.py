"""Read two pinned Actions originals in memory and emit public diagnostic fields."""
import ast
import gzip
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import zipfile

API = "repos/dimkk/sobol5"
SRC = "1383f934fe7ab6df323de1b5ab0a1fa44c2dfd6f"
REPLAY = "cd5b9724ba4a229e78af28f26d9f24f911132121"
HERE = Path("subject/platform/greenfield/qualification/handoff2")
PINS = (
    (15448145084, "installed-mcp-branches-raw", 74043,
     "6cc4663e33d90fc9f22d9b1968607da8dfd8fda9acb1b968989b4ba560478dc2", 46565145225, REPLAY),
    (15446613575, "h2-installed-experiment-1", 7013768,
     "b9acaeaa6ca8901d0bb39bd4a55a156be6856bd1aecd77223c8a8d9598877e30", 46563230153, SRC),
)
SUBJECT = {"generation":"68ba1fd705328297a1321b829d4ffd85f21173d86048464783244807c24d804b",
           "runtimeSha256":"ffcd8ea6cb8614911ed357be7fa44cce9531628779fbcfd85baef986bd9d0b35"}

def require(ok, label):
    if not ok:
        raise ValueError(label)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def out(label, obj):
    print(label, json.dumps(obj, sort_keys=True, separators=(",",":")), flush=True)

def get(path):
    return subprocess.check_output(["gh","api","--method","GET","-H","Accept: application/vnd.github+json",API+"/"+path])

def pinned(pin):
    ident,name,size,digest,run,head = pin
    m = json.loads(get("actions/artifacts/%d" % ident))
    require((m["id"],m["name"],m["size_in_bytes"],m["digest"],m["workflow_run"]["id"],
             m["workflow_run"]["head_sha"],m["expired"]) ==
            (ident,name,size,"sha256:"+digest,run,head,False), "immutable original metadata differs")
    data = get("actions/artifacts/%d/zip" % ident)
    require(len(data)==size and sha(data)==digest, "immutable original bytes differ")
    out("PINNED_ORIGINAL", {"id":ident,"bytes":size,"sha256":digest,"run":run,"head":head})
    return zipfile.ZipFile(io.BytesIO(data))

def checked_read(z, filename, limit):
    details = z.getinfo(filename)
    require(details.file_size <= limit, "member exceeds limit")
    return z.read(details)

def branch(z):
    index = json.loads(checked_read(z,"observed/index.json",1<<20))
    require(index["subject"]==SUBJECT and index["schema"]=="sobol.installed-mcp-cases.v1","wrong MCP subject")
    checks = {}
    code_fields = set()
    for filename in ("mcp_receiver_branches.py","installed_mcp_cases.py","mcp_receiver_evidence.py","office_mcp_scenario.py","native_mcp.py"):
        body = (HERE/filename).read_bytes()
        require(index["verifierFiles"][filename]==sha(body),"wrong MCP verifier")
        for node in ast.walk(ast.parse(body)):
            if isinstance(node, ast.Subscript) and isinstance(node.slice,ast.Constant) and isinstance(node.slice.value,str):
                code_fields.add(node.slice.value)
            if isinstance(node,ast.Call) and getattr(node.func,"id",None) in {"require","ensure","AssertionError","RuntimeError","ValueError","ProtocolFailure","TimeoutError"}:
                for arg in node.args:
                    if isinstance(arg,ast.Constant) and isinstance(arg.value,str):
                        checks.setdefault(arg.value,[]).append([filename,arg.lineno])
    catalog_file = HERE/"contracts/mcp-tool-catalog.v1.json"
    require(sha(catalog_file.read_bytes())==index["verifierFiles"]["contracts/mcp-tool-catalog.v1.json"],"wrong MCP catalog")
    ops = json.loads(catalog_file.read_bytes())["operations"]
    tools = {o["mcpName"]:o["operation"] for o in ops}
    operations = set(tools.values())
    schema = json.loads((HERE/"contracts/sobol-office-mcp-v1.schema.json").read_bytes())
    codes = set(schema["$defs"]["ErrorCode"]["enum"])
    error_types = {"HTTPError","ProtocolFailure","AssertionError","ValueError","RuntimeError","KeyError","CalledProcessError","TimeoutError"}
    command_states = {"accepted","running","succeeded","failed","denied","cancelled","rejected"}
    valid_actions = {"native.owner-rpc","mcp.tools/call","native.owner-http.grant"}
    for case in ("MC-10","MC-09"):
        entry = index["cases"][case]
        state = entry["status"]
        require(state in {"PASS","FAIL","PARTIAL","NOT_RUN"},"unrecognized case state")
        message = entry.get("reason","")
        info = {"case":case,"state":state,"observations":entry.get("observations",0)}
        if message:
            info["reasonSha256"] = sha(message.encode())
            info["sourceAssertionLocations"] = checks.get(message, [])
            info["codes"] = sorted(set(re.findall(r"(?<![A-Z_])[A-Z][A-Z_]{3,48}(?![A-Z_])",message)) & codes)
            info["httpStatuses"] = re.findall(r"HTTP Error ([45][0-9][0-9])\b",message)
            if message.startswith("'") and message.endswith("'") and message[1:-1] in code_fields:
                info["missingSourceKey"] = message[1:-1]
        if "evidence" in entry:
            require(entry["evidence"]==case+".json.gz","wrong MCP member")
            compressed = checked_read(z,"observed/"+entry["evidence"],1<<20)
            require(sha(compressed)==entry["sha256"],"wrong MCP member digest")
            with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as d:
                plain = d.read((2<<20)+1)
            require(len(plain)<=2<<20,"MCP journal exceeds limit")
            rows = json.loads(plain)
            require(len(rows)==info["observations"],"MCP observation count differs")
            sequence = []
            model = None
            for ordinal,row in enumerate(rows,1):
                act = row["action"]
                facts = {"n":ordinal,"action":act if act in valid_actions else "other"}
                request = row.get("request",{})
                result = row.get("response")
                error = row.get("error",{})
                if error.get("type") in error_types:
                    facts["errorClass"] = error["type"]
                if act=="native.owner-http.grant":
                    perms = request.get("permissions",[])
                    model = next((p.removeprefix("sobol:model:select:") for p in perms if re.fullmatch(r"sobol:model:select:t3\.[0-9a-f]{64}",p)),None)
                    facts["requestedModel"] = bool(model)
                if act=="native.owner-rpc":
                    op = request.get("payload",{}).get("operation")
                    if op in operations:
                        facts["operation"] = op
                    if isinstance(result,dict) and result.get("_tag") in {"Success","Failure"}:
                        facts["rpcStatus"] = result["_tag"]
                if act=="mcp.tools/call" and request.get("name") in tools:
                    facts["operation"] = tools[request["name"]]
                if isinstance(result,dict):
                    if result.get("status") in command_states:
                        facts["commandStatus"] = result["status"]
                    for container in (result,result.get("error"),result.get("failure"),result.get("cause")):
                        if isinstance(container,dict) and isinstance(container.get("code"),str) and container["code"] in codes:
                            facts["errorCode"] = container["code"]
                    if facts.get("operation")=="capabilities.get" and isinstance(result.get("data"),dict):
                        data = result["data"]
                        facts["grantedModelVisible"] = bool(model and model in data.get("allowedModelIds",[]))
                        facts["resumeVisible"] = "scope.resume" in data.get("availableOperations",[])
                sequence.append(facts)
            info["tail"] = sequence[-12:]
        out("MCP_CRITERION",info)

def experiment(z):
    shot = re.compile(r"replay-(?:(?:r2-)?L[123]-(?:3d|graph|table)|speed-(?:1|4|10))")
    active = re.compile(r"(?:L[123]\.(?:open|spatial|graph|table|spatial-return)|playback\.(?:1|4|10))")
    reports = []
    for item in z.infolist():
        member = PurePosixPath(item.filename)
        if member.parent.name=="historical-replay" and member.name=="office-historical-replay.json":
            reports.append(member)
    out("E2E_HISTORICAL_REPORT_COUNT",len(reports))
    if not reports:
        pictures = []
        for item in z.infolist():
            member = PurePosixPath(item.filename)
            if member.parent.name=="historical-replay" and member.suffix==".png" and shot.fullmatch(member.stem):
                pictures.append([member.name,item.file_size])
        out("E2E_HISTORICAL_PNGS",sorted(pictures)[:21])
    for member in reports:
        data = json.loads(checked_read(z,str(member),1<<20))
        require(data.get("schema")=="sobol.office-historical-replay.v1","wrong historical replay schema")
        shots = [r["name"] for r in data["shots"] if isinstance(r.get("name"),str) and shot.fullmatch(r["name"])]
        pictures = []
        for item in z.infolist():
            p = PurePosixPath(item.filename)
            if p.parent==member.parent and p.suffix==".png" and shot.fullmatch(p.stem):
                pictures.append([p.name,item.file_size])
        stage = data.get("activeCheck")
        out("E2E_HISTORICAL_PHASE",{"activeCheck":stage if isinstance(stage,str) and active.fullmatch(stage) else None,
            "completed":data.get("completed") is True,"repetitions":len(data["repetitions"]),
            "levelsPerRepetition":[len(r["levels"]) for r in data["repetitions"][:2]],"shotNames":shots[:21],"pngBytes":sorted(pictures)[:21]})

if __name__=="__main__":
    with pinned(PINS[0]) as z:
        branch(z)
    with pinned(PINS[1]) as z:
        experiment(z)
