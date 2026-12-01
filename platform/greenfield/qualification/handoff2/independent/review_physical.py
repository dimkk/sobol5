"""Verify one installed INT-04 release subject and issue its scoped engineering receipt."""
import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[2]
REPO = PACKAGE.parents[1]
sys.path.insert(0, str(PACKAGE / "ops/release"))
from assess import H2_PROFILE, bounded, canonical, key_identity, object_record, read_pinned, sha, validate_h2_delivery
from attest import sign
from physical_observations import change_retry, office_entries, require, verify_transport, verify_office, verify_pause

ELF = "components/opencode-native/cli-linux-x64/bin/opencode"
NATIVE = "components/evidence/native-opencode.json"
FIXTURE = HERE.parent / "fixtures/organization.fixture.v1.json"
CRITERION = "INT-04"


def git(*args):
    return subprocess.check_output(["git", "-C", str(REPO), *args], text=True).strip()


def anchor(args):
    dossier = args.frozen / "dossier"
    manifest = object_record(dossier / "manifest.json", args.manifest)
    require(manifest["subject"] == args.subject, "manifest points to another subject")
    subject = object_record(dossier / "subject.json", args.subject)
    require(subject["profile"] == H2_PROFILE, "wrong qualification profile")
    inputs = subject["inputs"]
    runtime, worker = validate_h2_delivery(dossier, inputs)
    def obj(name):
        return object_record(dossier / "objects" / inputs[name], inputs[name])
    scope, lock = obj("migrationScope"), obj("candidateLock")
    require(scope["source"] == args.source == git("rev-parse", "HEAD") and
            scope["productTree"] == git("rev-parse", "HEAD:product") == lock["sources"]["t3"]["patchedTree"],
            "frozen subject or product tree differs from checkout")
    require(sha((PACKAGE / "candidate.lock.json").read_bytes()) == inputs["candidateLock"] and
            sha((REPO / "product/apps/server/src/sobol/orgTime.ts").read_bytes()) == inputs["reducer"],
            "frozen lockfile or reducer differs from checkout")
    guard_paths = ["platform/greenfield/qualification/handoff2", "platform/greenfield/ops/recovery",
                   "platform/greenfield/ops/release", "platform/greenfield/candidate.lock.json"]
    require(not git("status", "--porcelain", "--untracked-files=no", "--", *guard_paths), "modified qualification checkout")
    generation = inputs["runtimeClosure"]
    closure = json.loads(read_pinned(dossier / "objects" / generation, generation, 32 << 20))["closure"]
    require(closure["links"]["bin/opencode"] == "../" + ELF and closure["files"][ELF] == [inputs["openCodeExecutable"],True]
            and closure["files"]["bin/node"][1] is True, "release does not select the actual compiled OpenCode and Node")
    return dossier, subject, runtime, worker, closure, lock


def compare_builder(native, lock, elf, fixture, receiver):
    oc = lock["sources"]["opencode"]
    profile = oc["productProfile"]
    compiled = native["physicalAdmission"]
    require(profile["kind"] == "upstream-native-physical-admission" and profile["patches"] and
            native["format"] == "sobol.native-opencode-inference.v1" and native["status"] == "PASS" and
            native["upstreamCommit"] == oc["commit"] and native["upstreamTree"] == profile["tree"] and
            native["productTree"] == profile["patchedTree"] and native["patches"] == profile["patches"] and
            native["dependencyLockSha256"] == oc["dependencyLock"]["sha256"] and
            compiled["format"] == "sobol.native-physical-admission.v1" and compiled["status"] == "PASS" and
            native["executableSha256"] == compiled["executableSha256"] == elf,
            "closure-bound native builder has different source, compiled bytes or execution")
    require(all(compiled[k] == receiver[k] for k in ("fixtureSha256","harnessSha256","caseOrder"))
            and receiver["fixtureSeed"] != compiled["fixtureSeed"], "builder reused as the receiving host")
    # Independently evaluate both campaigns, including actual challenge, wire bytes and lineage.
    verify_transport({**compiled, "format":receiver["format"], "generationSha256":receiver["generationSha256"],
                      "runtimeTarSha256":receiver["runtimeTarSha256"]}, elf, receiver["generationSha256"],
                     receiver["runtimeTarSha256"], fixture)
    roots = {c["rootSession"] for c in receiver["cases"]}
    require(len(roots) == len(receiver["cases"]) and roots.isdisjoint(c["rootSession"] for c in compiled["cases"]),
            "builder and installed receiver reused native sessions")


def reject_changes(transport, office, pause, transport_args, office_args, pause_args):
    rejected = []
    def test(name, source, edit, verifier, params):
        altered = copy.deepcopy(source)
        edit(altered)
        require(altered != source, "inert negative control")
        try:
            verifier(altered,*params)
        except (KeyError,ValueError,TypeError,IndexError):
            rejected.append(name)
        else:
            raise ValueError("detached reader accepted altered evidence: "+name)
    def case(data,name):
        return next(c for c in data["cases"] if c["case"] == name)
    def event(c,action):
        return next(e for e in c["events"] if e["action"] == action)
    def office_wire(data):
        events = office_entries(data)
        turn = next(e for e in events if e.get("phase") == "installed-native-wallet-summary")
        return next(e for e in events if e.get("phase") == "installed-wire-reservation" and e["bodySha256"] == turn["physicalRequestSha256"][0])
    test("different installed ELF",transport,lambda d:d.update(executableSha256="0"*64),verify_transport,transport_args)
    test("provider before reserve",transport,lambda d:case(d,"two-steps")["events"].insert(0,case(d,"two-steps")["events"].pop(1)),verify_transport,transport_args)
    test("malformed ACK observed as HTTP success",transport,lambda d:event(case(d,"malformed"),"reserve")["response"].update(matchesExpected=True),verify_transport,transport_args)
    test("settlement changed its attempt",transport,lambda d:event(case(d,"two-steps"),"settle")["request"].update(attemptID="different"),verify_transport,transport_args)
    test("native child replaced by its root",transport,lambda d:case(d,"subagent").update(exercisedSession=case(d,"subagent")["rootSession"]),verify_transport,transport_args)
    retry = case(transport,"retry")
    for key,value in (("turnAttempt","other-native-turn"),("bodyDigest","0"*64),("attemptID",retry["reserves"][0])):
        test("retry substituted "+key,transport,lambda d:change_retry(case(d,"retry"),key,value),verify_transport,transport_args)
    test("wallet attached to another work order",office,lambda d:office_wire(d)["committedReserves"][0].update(work_order_id="other"),verify_office,office_args)
    test("journal retains another provider body",office,lambda d:office_wire(d)["committedReserves"][0].update(body_digest="0"*64),verify_office,office_args)
    test("price changed",office,lambda d:office_wire(d)["committedReserves"][0].update(input_rate=-1),verify_office,office_args)
    test("usage charged twice",office,lambda d:office_wire(d)["settledAmount"]["money"].update(minorUnits=-1),verify_office,office_args)
    test("provider sent again after pause",pause,lambda d:d["cases"][1]["providerBodyDigests"].append("a"*64),verify_pause,pause_args)
    test("pause committed after the response",pause,lambda d:d["cases"][1]["boundaries"][2].update(ns=d["cases"][1]["boundaries"][3]["ns"]+1),verify_pause,pause_args)
    return rejected


def review(args):
    dossier, subject, runtime, worker, closure, lock = anchor(args)
    generation, archive = runtime["generation"], runtime["tarSha256"]
    elf = closure["files"][ELF][0]
    fixture = json.loads(FIXTURE.read_bytes())
    raw = {name:bounded(path, 32 << 20) for name,path in
           [("transport.json",args.transport),("office.json",args.office),("pause.json",args.pause)]}
    raw["builder.json"] = read_pinned(args.builder, closure["files"][NATIVE][0], 32 << 20)
    transport, office, pause, builder = [json.loads(raw[name+".json"]) for name in ("transport","office","pause","builder")]
    origin = None
    if getattr(args, "repair_office", False):
        from physical_observations import verify_repair_wallet_source
        from scenario_evidence import DEFINITIONS
        origin = verify_repair_wallet_source(office, generation, archive, DEFINITIONS["E2E-01"])
    elif office.get("schema") == "sobol.h2.installed-repair.v1":
        raise ValueError("a repair receipt requires its explicit receiving world")
    params = (elf,generation,archive,fixture), (generation,archive,fixture), (generation,archive,elf,fixture)
    smokes = PACKAGE / "ops/recovery"
    require(transport["fixtureSha256"] == sha((smokes/"native_inference.py").read_bytes()) and
            transport["harnessSha256"] == sha((smokes/"native_admission_smoke.py").read_bytes()) and
            pause["harnessSource"] == args.source and pause["fixtureSha256"] == sha(FIXTURE.read_bytes()) and
            pause["observerSha256"] == sha((HERE/"installed_pause_race.py").read_bytes()) and
            pause["node"] == closure["files"]["bin/node"][0] and pause["deliverySha256"] == subject["inputs"]["runtimeDelivery"],
            "receiver used different source, fixture, runtime or operators")
    observed = {"transport":verify_transport(transport,*params[0]),"office":verify_office(office,*params[1]),"pause":verify_pause(pause,*params[2])}
    if origin is not None:
        observed["officeSource"] = origin
    compare_builder(builder,lock,elf,fixture,transport)
    controls = reject_changes(transport,office,pause,*params)
    out = args.output
    out.mkdir()
    evidence = {}
    for name,body in raw.items():
        (out/name).write_bytes(body)
        evidence[name] = sha(body)
    index = out/(CRITERION+".index.json")
    index.write_bytes(canonical({"format":"sobol.h2-execution.v1","subject":args.subject,"criterion":CRITERION,
            "source":args.source,"runtimeSha256":archive,"workerSha256":worker["archiveSha256"],"installed":True,
            "counts":{"executed":len(observed["transport"])+observed["pause"]["nativeOrganizations"]+1,
                      "assertions":len(controls)+len(observed["transport"])+observed["office"]["attempts"],"failed":0,"skipped":0},
            "fixtureSeed":transport["fixtureSeed"],"independentlyRejectedChanges":controls,"results":observed,
            "observations":list(evidence.values())}))
    evidence[index.name] = sha(index.read_bytes())
    trust = out/"trust.json"
    with tempfile.TemporaryDirectory() as stage:
        key,public = Path(stage)/"key",out/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",public],check=True)
        signer = key_identity(public)
        require(signer not in subject["producerKeys"],"builder cannot attest its own installed execution")
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{
            signer:{"publicKey":public.read_text(),"criteria":[CRITERION]}}}))
        trust_sha = sha(trust.read_bytes())
        receipt = out/(CRITERION+".receipt.json")
        receipt_sha = sign(dossier,args.subject,H2_PROFILE,trust,trust_sha,signer,key,CRITERION,"pass",[index],receipt)
    report = out/"review.json"
    report.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,
        "source":args.source,"subject":args.subject,"reviewer":signer,"trust":{"path":trust.name,"sha256":trust_sha},
        "evidence":evidence,"receipts":{receipt.name:receipt_sha}}))
    return {"subject":args.subject,"reviewSha256":sha(report.read_bytes()),"trustSha256":trust_sha}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("frozen","output","transport","office","pause","builder"):
        p.add_argument("--"+name,type=Path,required=True)
    for name in ("source","subject","manifest"):
        p.add_argument("--"+name,required=True)
    p.add_argument("--repair-office", action="store_true")
    print(json.dumps(review(p.parse_args()),sort_keys=True))
