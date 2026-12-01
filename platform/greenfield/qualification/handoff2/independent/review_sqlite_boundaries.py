"""Detached INT-01/02 checks against native SQLite receipts, immutable events and subscription frames."""
import argparse
import base64
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess

from review_contracts import git, require, review, sha

HERE = Path(__file__).resolve().parent
TABLES = ["sobol_org_events", "sobol_control_commits", "sobol_control_declared_effects", "sobol_control_input_imports"]
PAYLOAD = b"public fixture\n"


def git_object(kind, content):
    return hashlib.sha1(kind + b" " + str(len(content)).encode() + b"\0" + content).hexdigest()


def committed(case):
    cmd, reply, after = case["input"], case["reply"], case["committed"]
    scope, old, work = cmd["scope"], cmd["expected"]["branchRevision"], cmd["workOrderId"]
    require(cmd["op"] == "control.stageInput" and scope["extent"] == "subtree" and scope["rootId"] is None and
            cmd["files"] == [{"path":"public.txt","contentBase64":base64.b64encode(PAYLOAD).decode(),"executable":False}], "wrong native input")
    before = {"revision":old, **{name:[] for name in ("events","projection","journal","receipts","intents")}}
    require(case["before"] == before and after["revision"] == old + 2 == reply["branchRevision"], "before cut or graph revision differs")
    require(reply["requestId"] == cmd["requestId"] and reply["scope"] == scope and reply["workOrderId"] == work and
            reply["activationGeneration"] == cmd["expected"]["activationGeneration"] and
            reply["policyRevision"] == cmd["expected"]["policyRevision"], "replayed receipt belongs to another request or scope")
    (commit,), (receipt,), (intent,) = after["journal"], after["receipts"], after["intents"]
    effect, = cmd["declaredEffects"]
    require(effect["actionDigest"] == "sha256:"+sha(b"fixture effect") and
            reply["declaredEffects"] == [effect] and re.fullmatch(r"[a-f0-9-]{36}", effect["operationId"]), "different effect fixture")
    require(commit["seq"] == reply["commitSeq"] and commit["rev"] == reply["branchRevision"] and commit["branch"] == scope["branchId"]
            and commit["operation"] == cmd["op"] and commit["event_type"] == "workOrder.changed" and
            commit["request"] == cmd["requestId"] and re.fullmatch(r"[a-f0-9-]{36}",commit["operation_id"]), "wrong native journal row")
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", commit["digest"]) and
            receipt == {"request":cmd["requestId"],"digest":commit["digest"],"response":reply} and
            intent == {"order_id":work,"token":effect["operationId"],"action_digest":effect["actionDigest"],"origin_commit":commit["seq"]},
            "receipt or external intent is missing, repeated or detached")
    blob = git_object(b"blob", PAYLOAD)
    tree = git_object(b"tree", b"100644 public.txt\0" + bytes.fromhex(blob))
    item, = reply["inputs"]
    require(item["oid"] == blob and item["digest"] == "sha256:"+sha(PAYLOAD) and item["path"] == "public.txt" and
            reply["tree"] == tree and reply["reviewInputPath"] == "public.txt", "different retained file or tree")
    rows = {r["kind"]:r for r in after["projection"]}
    require(len(after["projection"]) == len(rows) == len(after["events"]) == 2, "partial event/projection tuple")
    for step, (kind, identity, ref_kind, oid) in enumerate((
        ("workspace",reply["workspaceId"],"workspace-tree",tree), ("artifact",item["id"],"artifact",blob)), 1):
        row, event = rows[kind], after["events"][step-1]
        version = json.loads(event["body"])
        refs = [{"kind":ref_kind,"oid":oid}]
        require(event["rev"] == old + step and event["kind"] == "put" and
                event["value"] == sha(event["body"].encode()) and row["key"] == event["subject"] == version["key"] and
                version["origin"] == identity == row["id"] and row["parent"] == work and version["kind"] == kind and
                row["refs"] == version["refs"] == refs, "immutable version differs from projected relation or public receipt")
    return commit


def atomic(case):
    committed(case)
    before, after = case["before"], case["committed"]
    require([x["table"] for x in case["faults"]] == TABLES and
            all(x == {"table":table,"refusal":"qualification_abort_"+table,"visible":before} for x,table in zip(case["faults"],TABLES)),
            "staged prefix escaped a genuine SQLite statement failure")
    require(case["pre"] == {"signal":"SIGKILL","acknowledged":False,"witness":"before-receipt","visible":before} and
            case["snapshot"] == case["snapshotAfter"] == before, "private reader observed intermediate state or process death left a partial tuple")
    reply_hash=sha(json.dumps(case["reply"],separators=(",",":"),ensure_ascii=False).encode())
    require(case["post"] == {"signal":"SIGKILL","acknowledged":False,"witness":"before-ack "+reply_hash} and
            case["reopened"] == after, "retry after committed writer death produced a different result or duplicate")
    return 8


def atomic_claims(pin):
    # The detached atomic() check has validated both process-death cuts and the independent WAL reader.
    facts = (
        ("positive", "/cases/0/committed",
         "The native event versions, projected rows, receipt and declared effect share one committed writer result."),
        ("concurrency", "/cases/0/snapshotAfter",
         "A read transaction spanning the writer commit retains the full pre-state while a new reader sees the full committed tuple."),
        ("crash-restart", "/cases/0/post",
         "SIGKILL before the receipt insertion leaves the pre-state. After commit and loss of the acknowledgement, retry returns the original receipt and one effect intent."),
    )
    return [{"invariant":"INV-05", "dimension":dimension, "outcome":"observed",
             "evidence":pin, "pointer":pointer, "check":check} for dimension, pointer, check in facts]


def latch(case):
    row=committed(case)
    before, after = case["cut"], row["seq"]
    early = case["schedule"] == "before-capture"
    require(case["opening"] == {"readPoint":{"branchId":row["branch"],"commitSeq":before,
                "branchRevision":case["before"]["revision"]},"orders":[case["input"]["workOrderId"]]},
            "opening Office snapshot differs from the native stream cut")
    require(case["schedule"] in ("before-capture","after-capture") and
            case["boundaries"] == (["registered","committed","captured"] if early else ["registered","captured","committed"])
            and case["fallbackArms"] == 0 and after == before+1, "wrong latch sequence or recovered by idle polling")
    frames = case["frames"]
    require([f["deliveredThroughCommitSeq"] for f in frames] == ([after] if early else [before,after]) and
            all(f["kind"] == "events" and f["scope"] == case["input"]["scope"] and f["readPoint"]["commitSeq"] == f["deliveredThroughCommitSeq"]
                and f["readPoint"]["branchId"] == row["branch"] for f in frames), "wrong snapshot/tail prefix or scope")
    require(len(frames[-1]["events"]) == 1 and (early or frames[0]["events"] == []), "lost, duplicated or early delivery")
    event = frames[-1]["events"][0]
    require(event["id"] == event["transactionId"] == row["operation_id"] and
            event["commitSeq"] == after and event["type"] == row["event_type"] and event["subjectId"] == case["input"]["workOrderId"]
            and event["branchId"] == row["branch"] and event["branchRevision"] == row["rev"] and
            (event["transactionIndex"],event["transactionCount"]) == (0,1), "tail does not match the durable committed transaction")
    return 1


def rejects(check, source, alter):
    changed=copy.deepcopy(source)
    alter(changed)
    require(source!=changed, "inert negative control")
    try:
        check(changed)
    except (ValueError, KeyError, TypeError, IndexError):
        return
    raise ValueError("detached checker accepted a corrupted observation")


def validate(repo, report, criterion):
    require(report["format"] == "sobol.sqlite-boundaries.v1" and report["source"] == git(repo,"HEAD") and
            report["productTree"] == git(repo,"HEAD:product"), "different source or product")
    for key, name in (("observerSha256","observe_sqlite_boundaries.mjs"),("fixtureSha256","concurrent-office.mjs")):
        path=HERE/name
        committed_bytes=subprocess.check_output(["git","-C",str(repo),"show","HEAD:"+str(path.relative_to(repo))])
        require(report[key] == sha(committed_bytes) == sha(path.read_bytes()), "unbound observer or fixture")
    cases=report["cases"]
    require([c["schedule"] for c in cases] == ["transaction","before-capture","after-capture"], "missing or repeated schedule")
    if criterion=="INT-01":
        case = cases[0]
        count=atomic(case)
        for alter in (lambda r:r["committed"]["events"].pop(),lambda r:r["committed"]["projection"][0].update(parent="outside"),
                      lambda r:r["committed"]["receipts"].clear(),lambda r:r["committed"]["intents"][0].update(origin_commit=0),
                      lambda r:r["faults"][-1].update(visible=r["committed"]),lambda r:r["pre"].update(visible=r["committed"]),
                      lambda r:r.update(snapshotAfter=r["committed"]),lambda r:r["reopened"]["intents"].append(r["committed"]["intents"][0]),
                      lambda r:r["post"].update(witness="before-ack "+"0"*64)):
            rejects(atomic,case,alter)
        return count
    require(criterion=="INT-02","unexpected reviewer scope")
    count=sum(latch(c) for c in cases[1:])
    for alter in (lambda r:r["frames"][-1]["events"].clear(),lambda r:r["frames"][-1]["events"].append(r["frames"][-1]["events"][0]),
                  lambda r:r["frames"][0].update(deliveredThroughCommitSeq=r["cut"]+1),
                  lambda r:r["frames"][-1]["events"][0].update(transactionId="different"),
                  lambda r:r.update(fallbackArms=1),lambda r:r["boundaries"].reverse()):
        rejects(latch,cases[2],alter)
    return count


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("criterion", choices=("INT-01","INT-02"))
    parser.add_argument("repo",type=Path)
    parser.add_argument("observations",type=Path)
    options=parser.add_subparsers(dest="action",required=True)
    options.add_parser("check")
    signer=options.add_parser("sign")
    for name in ("frozen","output"):
        signer.add_argument(name,type=Path)
    for name in ("pin","subject","manifest"):
        signer.add_argument(name)
    args=parser.parse_args()
    def validator(repo,record):
        return validate(repo,record,args.criterion)
    if args.action=="check":
        print(validator(args.repo.resolve(),json.loads(args.observations.read_bytes())))
    else:
        print(json.dumps(review(args.repo.resolve(),args.frozen,args.observations,args.pin,args.subject,args.manifest,args.output,
                                criterion=args.criterion,validator=validator,
                                claims=atomic_claims if args.criterion=="INT-01" else None),sort_keys=True))
