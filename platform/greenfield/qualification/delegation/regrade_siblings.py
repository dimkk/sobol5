"""Independently grade the two synthetic delegated products from an anchored native receipt."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PACKAGE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PACKAGE / "acceptance"))
import freeze
import verify

JOBS = {"left": (5, "R"), "right": (7, "RRR")}
BRANCH = "physical-studio"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def check_balance(budget, owner, parent, units, spent, descendants, returned):
    expected = {"order": owner, "branch": BRANCH, "state": "closed", "units": units, "spent": spent,
                "descendantSpent": descendants, "returned": returned, "available": 0, "activeEscrow": 0,
                "parentOrderId": parent, "admissible": False}
    require(all(k in budget and type(budget[k]) is type(v) and budget[k] == v for k,v in expected.items())
            and spent+descendants+returned == units, "incorrect settled delegation budget")


def check_corridor(data, width, target_moves, claimed_moves):
    board = data.decode("ascii").splitlines()
    require(len(board) == 3 and all(len(row) == width for row in board) and
            board[1][1] == "@" and board[1][-2] == "." and verify.solve(data) == target_moves == claimed_moves,
            "corridor shape or solution differs")


def child_result(bundle, child, key, criteria, public):
    width, moves = JOBS[key]
    description = f"Generate a closed one-box corridor of width {width}, player at column 2, goal at the last interior cell."
    plan = {"steps":[{"text":description,"verify":"Solve the exact frozen corridor and check its width."}]}
    plan_sha = freeze.sha(freeze.canonical(plan))
    evidence = child["nativePlan"]
    require(evidence == {"expectedRevision":0,"revision":1,"digest":plan_sha,"receiptAndEvent":True,
                         "ackAndCapsuleAtModel":True}, "native child plan differs from its assigned brief")
    expected = {"workOrderId":child["workOrderId"],"generation":1,"input":freeze.sha(description.encode()),
                "plan":plan_sha,"criteria":freeze.sha(freeze.canonical(criteria)),"artifact":child["artifactDigest"]}
    require(json.loads((bundle/(key+"-subject.json")).read_bytes()) == expected, "child subject differs")
    proof = (bundle/(key+"-decision.json")).read_bytes()
    receipt = json.loads(proof)
    require(freeze.canonical(receipt) == proof and verify.check(bundle/"store",expected,criteria,public,receipt)=="accepted",
            "signed product failed independent solver")
    entries = verify.load_inputs(bundle/"store", expected, criteria)
    check_corridor(base64.b64decode(entries["levels/first.xsb"]["base64"],validate=True),width,moves,child["solution"])
    bits = (bundle/"store"/(expected["artifact"]+".json")).read_bytes()
    pins = {"artifact":git_blob(bits),"criteria":git_blob(freeze.canonical(criteria)),"input":git_blob(description.encode()),
            "evidence":git_blob(proof)}
    for name,field in (("artifact","resultOid"),("criteria","criteriaOid"),("input","inputOid"),("evidence","receiptOid")):
        require(child[field] == pins[name], "Git "+name+" reference differs")
    digest = freeze.sha(proof)
    require(child["reviewReceipt"] == "sha256:"+digest, "native review reference differs")
    binding = child["nativeBinding"]
    require(child["generation"]==1 and binding["criteria_digest"]==child["criteriaDigest"]==expected["criteria"]
            and binding["artifact_digest"]==expected["input"] and binding["native_session_id"]==child["sessionId"]
            and child["providerInstanceId"]=="keeper-"+key, "native child binding differs")
    attempts = child["physicalAttempts"]
    require(child["modelAttemptCount"]==len(attempts)==4 and all(
        a["state"]=="settled" and a["model"]=="inert" and a["session_id"]==child["sessionId"]
        and re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/v1/chat/completions",a["endpoint"])
        and a["input_tokens"]==17 and a["output_tokens"]==5 and re.fullmatch("[0-9a-f]{64}", a["body_digest"])
        for a in attempts) and len({a["endpoint"] for a in attempts})==1, "physical child ledger differs")
    return expected, set(pins.items()), digest


def measure(bundle, native_digest, reviewer_digest):
    path = bundle/"native.json"
    public = bundle/"reviewer-public.pem"
    require(freeze.sha(path.read_bytes())==native_digest and freeze.sha(public.read_bytes())==reviewer_digest,
            "bundle differs from separate CI digests")
    native = json.loads(path.read_bytes())
    require(native["scope"]=="native-delegated-sibling-turns" and native["status"]=="PASS"
            and native["sources"]["candidateLockSHA256"]==freeze.sha((PACKAGE/"candidate.lock.json").read_bytes())
            and native["executables"]["t3"]["type"]=="node-bundle" and native["executables"]["opencode"]["type"]=="compiled-binary",
            "native qualification or candidate lock differs")
    d = native["delegation"]
    raw = d["children"]
    require(len(raw)==2 and {c["key"] for c in raw}==set(JOBS) and d["externalInference"] is False and d["writerProcesses"]==1
            and d["branch"]==BRANCH and d["parentKey"]=="chief", "wrong delegated children or execution scope")
    children = {c["key"]: c for c in raw}
    for field in ("workOrderId","workerId","providerInstanceId","sessionId","artifactDigest","resultOid"):
        require(len({c[field] for c in raw})==2, "child identity reused: "+field)
    for field in ("thread_id","run_id","attempt_id","native_session_id","provider_thread_id"):
        require(len({c["nativeBinding"][field] for c in raw})==2 and all(c["nativeBinding"][field] for c in raw),
                "projected child identity reused: "+field)
    intervals = d["firstModelRequestNs"]
    require(d["overlappingNativeModelCalls"]==2 and len(intervals)==2 and all(len(t)==2 and all(type(x) is int for x in t)
            for t in intervals) and max(i[0] for i in intervals)<min(i[1] for i in intervals), "native requests did not overlap")
    check_balance(d["parentBudget"],"chief",None,10,0,8,2)
    entity = d["parentDecision"]
    agree = d["parentAgreement"]
    require(agree["order"]=="chief" and agree["orderId"]==d["parentOrderId"] and agree["branch"]==BRANCH
            and agree["agreement"]==entity["key"] and entity["parent"]=="chief" and entity["kind"]=="decision"
            and entity["state"]=="agreed", "incorrect parent decision")
    stored={k:v for k,v in entity.items() if k not in ("id","parentId")}
    require(all(link.get("external") is False and link.get("id") for link in entity["links"]),
            "selected result link leaves the organization")
    stored["links"]=[{k:v for k,v in link.items() if k not in ("id","external")} for link in entity["links"]]
    key = "d."+freeze.sha(freeze.canonical(["parent-agreement",d["parentOrderId"]]))[:38]
    require(entity["key"]==key and entity["parentId"]==d["parentOrderId"] and agree["events"]==[key]
            and agree["agreementDigest"]==freeze.sha(freeze.canonical(stored)), "immutable parent decision differs")
    detail = json.loads(entity["text"])
    selected = {k:children[k]["decision"] for k in JOBS}
    command = detail["command"]
    require(detail["format"]=="sobol.parent-agreement.v1" and command["op"]=="delegation.agree"
            and command["decisions"]==selected and command["order"]=="chief" and command["branch"]==BRANCH
            and agree["at"]==command["expected"]+1 and (detail["units"],detail["charged"],detail["returned"])==(10,8,2),
            "incorrect parent agreement or revision")
    outcomes = detail["children"]
    require(len(outcomes)==2 and {c["order"] for c in outcomes}==set(JOBS)
            and len({c["sequence"] for c in outcomes})==2 and all(type(c["sequence"]) is int and 0<c["sequence"]<=detail["cutoff"] for c in outcomes)
            and len(entity["links"])==2 and {(link["rel"],link["to"]) for link in entity["links"]}=={("requires-accepted",a) for a in selected.values()},
            "parent does not resolve both accepted outcomes")
    pub_der = subprocess.check_output(["openssl","pkey","-pubin","-in",public,"-outform","DER"])
    principal = "verifier:"+freeze.sha(pub_der)
    criteria = json.loads((PACKAGE/"acceptance/fixtures/criteria.json").read_bytes())
    all_pins, results, attempt_ids = set(), {}, []
    for key,child in children.items():
        check_balance(child["budget"],key,d["parentOrderId"],5,4,0,1)
        expected,pins,receipt = child_result(bundle,child,key,criteria,public)
        parent_child = next(c for c in outcomes if c["order"]==key)
        require((parent_child["workOrderId"],parent_child["decision"],parent_child["result"],parent_child["receipt"],
                 parent_child["principal"],parent_child["units"],parent_child["charged"],parent_child["returned"])
                == (expected["workOrderId"],selected[key],key+"-level",receipt,principal,5,4,1), "wrong child selected by parent")
        all_pins.update(pins)
        results[key] = expected
        attempt_ids.extend(a["attempt_id"] for a in child["physicalAttempts"])
    require(len(set(attempt_ids))==8 and len(entity["refs"])==len(all_pins) and
            {(ref["kind"],ref["oid"]) for ref in entity["refs"]}==all_pins, "parent reference closure or attempt ownership differs")
    return criteria,results,{"format":"sobol.independent.delegated-siblings.v1","producerNativeSha256":native_digest,
                             "reviewerKeySha256":reviewer_digest,"parent":agree["agreement"],"artifacts":{k:v["artifact"] for k,v in results.items()},
                             "modelAttempts":len(attempt_ids),"units":10,"charged":8,"returned":2,"solutions":{k:j[1] for k,j in JOBS.items()}}


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for k in ("bundle","output"): cli.add_argument(k,type=Path)
    cli.add_argument("--native-sha256",required=True)
    cli.add_argument("--reviewer-sha256",required=True)
    args=cli.parse_args()
    criteria,results,report=measure(args.bundle,args.native_sha256,args.reviewer_sha256)
    args.output.mkdir(mode=0o700,parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory() as directory:
        key=Path(directory)/"independent.pem"
        public=args.output/"independent-public.pem"
        subprocess.run(["openssl","genpkey","-algorithm","Ed25519","-out",key],check=True,capture_output=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",public],check=True,capture_output=True)
        for k,binding in results.items():
            receipt=verify.issue(args.bundle/"store",binding,criteria,key)
            require(verify.check(args.bundle/"store",binding,criteria,public,receipt)=="accepted","fresh independent verdict differs")
            freeze.publish_once(args.output/(k+".json"),freeze.canonical(receipt))
        signed={"body":report,"signature":base64.b64encode(verify.openssl(freeze.canonical(report),key)).decode()}
        freeze.publish_once(args.output/"agreement.json",freeze.canonical(signed))


if __name__ == "__main__":
    main()
