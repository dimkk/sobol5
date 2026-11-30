"""Check canonical native command bytes and durable collision results against the frozen requests."""
import argparse
import copy
import json
from pathlib import Path

from review_contracts import GOLDEN, canonical, git, object_record, read_pinned, require, review, sha

CRITERION = "UT-05"


def compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def validate(repo, report):
    catalog = repo / "platform/greenfield/qualification/handoff2/contracts"
    frozen = object_record(catalog/"validation-report.json", GOLDEN)["testedArtifacts"]
    def load(path):
        return json.loads(read_pinned(catalog/path, frozen[path]))
    fixture = "fixtures/requests.valid.json"
    specs = load("mcp-tool-catalog.v1.json")
    mutations = {row["operation"] for row in specs["operations"] if row["kind"]=="mutation"}
    vectors = [r for r in load(fixture) if r["payload"]["operation"] in mutations]
    require(report["format"]=="sobol.native-command-intents.v1" and report["source"]==git(repo,"HEAD") and
            report["productTree"]==git(repo,"HEAD:product") and report["fixtureSha256"]==frozen[fixture], "wrong tested source or fixtures")
    def expected(operation, args):
        return compact({"schemaVersion":specs["schemaVersion"],"operation":operation,**args})
    require(len(vectors)==len(report["encoded"]) and {v["payload"]["operation"] for v in vectors}==mutations,
            "one or more native mutations are missing")
    for vector, result in zip(vectors,report["encoded"]):
        operation, args = vector["payload"]["operation"], vector["payload"]["input"]
        value = expected(operation,args)
        require(result=={"operation":operation,"name":vector["name"],"canonical":value,"permuted":value},
                "different canonical bytes or key-order dependency")
    writer=report["writer"]
    boot=next(v["payload"]["input"] for v in vectors if v["payload"]["operation"]=="organization.create")
    original={**boot,"expected":{"policyRevision":1}}
    altered={**original,"args":{**original["args"],"name":original["args"]["name"]+" / changed"}}
    require(writer["input"]==original and writer["changed"]==altered and writer["submittedChannels"]==["office","mcp","mcp"],
            "different retries or collision fixture")
    encoded, changed=(expected("organization.create",v) for v in (original,altered))
    require(writer["canonical"]==encoded and writer["changedCanonical"]==changed and encoded!=changed,"meaningful change lost in encoding")
    first=writer["committed"]
    digest="sha256:"+sha(encoded.encode())
    require(first["status"]=="succeeded" and first["audit"]["channel"]=="office" and first["intentDigest"]==digest and
            first["requestId"]==original["requestId"] and first["operationId"] and first["resultRef"]["scope"]["organizationId"],
            "initial native commit differs")
    require(writer["retry"]==first and writer["lookup"]["data"]["receipt"]==first,"cross-channel replay changed the original receipt")
    denied=writer["conflict"]
    require(denied["status"]=="rejected" and denied["error"]["code"]=="IDEMPOTENCY_CONFLICT" and
            denied["requestId"]==first["requestId"] and denied["intentDigest"]=="sha256:"+sha(changed.encode()) and
            denied["audit"]["channel"]=="mcp" and denied["resultRef"] is None,"changed payload accepted or refused for another reason")
    require(writer["before"]==writer["after"]==[{"request":first["requestId"],"digest":digest,
            "operationId":first["operationId"],"receipt":first}] and writer["branchCount"]==1,"collision or replay created another durable effect")
    return len(vectors)*2 + 6


def claims(pin):
    return [
        {"invariant":"INV-04","dimension":"positive","outcome":"observed","check":"same request and canonical intent return the one existing receipt across audit channels",
         "evidence":pin,"pointer":"/writer/retry"},
        {"invariant":"INV-04","dimension":"invalid-command","outcome":"observed","check":"changed semantics under a retained requestId return IDEMPOTENCY_CONFLICT and no second writer effect",
         "evidence":pin,"pointer":"/writer/conflict/error/code"}
    ]


def controls(repo, report):
    result=validate(repo,report)
    alterations=[(lambda r:r["encoded"].pop()),(lambda r:r["encoded"][0].update(permuted="different")),
                 (lambda r:r["writer"]["retry"].update(operationId="different")),
                 (lambda r:r["writer"]["conflict"]["error"].update(code="STALE_REVISION")),
                 (lambda r:r["writer"]["after"].clear()),(lambda r:r["writer"].update(branchCount=2))]
    for change in alterations:
        changed=copy.deepcopy(report)
        change(changed)
        try:
            validate(repo,changed)
        except ValueError:
            continue
        raise ValueError("accepted changed canonical-intent observation")
    return {"observed":result,"refusedChanges":len(alterations)}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo",type=Path)
    parser.add_argument("observations",type=Path)
    choice=parser.add_subparsers(dest="action",required=True)
    choice.add_parser("control")
    args=choice.add_parser("sign")
    for name in ("frozen","output"):
        args.add_argument(name,type=Path)
    for name in ("pin","subject","manifest"):
        args.add_argument(name)
    args=parser.parse_args()
    if args.action=="control":
        print(json.dumps(controls(args.repo,json.loads(args.observations.read_bytes()))))
    else:
        print(json.dumps(review(args.repo,args.frozen,args.observations,args.pin,args.subject,args.manifest,args.output,
                                criterion=CRITERION,validator=validate,claims=claims)))
