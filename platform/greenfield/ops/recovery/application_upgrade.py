"""Exercise two shipped application builds on one disposable home with no inference or production selection."""
import argparse
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import urllib.parse
import urllib.request

from component_stage import OC, T3
from recovery import canonical, digest
from runtime_generation import check
from runtime_health import config, port, read_when_ready, stop, t3_args


class RehearsalMismatch(ValueError):
    """A qualification-specific public error. Messages are constant and carry no credentials."""


def require(value, reason):
    if not value:
        raise RehearsalMismatch(reason)


def identify(root, anchor):
    verified = check(root, anchor)
    bundle = root / "components"
    evidence = bundle / "evidence"
    receipt = json.loads((evidence / "source-receipt.json").read_bytes())
    subject = json.loads((bundle / "subject.json").read_bytes())
    t3_outputs = {k:v for k,v in subject["qualifiedOutputs"].items() if k.startswith("t3/apps/server/dist/")}
    require(T3 in t3_outputs and t3_outputs[T3] == digest(bundle / T3), "unverified T3 loader")
    require((root / "bin/opencode").resolve() == (bundle / OC).resolve(), "wrong OpenCode entry")
    return {"generation":anchor, "componentAnchor":verified["componentAnchor"],
            "candidateLockSha256":digest(evidence / "candidate.lock.json"),
            "t3":{"tree":receipt["sources"]["t3"]["patchedTree"], "loaderSha256":t3_outputs[T3],
                  "distSha256":hashlib.sha256(canonical(t3_outputs)).hexdigest(), "distFiles":len(t3_outputs)},
            "opencode":{"tree":receipt["sources"]["opencode"]["patchedTree"], "executableSha256":digest(bundle / OC)}}


def org_id(namespace, key):
    enc = lambda value: base64.urlsafe_b64encode(value).decode().rstrip("=")
    return "s5." + enc(bytes.fromhex(namespace)) + "." + enc(key.encode())


@contextlib.contextmanager
def services(gen, state, provider):
    home, project, env = config(gen, state, provider)
    listen, ocport = port(), port()
    while ocport == listen:
        ocport = port()
    origin = f"http://127.0.0.1:{listen}"
    secret = secrets.token_hex(32)
    with contextlib.ExitStack() as stack:
        auth = stack.enter_context(tempfile.TemporaryFile())
        auth.write(canonical({"mode":"desktop","host":"127.0.0.1","port":listen,"t3Home":str(home),
                    "noBrowser":True,"tailscaleServeEnabled":False,"tailscaleServePort":443,
                    "shellEnvironmentPrepared":True,"desktopBootstrapToken":secret}))
        auth.seek(0)
        t3_log = stack.enter_context(tempfile.TemporaryFile())
        argv = t3_args(gen, home, project, listen)
        argv[-1:-1] = ["--bootstrap-fd",str(auth.fileno())]
        t3 = subprocess.Popen(argv, cwd=project, env=env, pass_fds=(auth.fileno(),),
                              stdout=t3_log, stderr=t3_log, start_new_session=True)
        stack.callback(stop, t3)
        exchange = {"grant_type":"urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token_type":"urn:t3:params:oauth:token-type:environment-bootstrap",
                    "requested_token_type":"urn:ietf:params:oauth:token-type:access_token","subject_token":secret}
        request = urllib.request.Request(origin + "/oauth/token",data=urllib.parse.urlencode(exchange).encode())
        token = read_when_ready(t3, request, t3_log)["access_token"]
        t3_exe = Path(f"/proc/{t3.pid}/exe").resolve(strict=True)
        argv = Path(f"/proc/{t3.pid}/cmdline").read_bytes().split(b"\0")
        require(t3_exe.samefile(gen / "bin/node") and os.fsencode(gen / "components" / T3) in argv,
                "T3 process is not executing the selected generation")
        oc_log = stack.enter_context(tempfile.TemporaryFile())
        password = secrets.token_hex(32)
        oc = subprocess.Popen([provider,"serve","--hostname=127.0.0.1",f"--port={ocport}"],
               cwd=project, env={**env,"OPENCODE_PASSWORD":password}, stdout=oc_log, stderr=oc_log, start_new_session=True)
        stack.callback(stop, oc)
        basic = base64.b64encode(("opencode:"+password).encode()).decode()
        info = read_when_ready(oc, urllib.request.Request(f"http://127.0.0.1:{ocport}/api/info",
                               headers={"Authorization":"Basic "+basic}), oc_log)
        oc_exe = Path(f"/proc/{info['pid']}/exe").resolve(strict=True)
        require(oc_exe.samefile(gen / "components" / OC) and os.getpgid(info["pid"]) == oc.pid,
                "OpenCode server is not running the selected executable")
        def organization(payload):
            req = urllib.request.Request(origin+"/api/sobol/v1/organization",data=canonical(payload),
                headers={"Content-Type":"application/json","Authorization":"Bearer "+token})
            return read_when_ready(t3, req, t3_log)
        def session_api(route, payload=None):
            req = urllib.request.Request(f"http://127.0.0.1:{ocport}/api/" + route,
                data=None if payload is None else canonical(payload),
                headers={"Content-Type":"application/json","Authorization":"Basic "+basic})
            return read_when_ready(oc, req, oc_log)["data"]
        yield organization, session_api, {"t3NodeSha256":digest(t3_exe), "t3ProcessLoaderVerified":True,
                             "opencodeRunningSha256":digest(oc_exe), "openCodeVersion":info["version"]}


def exercise_session(api, phase, session, workspace, previous_ack):
    first_id, second_id = "msg_" + session + "_history", "msg_" + session + "_pending"
    opened = "The prior installation recorded the first measurement."
    follow_up = "Please compare the second measurement after this update."
    zero = {"input":0, "output":0, "reasoning":0, "cache":{"read":0,"write":0}}
    message = {"type":"user", "id":first_id, "time":{"created":1}, "text":opened}
    route = "session/" + session
    if phase == 0:
        imported = api("experimental/session/import", {
            "info":{"id":session, "projectID":"global", "cost":0, "tokens":zero, "time":{"created":1,"updated":1},
                    "title":"Isolated upgrade transcript", "location":{"directory":str(workspace)}},
            "messages":[message]})
        require(imported["id"] == session, "different OpenCode session was imported")
    info = api(route)
    require(info["id"] == session and info["cost"] == 0 and info["tokens"] == zero and
            "busy" not in info["time"], "unexpected OpenCode execution or session identity")
    projected = api("experimental/" + route + "/export")
    require(projected["info"]["id"] == session and projected["messages"] == [message] and
            api(route + "/message/" + first_id) == message, "projected OpenCode history differs")
    inbox = api(route + "/inbox")
    if phase < 2:
        require(inbox == [], "unexpected OpenCode inbox before append")
    if phase == 1:
        previous_ack = api(route + "/prompt", {"id":second_id, "text":follow_up, "resume":False, "delivery":"queue"})
        inbox = api(route + "/inbox")
    if phase:
        require(isinstance(previous_ack, dict) and inbox == [previous_ack] and previous_ack["type"] == "user" and
                previous_ack["sessionID"] == session and previous_ack["id"] == second_id and
                previous_ack["delivery"] == "queue" and previous_ack["payload"]["text"] == follow_up,
                "persisted OpenCode inbox differs from the candidate acknowledgement")
    checked = api(route)
    require(checked["id"] == session and checked["cost"] == 0 and checked["tokens"] == zero and
            "busy" not in checked["time"] and session not in api("session/active"),
            "OpenCode session started during the no-inference check")
    return previous_ack, {
        "sessionId":session, "historyMessageId":first_id, "historyMessageSha256":hashlib.sha256(canonical(message)).hexdigest(),
        "projectedMessages":len(projected["messages"]), "pendingUserMessages":len(inbox),
        "inboxMessageId":second_id if inbox else None,
        "inboxItemSha256":hashlib.sha256(canonical(inbox[0])).hexdigest() if inbox else None,
        "tokens":checked["tokens"], "cost":checked["cost"], "agentActive":False, "nativeBusyTimestampPresent":False}


def exercise(a, b, identities, evidence):
    state_keys = ("nativeBindings","nativeModelAttempts","nativeToolReservations")
    branch = "application-upgrade"
    expected, oid = [], None
    with tempfile.TemporaryDirectory(prefix="sobol-application-upgrade-") as tmp:
        private = Path(tmp)
        state, provider = private / "state", private / "test-opencode"
        database = state / "t3/userdata/statev2.sqlite"
        repo = state / "artifacts.git"
        payload = b"Decision artifact written by the candidate application.\n"
        identity = namespace = None
        session = "ses_upgrade_" + secrets.token_hex(12)
        pending = None
        for index, gen in enumerate((a,b,a)):
            label = ("prior","candidate","prior-again")[index]
            if index and identity is None:
                break
            # Only this private probe's provider path is selected, while both previous processes are stopped.
            provider.unlink(missing_ok=True)
            provider.symlink_to(gen / "bin/opencode")
            result = {"phase":label, "generation":identities["candidate" if index==1 else "prior"]["generation"]}
            evidence["steps"].append(result)
            result["operation"]="start-and-authenticate-services"
            try:
                with services(gen, state, provider) as (org, session_api, physical):
                    result.update(physical)
                    result["operation"]="verify-opencode-session-and-inbox"
                    pending, result["opencodeSession"] = exercise_session(session_api, index, session, state/"workspace", pending)
                    if index == 0:
                        namespace = org({"op":"init","branch":branch})["namespace"]
                        identity = (database.stat().st_dev, database.stat().st_ino)
                    require(identity == (database.stat().st_dev,database.stat().st_ino), "named database was replaced")
                    result["operation"]="read-existing-history"
                    view = org({"op":"replay","branch":branch})
                    result["revisionBefore"] = view["at"]
                    result["observedPriorFactsSha256"]=hashlib.sha256(canonical(view["entities"])).hexdigest()
                    require(view["namespace"]==namespace and view["at"]==len(expected) and
                            sorted(view["entities"],key=lambda e:e["key"])==expected,
                            "prior acknowledged facts changed on this application")
                    result["operation"]="acknowledge-new-decision"
                    if index == 1:
                        oid = subprocess.check_output(["git","-C",repo,"hash-object","-w","--stdin"],input=payload).decode().strip()
                    refs = [{"kind":"artifact","oid":oid}] if index==1 else []
                    key = "decision-"+str(index)
                    entity = {"key":key,"kind":"decision","state":"recorded","parent":None,"links":[],"refs":refs}
                    ack = org({"op":"put","branch":branch,"expected":len(expected),"request":key,"entity":entity})
                    native = {**entity,"origin":org_id(namespace,key)}
                    version = hashlib.sha256(json.dumps(native,sort_keys=True,separators=(",",":")).encode()).hexdigest()
                    require(ack["id"]==native["origin"] and ack["digest"]==version, "different native decision acknowledged")
                    expected.append({**native,"id":native["origin"],"parentId":None})
                    result["operation"]="compare-committed-projection"
                    after = org({"op":"view","branch":branch})
                    require(after["at"]==len(expected) and sorted(after["entities"],key=lambda e:e["key"])==expected,
                            "complete projection differs after write")
                    result.update(revisionAfter=after["at"],entitySha256=version,sameDatabaseInode=True)
                    result["operation"]="read-retained-artifact"
                    if oid is not None:
                        pin = subprocess.check_output(["git","-C",repo,"rev-parse","--verify","refs/sobol/assets/"+oid]).decode().strip()
                        require(pin==oid and subprocess.check_output(["git","-C",repo,"cat-file","blob",oid])==payload,
                                "candidate's retained artifact is missing or changed")
                        result.update(gitOid=oid,gitContentSha256=hashlib.sha256(payload).hexdigest())
                    result["operation"]="count-native-admissions"
                    with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
                        counts = db.execute("""SELECT (SELECT count(*) FROM sobol_bindings),
                                (SELECT count(*) FROM sobol_model_attempts),(SELECT count(*) FROM sobol_tool_reservations)""").fetchone()
                        require(counts == (0,0,0), "rehearsal acquired execution authority")
                        result.update(dict(zip(state_keys,counts)))
                    del result["operation"]
                    result["outcome"]="pass"
            except (OSError,RuntimeError,ValueError,subprocess.SubprocessError,TimeoutError,KeyError,sqlite3.Error) as error:
                result.update(outcome="failed",error=type(error).__name__)
                # The underlying HTTP service may include private material. Persist only its status or a controlled check.
                if isinstance(error,RehearsalMismatch):
                    result["reason"] = str(error)
                if hasattr(error,"code"):
                    result["httpStatus"] = error.code


def qualify(a, a_hash, b, b_hash):
    a, b = a.resolve(strict=True), b.resolve(strict=True)
    require(a!=b and a_hash!=b_hash, "two distinct verified generations are required")
    identities={"prior":identify(a,a_hash), "candidate":identify(b,b_hash)}
    left,right = identities.values()
    changed = {name:{"source":left[name]["tree"]!=right[name]["tree"],"distribution":left[name][field]!=right[name][field]}
               for name,field in (("t3","distSha256"),("opencode","executableSha256"))}
    result={"format":"sobol.application-upgrade-rehearsal.v1","builds":identities,"changed":changed,
            "steps":[],"routineSelectorChanged":False,"productionActivated":False}
    exercise(a,b,identities,result)
    passed = len(result["steps"])==3 and all(s["outcome"]=="pass" for s in result["steps"])
    if passed and all(all(v.values()) for v in changed.values()):
        result["verdict"]="pass"
    elif passed:
        result["verdict"]="insufficient-application-change"
    else:
        result["verdict"]="transition-not-qualified"
    return result


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("prior","candidate"):
        p.add_argument(name,type=Path)
        p.add_argument(name+"_generation")
    p.add_argument("--receipt",required=True,type=Path)
    args=p.parse_args()
    record=qualify(args.prior,args.prior_generation,args.candidate,args.candidate_generation)
    with args.receipt.open("x") as report:
        json.dump(record,report,indent=2,sort_keys=True)
    if record["verdict"]!="pass":
        p.exit(1,"Application transition: "+record["verdict"]+"\n")
