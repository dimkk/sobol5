"""Reconstruct the frozen domain contract cases independently of the native parser."""
import argparse
import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "ops/release"))
from assess import H2_NATIVE_CONTRACT_VECTORS, H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign

GOLDEN = "351a1b4474e6fb17f721dd685102ce192eefda2ca64efff770398bf61b7e6b15"
PARSERS = "product/packages/contracts/src/sobol-office"
CRITERION = "CON-01"


def git(repo, ref):
    return subprocess.check_output(["git", "-C", repo, "rev-parse", ref], text=True).strip()


def validate(repo, observation):
    contracts = repo / "platform/greenfield/qualification/handoff2/contracts"
    gold = object_record(contracts / "validation-report.json", GOLDEN)["testedArtifacts"]

    def read(name):
        return json.loads(read_pinned(contracts / name, gold[name]))

    require(set(observation) == {"format", "source", "parserTree", "node", "operations", "rows"},
            "unexpected native contract manifest fields")
    require(observation["format"] == "sobol.native-contract-observations.v1" and
            observation["source"] == git(repo, "HEAD") and observation["parserTree"] == git(repo, "HEAD:" + PARSERS),
            "native parser source differs")
    operations = [op["operation"] for op in read("mcp-tool-catalog.v1.json")["operations"]]
    require(len(set(operations)) == len(operations) == 36 and observation["operations"] == operations,
            "native registry differs from the frozen operations")
    expected = []
    for target, name, field in [("request", "requests.valid", "input"), ("response", "responses.valid", "output")]:
        vectors = read("fixtures/" + name + ".json")
        require({v["payload"]["operation"] for v in vectors} == set(operations), "missing contract direction")
        for vector in vectors:
            payload = vector["payload"]
            expected.append((target + "/valid/" + vector["name"], target, payload, {"returned": payload[field]}))
            closed = copy.deepcopy(payload)
            closed[field]["unexpectedClosedField"] = True
            expected.append((target + "/closed/" + vector["name"], target, closed,
                             {"name": "SobolContractError", "code": "SCHEMA_INVALID"}))
    for vector in read("fixtures/negative.json"):
        expected.append(("negative/" + vector["name"], vector["target"], vector["payload"],
                         {"name": "SobolContractError", "code": vector["expectedCode"]}))
    require(len(expected) == len(observation["rows"]) == H2_NATIVE_CONTRACT_VECTORS and len({v[0] for v in expected}) == len(expected),
            "missing or repeated contract vector")
    for row, (name, target, payload, outcome) in zip(observation["rows"], expected):
        # Use canonical bytes so JSON true and integer 1 stay distinct.
        require(canonical(row) == canonical({"id":name, "target":target, "payload":payload, "observed":outcome}),
                "different native value or typed refusal at " + name)
    return len(expected)


def review(repo, frozen, observations, pin, subject_sha, manifest_sha, output, *, criterion=CRITERION, validator=validate, claims=None):
    dossier = frozen / "dossier"
    require(object_record(dossier / "manifest.json", manifest_sha)["subject"] == subject_sha, "unexpected dossier")
    subject = object_record(dossier / "subject.json", subject_sha)
    require(subject["profile"] == H2_PROFILE, "another release profile")
    inputs = subject["inputs"]
    runtime, worker = validate_h2_delivery(dossier, inputs)
    objects = dossier / "objects"
    scope = object_record(objects / inputs["migrationScope"], inputs["migrationScope"])
    raw = read_pinned(observations, pin)
    observation = json.loads(raw)
    count = validator(repo, observation)
    require(scope["source"] == observation["source"] and scope["productTree"] == git(repo, "HEAD:product"),
            "delivered source differs")
    closure = json.loads(read_pinned(objects / inputs["runtimeClosure"], inputs["runtimeClosure"], 32 << 20))
    require(closure["closure"]["files"]["bin/node"] == [observation["node"], True], "different production Node")
    output.mkdir(exist_ok=False)
    (output / "observed.json").write_bytes(raw)
    index = output / (criterion+".index.json")
    index.write_bytes(canonical({"format":"sobol.h2-execution.v1","subject":subject_sha,"criterion":criterion,
        "source":scope["source"],"runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],
        "installed":False,"counts":{"executed":count,"assertions":count,"failed":0,"skipped":0},"observations":[pin],**({"invariantEvidence":claims(pin)} if claims is not None else {})}))
    with tempfile.TemporaryDirectory() as tmp:
        private = Path(tmp) / "key"
        public = output / "reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",private],check=True)
        subprocess.run(["openssl","pkey","-in",private,"-pubout","-out",public],check=True)
        reviewer = key_identity(public)
        require(reviewer not in subject["producerKeys"], "independent reviewer required")
        trust = output / "trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{
            reviewer:{"criteria":[criterion],"publicKey":public.read_text()}}}))
        trust_sha = sha(trust.read_bytes())
        receipt = output / (criterion+".receipt.json")
        signed = sign(dossier,subject_sha,H2_PROFILE,trust,trust_sha,reviewer,private,criterion,"pass",[index],receipt)
    package = output / "review.json"
    package.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,
        "source":scope["source"],"subject":subject_sha,"reviewer":reviewer,"trust":{"path":trust.name,"sha256":trust_sha},
        "evidence":{"observed.json":pin,index.name:sha(index.read_bytes())},"receipts":{receipt.name:signed}}))
    return {"review":sha(package.read_bytes()),"trust":trust_sha}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo",type=Path)
    cli.add_argument("observations",type=Path)
    modes = cli.add_subparsers(dest="action",required=True)
    modes.add_parser("control")
    signing = modes.add_parser("sign")
    signing.add_argument("frozen",type=Path)
    signing.add_argument("output",type=Path)
    for field in ("pin","subject","manifest"):
        signing.add_argument(field)
    a = cli.parse_args()
    if a.action == "sign":
        print(json.dumps(review(a.repo,a.frozen,a.observations,a.pin,a.subject,a.manifest,a.output)))
    else:
        observation=json.loads(a.observations.read_bytes())
        count=validate(a.repo,observation)
        for change in ("missing","stale","permissive","wrong-return","wrong-error"):
            bad=copy.deepcopy(observation)
            if change == "missing": bad["rows"].pop()
            elif change == "stale": bad["source"]="0"*40
            elif change == "permissive": bad["rows"][1]["observed"]={"returned":bad["rows"][1]["payload"]["input"]}
            elif change == "wrong-return": bad["rows"][0]["observed"]["returned"]["scope"]["rootId"]="other"
            else: bad["rows"][-1]["observed"]["code"]="UNKNOWN"
            try: validate(a.repo,bad)
            except ValueError: continue
            raise ValueError("independent contract reviewer accepted " + change)
        print(json.dumps({"vectors":count,"rejectedControls":5}))
