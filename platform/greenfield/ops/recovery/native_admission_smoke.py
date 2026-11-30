"""Exercise signed session admission with the compiled native serve process and a loopback provider."""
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
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

import native_inference
from recovery import digest
from runtime_health import port, stop

PROTOCOL = "sobol.native-physical.v1"
CASES = ("ordinary", "tampered", "missing", "denied", "non200", "malformed", "mismatch",
         "two-steps", "second-denied", "retry", "settle-failed", "subagent")


REQUEST_FIELDS = ("attemptID", "logicalID", "turnAttempt", "rootSession", "sessionID", "model", "endpoint",
                  "requestKind", "bodyDigest", "maxInputTokens", "maxOutputTokens", "maxWallMs", "inputTokens", "outputTokens")
ACK_FIELDS = ("allowed", "workOrderId", "generation", "attemptID", "logicalID", "bodyDigest", "turnAttempt")


def public_case(case):
    events = []
    for event in case["events"]:
        item = {key:event[key] for key in ("action", "digest", "wireBytes", "response") if key in event}
        if "request" in event:
            item["request"] = {key:event["request"][key] for key in REQUEST_FIELDS if key in event["request"]}
        events.append(item)
    return {"case":case["name"], "workOrderId":case["workOrderId"], "generation":1,
            "rootSession":case.get("rootSession"), "exercisedSession":case.get("session"),
            "nativeWaitCompleted":case.get("waitCompleted",False), "events":events, "posts":list(case["posts"]),
            "reserves":[e["request"]["attemptID"] for e in events if e["action"]=="reserve"],
            "settlements":[e["request"]["attemptID"] for e in events if e["action"]=="settle"]}


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, data, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        state = self.server.case
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if state["bearer"].encode() in raw:
            state["leaked"] = True
            return self.reply(403, b'{}')
        if self.path == "/api/sobol/v1/admit":
            if self.headers.get("Authorization") != "Bearer " + state["bearer"]:
                return self.reply(403, b'{}')
            body = json.loads(raw)
            if body["kind"] not in ("office.model.reserve", "office.model.settle"):
                return self.reply(400, b'{}')
            action = body["kind"].rsplit(".", 1)[1]
            event = {"action":action,"request":body}
            state["events"].append(event)
            expected = {name:body[name] for name in ("attemptID", "logicalID", "bodyDigest", "turnAttempt")}
            expected.update(allowed=True, workOrderId=state["workOrderId"], generation=1)

            def decision(status, raw_ack):
                try:
                    parsed = json.loads(raw_ack)
                except ValueError:
                    parsed = None
                event["response"] = {"httpStatus":status,"bodySha256":hashlib.sha256(raw_ack).hexdigest(),
                                     "jsonObject":isinstance(parsed,dict),"matchesExpected":parsed == expected,
                                     "ack":{k:parsed[k] for k in ACK_FIELDS if k in parsed} if isinstance(parsed,dict) else None}
                self.server.observe()
                return self.reply(status,raw_ack)
            case = state["name"]
            if action == "reserve":
                if case == "denied" or (case == "second-denied" and state["posts"]):
                    return decision(200, b'{"allowed":false}')
                if case == "non200":
                    return decision(503, b'{}')
                if case == "malformed":
                    return decision(200, b'{')
            if action == "settle" and case == "settle-failed":
                return decision(503, b'{}')
            ack = dict(expected)
            if case == "mismatch":
                ack["bodyDigest"] = "0" * 64
            return decision(200, json.dumps(ack).encode())

        if self.path != "/v1/chat/completions":
            return self.reply(404, b'{}')
        if any(state["bearer"] in v for v in self.headers.values()):
            state["leaked"] = True
            return self.reply(403, b'{}')
        digest = hashlib.sha256(raw).hexdigest()
        event = {"action":"post", "digest":digest, "wireBytes":len(raw)}
        state["events"].append(event)
        state["posts"].append(digest)
        if state["name"] == "retry" and len(state["posts"]) == 1:
            event["response"]={"httpStatus":429,"usage":None}
            self.server.observe()
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        # A real receiving service supplies native tool/usage frames. Only this
        # outer server's raw body counter measures sends from the compiled engine.
        request = urllib.request.Request(self.server.downstream + "/chat/completions", data=raw,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=20) as upstream:
            received = upstream.read()
            usage = None
            for line in received.splitlines():
                if line.startswith(b"data: {"):
                    frame = json.loads(line[6:])
                    if frame.get("usage"):
                        usage = {k:frame["usage"][k] for k in ("prompt_tokens","completion_tokens","total_tokens") if k in frame["usage"]}
            event["response"] = {"httpStatus":upstream.status,"usage":usage}
            self.server.observe()
            self.reply(upstream.status, received, upstream.headers["Content-Type"])


def signed_marker(private, path, body, tampered=False):
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    message = private.with_name("marker-to-sign")
    message.write_bytes(raw)
    signature = subprocess.check_output(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", private, "-in", message])
    if tampered:
        raw = raw.replace(b'"mode":"managed"', b'"mode":"ordinary"')
    name = "session-" + hashlib.sha256(body["rootSession"].encode()).hexdigest() + ".json"
    (path / name).write_text(json.dumps({"body": raw.decode(), "signature": base64.b64encode(signature).decode()}))


def check(case, child_id=None):
    name, events, posts = case["name"], case["events"], case["posts"]
    expected = {"ordinary": 1, "tampered": 0, "missing": 0, "denied": 0, "non200": 0,
                "malformed": 0, "mismatch": 0, "two-steps": 2, "second-denied": 1,
                "retry": 2, "settle-failed": 1}
    if case.get("leaked") or (len(posts) != expected[name] if name in expected else not posts):
        raise AssertionError(f"{name}: observed {len(posts)} physical provider sends")
    reserves = [entry["request"] for entry in events if entry["action"] == "reserve"]
    settlements = [entry["request"] for entry in events if entry["action"] == "settle"]
    if name in ("ordinary", "missing", "tampered"):
        if reserves or settlements:
            raise AssertionError(f"{name}: unexpected admission call")
    elif not reserves:
        raise AssertionError(f"{name}: no actual reserve exercise")
    else:
        records = {}
        approved = set()
        sent = []
        for entry in events:
            if entry["action"] == "reserve":
                req = entry["request"]
                if req["attemptID"] in records:
                    raise AssertionError(f"{name}: repeated reserve ID")
                records[req["attemptID"]] = req
                if entry["response"]["httpStatus"] == 200 and entry["response"]["matchesExpected"]:
                    approved.add(req["attemptID"])
            elif entry["action"] == "post":
                matches = [key for key,req in records.items() if key in approved and key not in sent and req["bodyDigest"] == entry["digest"]]
                if len(matches) != 1:
                    raise AssertionError(f"{name}: provider bytes lacked exactly one prior reserve")
                sent.append(matches[0])
            else:
                req = entry["request"]
                previous = records.get(req["attemptID"])
                if (req["attemptID"] not in sent or (req["inputTokens"], req["outputTokens"]) != (17, 5)
                        or any(req.get(k) != v for k,v in previous.items() if k != "kind")):
                    raise AssertionError(f"{name}: settlement identity or physical usage changed")
        if name == "two-steps" and (len(settlements) != 2 or len(set(posts)) != 2 or not case["toolResult"]):
            raise AssertionError("native tool call did not produce and settle two distinct physical bodies")
        if name == "second-denied" and (len(reserves) < 2 or len(settlements) != 1):
            raise AssertionError("the second physical invocation did not stop at admission")
        if name == "retry" and (len(settlements) != 1 or settlements[0]["attemptID"] != sent[1]):
            raise AssertionError("HTTP retry must use a new attempt and retain its first unknown liability")
        if name == "settle-failed" and (len(settlements) != 2 or len({s["attemptID"] for s in settlements}) != 1):
            raise AssertionError("lost settlement acknowledgement must retry that settlement only")
        if name == "subagent" and not any(s["sessionID"] == child_id for s in settlements):
            raise AssertionError("the delegated native session never settled a request against its root")
    return public_case(case)


def fixture_record(seed):
    if seed is None:
        seed = secrets.token_hex(16)
    if not isinstance(seed,str) or len(seed) != 32 or any(c not in "0123456789abcdef" for c in seed):
        raise ValueError("fixture seed must have exactly 32 lowercase hexadecimal digits")
    return {"fixtureSeed":seed,"fixtureSha256":digest(Path(native_inference.__file__).resolve()),
            "harnessSha256":digest(Path(__file__).resolve()),"caseOrder":list(CASES)}


def verify(binary, progress=None, fixture_seed=None):
    fixture = fixture_record(fixture_seed)
    binary = Path(binary).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="sobol-native-admission-") as temp, contextlib.ExitStack() as stack:
        area = Path(temp)
        private, control, project = area / "signer", area / "control", area / "project"
        control.mkdir(mode=0o700)
        project.mkdir()
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", private], check=True)
        public = subprocess.check_output(["openssl", "pkey", "-in", private, "-pubout", "-outform", "DER"])
        receiver = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        stack.callback(receiver.server_close)
        def respond(request, ordinal):
            case = receiver.case
            if case["name"] in ("two-steps", "second-denied") and len(case["posts"]) == 1:
                for declaration in request.get("tools", []):
                    fn = declaration["function"]
                    fields = set(fn["parameters"].get("properties", {}))
                    path = fields.intersection({"filePath","path","file_path","filename"})
                    if "write" in fn["name"].lower() and "content" in fields and len(path) == 1:
                        return {"name":fn["name"],"arguments":{path.pop():"result-"+case["name"],"content":"physical admission"}}
                raise AssertionError("native model was not offered the real filesystem tool")
            case["toolResult"] = any(m.get("role")=="tool" for m in request.get("messages", []))
            return None
        provider = stack.enter_context(native_inference.deterministic_provider(fixture["fixtureSeed"], reply_to_request=respond))
        provider_id, model_id = provider.selection.split("/", 1)
        config = provider.config["providers"][provider_id]
        receiver.downstream = config["settings"]["baseURL"]
        base = "http://127.0.0.1:" + str(receiver.server_port)
        config["settings"]["baseURL"] = base + "/v1"
        config["models"][model_id]["limit"].update(input=256,output=64)
        provider.config["compaction"] = {"auto":False,"background":False}
        thread = threading.Thread(target=receiver.serve_forever,daemon=True)
        thread.start()
        stack.callback(thread.join)
        stack.callback(receiver.shutdown)
        listen, password = port(), secrets.token_hex(32)
        env = {"PATH":os.defpath,"HOME":temp,"CI":"1","LANG":"C.UTF-8","NO_PROXY":"127.0.0.1,localhost",
               "XDG_CONFIG_HOME":temp+"/config","XDG_DATA_HOME":temp+"/data","XDG_CACHE_HOME":temp+"/cache","XDG_STATE_HOME":temp+"/state",
               "OPENCODE_DISABLE_MODELS_FETCH":"1","OPENCODE_DISABLE_AUTOUPDATE":"1","OPENCODE_DISABLE_FFF":"1",
               "OPENCODE_CONFIG_CONTENT":json.dumps(provider.config),"OPENCODE_PASSWORD":password,
               "SOBOL_NATIVE_ADMISSION_DIR":str(control),"SOBOL_NATIVE_ADMISSION_PUBLIC_KEY":base64.b64encode(public).decode()}
        log = stack.enter_context(tempfile.TemporaryFile())
        proc = subprocess.Popen([binary,"serve","--hostname=127.0.0.1","--port="+str(listen)],cwd=project,
                                env=env,stdout=log,stderr=log,start_new_session=True)
        stack.callback(stop,proc)
        local = "http://127.0.0.1:" + str(listen)
        auth = "Basic " + base64.b64encode(("opencode:"+password).encode()).decode()
        def api(path, payload=None):
            req = urllib.request.Request(local+path,headers={"Authorization":auth,"Content-Type":"application/json"},
                                         data=None if payload is None else json.dumps(payload).encode())
            with urllib.request.urlopen(req,timeout=45) as reply:
                raw = reply.read()
                return json.loads(raw) if raw else None
        for _ in range(150):
            if proc.poll() is not None: raise RuntimeError("compiled native serve process exited during readiness")
            try:
                info = api("/api/info")
                break
            except OSError: time.sleep(.1)
        else: raise TimeoutError("compiled native serve process did not become ready")
        if not Path(f"/proc/{info['pid']}/exe").samefile(binary):
            raise AssertionError("the listening native process is a different executable")
        if not (control/"ready.json").exists() or json.loads((control/"ready.json").read_bytes()) != {"protocol":PROTOCOL}:
            raise AssertionError("compiled native server did not advertise mandatory physical admission")
        observed = []
        receiver.observe = lambda: progress(observed,public_case(receiver.case)) if progress else None
        for name in CASES:
            case = receiver.case = {"name":name,"workOrderId":"work-"+name,"bearer":secrets.token_hex(32),
                                    "events":[],"posts":[],"toolResult":False}
            receiver.observe()
            model = {"providerID":provider_id,"id":model_id}
            root = api("/api/session",{"title":name,"model":model,"permissions":[{"action":"*","resource":"*","effect":"allow"}]})["data"]["id"]
            marker = {"protocol":PROTOCOL,"rootSession":root,"mode":"ordinary" if name=="ordinary" else "managed"}
            if marker["mode"]=="managed":
                marker.update(turnAttempt="attempt-"+name,workOrderId=case["workOrderId"],generation=1,model=provider.selection,
                              endpoint=base+"/api/sobol/v1/admit",bearer=case["bearer"],maxWallMs=10000)
            if name!="missing": signed_marker(private,control,marker,name=="tampered")
            session = api("/api/session",{"parentID":root,"model":model})["data"]["id"] if name=="subagent" else root
            case.update(rootSession=root,session=session)
            receiver.observe()
            if session!=root: api("/api/session/"+root+"/prompt",{"text":provider.prompt,"resume":False})
            api("/api/session/"+session+"/prompt",{"text":provider.prompt})
            api("/api/experimental/session/"+session+"/wait",{})
            if session!=root: api("/api/experimental/session/"+root+"/wait",{})
            case["waitCompleted"] = True
            receiver.observe()
            observed.append(check(case,session))
        return {"format":"sobol.native-physical-admission.v1","status":"PASS","executableSha256":digest(binary),"cases":observed,**fixture}


def installed(generation, generation_sha, archive_sha, output, fixture_seed=None):
    binary = (generation / "bin/opencode").resolve(strict=True)
    native = json.loads((generation / "components/evidence/native-opencode.json").read_bytes())
    result = {"format":"sobol.installed-native-physical.v1", "generationSha256":generation_sha,
              "runtimeTarSha256":archive_sha, "executableSha256":digest(binary), "status":"RUNNING",
              "cases":[], "activeCase":"readiness", **fixture_record(fixture_seed)}

    def publish():
        temporary = output.with_suffix(".tmp")
        temporary.write_text(json.dumps(result, sort_keys=True) + "\n")
        temporary.replace(output)

    lock = threading.Lock()

    def progress(completed, active):
        with lock:
            result.update(cases=list(completed), activeCase=active["case"], activeTranscript=active)
            publish()

    try:
        publish()
        if result["executableSha256"] != native["executableSha256"]:
            raise ValueError("installed OpenCode digest disagrees with the authenticated generation")
        campaign = verify(binary, progress, result["fixtureSeed"])
        if campaign["executableSha256"] != result["executableSha256"]:
            raise ValueError("the installed native executable changed during qualification")
        result.update(status="PASS", cases=campaign["cases"])
        del result["activeCase"],result["activeTranscript"]
        publish()
    except BaseException as exc:
        result.update(status="FAIL", errorType=type(exc).__name__)
        publish()
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", nargs="?", type=Path)
    parser.add_argument("--installed-generation", type=Path)
    parser.add_argument("--generation-sha256")
    parser.add_argument("--runtime-sha256")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fixture-seed", help="repeat a recorded 32-character hexadecimal receiver challenge seed")
    args = parser.parse_args()
    if args.installed_generation:
        if args.binary or not (args.generation_sha256 and args.runtime_sha256 and args.output):
            parser.error("an installed receiver requires generation and runtime digests and an output path")
        installed(args.installed_generation, args.generation_sha256, args.runtime_sha256, args.output, args.fixture_seed)
    elif args.binary:
        print(json.dumps(verify(args.binary, fixture_seed=args.fixture_seed), sort_keys=True))
    else:
        parser.error("supply the native executable or an installed generation")
