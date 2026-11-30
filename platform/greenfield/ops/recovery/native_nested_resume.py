"""Exercise the compiled stock Code Mode parent and its immediate, independently received HTTP response."""
import argparse
import base64
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time
import urllib.request
from uuid import uuid4

from native_admission_smoke import PROTOCOL, Receiver, signed_marker
from native_inference import deterministic_provider
from runtime_health import port, stop


SERVICE = "t3-code-qualification"


class ResumePeer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_error(405)

    def do_POST(self):
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = message["method"]
        if method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            result = {"protocolVersion":message["params"]["protocolVersion"], "capabilities":{"tools":{}},
                      "serverInfo":{"name":SERVICE,"version":"1"}}
        elif method == "tools/list":
            result = {"tools":[{"name":"sobol_scope_resume","description":"Resume the assigned scope",
                                "inputSchema":{"type":"object","properties":{"requestId":{"type":"string"}},
                                               "required":["requestId"]}}]}
        elif method == "tools/call":
            params = message["params"]
            if params["name"] != "sobol_scope_resume" or params["arguments"] != self.server.command:
                self.send_error(400)
                return
            self.server.invocations.append(params["arguments"])
            result = {"content":[{"type":"text","text":json.dumps(self.server.receipt)}],
                      "structuredContent":self.server.receipt, "isError":False}
        else:
            result = {}
        raw = json.dumps({"jsonrpc":"2.0","id":message["id"],"result":result}).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def listen(stack, handler):
    server = ThreadingHTTPServer(("127.0.0.1",0),handler)
    thread = threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    stack.callback(server.server_close)
    stack.callback(thread.join)
    stack.callback(server.shutdown)
    return server


def verify(binary, *, calibration=False):
    binary = Path(binary).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="sobol-nested-resume-") as home, contextlib.ExitStack() as stack:
        root = Path(home)
        signer, authority = root/"signer",root/"authority"
        authority.mkdir(mode=0o700)
        subprocess.run(["openssl","genpkey","-algorithm","ed25519","-out",signer],check=True)
        public = subprocess.check_output(["openssl","pkey","-in",signer,"-pubout","-outform","DER"])
        peer = listen(stack,ResumePeer)
        receiver = listen(stack,Receiver)
        receiver.observe = lambda: None
        address = f"http://127.0.0.1:{receiver.server_port}"
        seen = []

        def script(request, ordinal):
            case = receiver.case
            if len(case["posts"]) > 1:
                issuer,last = request["messages"][-2:]
                calls = [call for call in issuer.get("tool_calls",[]) if call.get("id")==last.get("tool_call_id")]
                if issuer.get("role")!="assistant" or len(calls)!=1 or calls[0]["function"]["name"]!="execute":
                    raise AssertionError("actual paid stock result has a different preceding issuer")
                seen.append({"case":case["name"],"role":last["role"],"callId":last.get("tool_call_id"),
                             "issuer":{"role":"assistant","toolName":"execute","id":calls[0]["id"],
                             "argumentsSha256":hashlib.sha256(calls[0]["function"]["arguments"].encode()).hexdigest()},
                             "content":last.get("content")})
                return None
            if "execute" not in {t["function"]["name"] for t in request.get("tools",[])}:
                raise AssertionError("stock OpenCode did not advertise its MCP Code Mode execute tool")
            command = json.dumps(peer.command,separators=(",",":"))
            code = (f'const matched=(await search("sobol_scope_resume")).items.filter(i=>i.path==='
                    f'{json.dumps(f"tools[{json.dumps(SERVICE)}].sobol_scope_resume")});'
                    'if(matched.length!==1)throw Error("missing fixed native peer");'
                    f'const returned=await tools[{json.dumps(SERVICE)}].sobol_scope_resume({command});'
                    'function observed(v){if(typeof v==="string"){try{return observed(JSON.parse(v));}catch{return;}}'
                    'if(!v||typeof v!=="object")return;if(v.schemaVersion==="sobol.office-mcp.v1"&&v.operationId)return v;'
                    'for(const x of Object.values(v)){const r=observed(x);if(r)return r;}}'
                    'const result=observed(returned);if(!result)throw Error("missing original application result");')
            tail = ('return result;' if case["name"]=="unchanged" else 'return {...result,commitSeq:999};')
            return {"name":"execute","arguments":{"code":code+tail}}

        provider = stack.enter_context(deterministic_provider(secrets.token_hex(16),reply_to_request=script))
        provider_id, model_id = provider.selection.split("/",1)
        options = provider.config["providers"][provider_id]
        receiver.downstream = options["settings"]["baseURL"]
        options["settings"]["baseURL"] = address+"/v1"
        provider.config["compaction"] = {"auto":False,"background":False}
        provider.config["mcp"] = {SERVICE:{"type":"remote","url":f"http://127.0.0.1:{peer.server_port}/mcp",
                                          "oauth":False,"codemode":True}}
        password = secrets.token_hex(24)
        service_port = port()
        env = {"PATH":os.defpath,"HOME":home,"LANG":"C.UTF-8","CI":"1","NO_PROXY":"127.0.0.1,localhost",
               "OPENCODE_DISABLE_MODELS_FETCH":"1","OPENCODE_DISABLE_AUTOUPDATE":"1","OPENCODE_DISABLE_FFF":"1",
               "OPENCODE_CONFIG_CONTENT":json.dumps(provider.config),"OPENCODE_PASSWORD":password,
               "SOBOL_NATIVE_ADMISSION_DIR":str(authority),"SOBOL_NATIVE_ADMISSION_PUBLIC_KEY":base64.b64encode(public).decode(),
               **{"XDG_"+k+"_HOME":home+"/"+k.lower() for k in ("CONFIG","DATA","CACHE","STATE")}}
        log = stack.enter_context(tempfile.TemporaryFile())
        process = subprocess.Popen([binary,"serve","--hostname=127.0.0.1","--port="+str(service_port)],cwd=home,
                                   env=env,stdout=log,stderr=log,start_new_session=True)
        stack.callback(stop,process)
        auth = "Basic "+base64.b64encode(("opencode:"+password).encode()).decode()

        def api(path, body=None):
            request = urllib.request.Request(f"http://127.0.0.1:{service_port}"+path,
                       data=None if body is None else json.dumps(body).encode(),
                       headers={"Authorization":auth,"Content-Type":"application/json"})
            with urllib.request.urlopen(request,timeout=45) as response:
                raw = response.read()
                return json.loads(raw) if raw else None

        for _ in range(150):
            if process.poll() is not None:
                raise RuntimeError("native stock server exited")
            try:
                info = api("/api/info")
                break
            except OSError:
                time.sleep(.1)
        else:
            raise TimeoutError("native stock server did not start")
        if not Path(f"/proc/{info['pid']}/exe").samefile(binary) or json.loads((authority/"ready.json").read_bytes())!={"protocol":PROTOCOL}:
            raise AssertionError("native stock server did not attest readiness for this executable")
        observations = []
        for name in ("unchanged","altered"):
            case = receiver.case = {"name":name,"workOrderId":"worker-"+name,"bearer":secrets.token_hex(32),
                                    "events":[],"posts":[],"toolResult":False}
            model = {"providerID":provider_id,"id":model_id}
            session = api("/api/session",{"model":model})["data"]["id"]
            peer.command={"requestId":str(uuid4())}
            peer.receipt={"schemaVersion":"sobol.office-mcp.v1","requestId":peer.command["requestId"],"operationId":str(uuid4()),
                          "status":"accepted","error":None,"commitSeq":37,"audit":{"channel":"mcp","operation":"scope.resume",
                          "causationRequestId":peer.command["requestId"]}}
            peer.invocations=[]
            signed_marker(signer,authority,{"protocol":PROTOCOL,"mode":"managed","rootSession":session,
                          "turnAttempt":str(uuid4()),"workOrderId":case["workOrderId"],"generation":1,"model":provider.selection,
                          "endpoint":address+"/api/sobol/v1/admit","bearer":case["bearer"],"maxWallMs":10000,"officeMcpServer":SERVICE})
            api("/api/session/"+session+"/prompt",{"text":provider.prompt})
            api("/api/experimental/session/"+session+"/wait",{})
            reserves = [e["request"] for e in case["events"] if e["action"]=="reserve"]
            settlements = [e["request"] for e in case["events"] if e["action"]=="settle"]
            tail = [row for row in seen if row["case"]==name]
            if len(peer.invocations)!=1 or not reserves or reserves[0].get("completedOfficeOperations"):
                raise AssertionError(f"{name}: stock signed MCP invocation count {len(peer.invocations)}, reserves {len(reserves)}, physical POSTs {len(case['posts'])}")
            next_result = tail[0] if len(tail) == 1 else {}
            content = next_result.get("content")
            actual = json.loads(content) if isinstance(content,str) else None
            expected_operation = [peer.receipt["operationId"]]
            bound = (len(reserves)==len(settlements)==2 and
                     all(row.get("completedOfficeOperations")==expected_operation for row in (reserves[1],settlements[1])))
            if case.get("leaked") or case["posts"] != [row["bodyDigest"] for row in reserves] or case["posts"] != [row["bodyDigest"] for row in settlements]:
                raise AssertionError("independent physical bytes differ from the stock signed reservations")
            matched = bound and next_result.get("role")=="tool" and next_result.get("callId") and actual==peer.receipt
            blocked = len(reserves)==len(settlements)==len(case["posts"])==1 and not tail
            retained = content if actual in (peer.receipt,{**peer.receipt,"commitSeq":999}) else None
            observations.append({"case":name,"mcpCalls":len(peer.invocations),"reserves":len(reserves),"settlements":len(settlements),
                                 "issuer":next_result.get("issuer"),"toolResult":retained,"registeredReceipt":peer.receipt,
                                 "secondReserveOperations":reserves[1].get("completedOfficeOperations",[]) if len(reserves)==2 else [],
                                 "secondSettleOperations":settlements[1].get("completedOfficeOperations",[]) if len(settlements)==2 else [],
                                 "rawPostSha256":case["posts"],"receivedToolCallId":next_result.get("callId"),
                                 "modelReceivedOriginalReceipt":actual==peer.receipt,"reserveAndSettlementBound":bound,
                                 "toolResultSha256":hashlib.sha256(content.encode()).hexdigest() if isinstance(content,str) else None,
                                 "matchedNativeReceipt":bool(matched),"blockedBeforeSecondReserve":blocked})
        passed = observations[0]["matchedNativeReceipt"] and observations[1]["blockedBeforeSecondReserve"]
        with binary.open("rb") as stream:
            binary_sha = hashlib.file_digest(stream,"sha256").hexdigest()
        result={"schema":"sobol.stock-nested-resume-transport.v1","binarySha256":binary_sha,"passed":passed,"cases":observations}
        if not passed and not calibration:
            raise AssertionError(json.dumps(result,sort_keys=True))
        return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("binary",type=Path)
    parser.add_argument("--calibration",action="store_true")
    args=parser.parse_args()
    result = verify(args.binary,calibration=True)
    print(json.dumps(result,sort_keys=True),flush=True)
    if not result["passed"] and not args.calibration:
        raise SystemExit(1)
