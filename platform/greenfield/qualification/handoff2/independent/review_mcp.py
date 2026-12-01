#!/usr/bin/env python3
"""Read-only review of installed native MCP observations on a host separate from the application."""
import argparse
import gzip
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[2]/"ops/release"))
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign
from review_mcp_routes import REVIEW
from review_mcp_reads import READS

MANDATE = ("MC-01","MC-04","MC-05","MC-25","MC-28")
GROUPS = {"core":MANDATE, "read":tuple(READS), "input":("MC-27",), "branches":("MC-09","MC-10"), "scale":("MC-30",), "browser":("MC-16","MC-17")}


def matching(rows, action, name=None):
    return [r for r in rows if r["action"] == action and (name is None or r["request"].get("name") == name)]


def calls(rows, name):
    return matching(rows, "mcp.tools/call", name)


def one(items):
    require(len(items) == 1, "expected one matching native observation")
    return items[0]


def catalog(rows, qualification):
    specs = json.loads((qualification/"contracts/mcp-tools.v1.json").read_bytes())["tools"]
    expected = {item["name"]:item for item in specs}
    versions = json.loads((qualification/"contracts/mcp-tool-catalog.v1.json").read_bytes())["transport"]["mcpProtocolVersionsObserved"]
    listings = matching(rows,"mcp.tools/list")
    require(len(expected)==36 and sorted(row["request"]["protocolVersion"] for row in listings)==sorted(versions), "incomplete native discovery")
    welcome = one(matching(rows,"mcp.initialize"))
    discovery = one(matching(rows,"mcp.server/discover"))
    require(welcome["response"]["protocolVersion"] == welcome["request"]["protocolVersion"]
            and discovery["request"]["protocolVersion"] in discovery["response"]["supportedVersions"]
            and discovery["response"]["resultType"]=="complete", "missing native negotiation")
    for row in listings:
        observed = row["response"]
        require(set(name for name in observed if name.startswith("sobol_"))==set(expected), "wrong tool set")
        for name, item in expected.items():
            require(all(observed[name][key]==item[key] for key in ("inputSchema","outputSchema")), "different MCP contract")
    failures = calls(rows,"sobol_command")
    require(len(failures)==len(listings) and all("not found" in r["error"]["message"].lower() or "unknown tool" in r["error"]["message"].lower() for r in failures), "generic command was not refused")
    return 4+2*len(expected)*len(listings)


def interrupted(rows, cancel):
    marker = "mcp.cancel-and-close-unread-response" if cancel else "mcp.unread-response-close"
    operation = one(matching(rows,marker,"sobol_work_order_create"))
    receipt = operation["response"]
    request = operation["request"]["arguments"]
    lookups = calls(rows,"sobol_operation_get")
    require(receipt["requestId"] == request["requestId"] and receipt["status"] == "succeeded"
            and all(r["request"]["arguments"]["args"]["requestId"] == request["requestId"] and
                    r["response"]["data"]["receipt"] == receipt for r in lookups), "lost result differs from durable lookup")
    if cancel:
        cancellation = one(matching(rows,"mcp.notifications/cancelled"))
        require(len(lookups)==2 and lookups[0]["ordinal"] < cancellation["ordinal"] < operation["ordinal"] < lookups[1]["ordinal"]
                and type(cancellation["request"]["requestId"]) is int and "error" not in cancellation, "cancellation did not follow commit")
    else:
        retry = one(calls(rows,"sobol_work_order_create"))
        require(len(lookups)==1 and lookups[0]["ordinal"] < operation["ordinal"] < retry["ordinal"]
                and retry["request"]["arguments"]==request and retry["response"]==receipt, "retry changed lost result")
    orders = one(calls(rows,"sobol_work_orders_list"))["response"]["data"]["items"]
    require(sum(order["id"]==receipt["resultRef"]["id"] for order in orders)==1, "committed work order missing or repeated")
    return 4


def competing(rows):
    writes = calls(rows,"sobol_work_order_create")
    require(len(writes)==2 and writes[0]["request"]["arguments"]["expected"]==writes[1]["request"]["arguments"]["expected"], "different CAS barriers")
    winner = one([r for r in writes if "response" in r])
    loser = one([r for r in writes if "error" in r])
    require("STALE_REVISION" in loser["error"]["message"], "wrong CAS refusal")
    receipts = [r["response"]["data"]["receipt"] for r in calls(rows,"sobol_operation_get")]
    won = winner["response"]
    lost = one([r for r in receipts if r["status"]=="rejected"])
    require(len(receipts)==2 and won in receipts and won["status"]=="succeeded" and won["requestId"]==winner["request"]["arguments"]["requestId"]
            and lost["error"]["code"]=="STALE_REVISION" and lost["resultRef"] is None and lost["requestId"]==loser["request"]["arguments"]["requestId"]
            and lost["requestId"]!=won["requestId"], "invalid durable competing receipts")
    reads = calls(rows,"sobol_organization_get")
    fixed = one([r for r in reads if r["request"]["arguments"]["readPoint"]["mode"]=="at"])
    before = [r for r in reads if r["ordinal"] < min(w["ordinal"] for w in writes)][-1]
    after = one([r for r in reads if r["ordinal"]>max(w["ordinal"] for w in writes) and r is not fixed])
    require(fixed["response"]["data"]["entities"] == before["response"]["data"]["entities"], "historical graph changed")
    old = {e["id"] for e in before["response"]["data"]["entities"]}
    new = {e["id"] for e in after["response"]["data"]["entities"]}
    require(old <= new and len(new-old)==2 and won["resultRef"]["id"] in new-old, "wrong committed graph delta")
    journal = one(matching(rows,"receiver.read-only-sqlite"))["rows"]
    require(sorted(journal)==sorted([[r["requestId"],r["operationId"],r["status"]] for r in receipts]), "journal differs from API")
    return 7


def bootstrap(rows):
    owner = matching(rows,"native.owner-rpc")
    def rpc(name):
        return [r for r in owner if r["request"]["payload"]["operation"]==name and r["response"]["_tag"]=="Success"]
    creates = rpc("organization.create")
    require(len(creates)==3, "missing owner bootstrap calls")
    first,retry,fresh = creates
    require(first["request"]==retry["request"] and first["response"]==retry["response"]
            and all(r["response"]["value"]["status"]=="succeeded" for r in creates), "duplicate bootstrap changed")
    require("FORBIDDEN" in one(calls(rows,"sobol_organization_create"))["error"]["message"], "missing unauthorized bootstrap refusal")
    branch = one(one(rpc("branches.list"))["response"]["value"]["data"]["items"])
    require(branch["executionState"]=="paused" and branch["activationGeneration"]==0 and
            one(rpc("resources.get"))["response"]["value"]["data"]["groups"]==[], "bootstrap activated or supplied funds")
    before, after = [r["rows"] for r in matching(rows,"receiver.read-only-sqlite")]
    scopes=[r["response"]["value"]["resultRef"]["scope"] for r in (first,fresh)]
    require(len(before)==1 and len(after)==2 and before[0] in after
            and before[0][:2]==[scopes[0]["organizationId"],scopes[0]["branchId"]]
            and {tuple(row[:2]) for row in after}=={(s["organizationId"],s["branchId"]) for s in scopes}
            and len({v for row in after for v in row})==6, "bootstrap reused organization, branch or advisor")
    return 6


def evaluate(case, rows, qualification):
    require(rows and all(r.get("ordinal")==i for i,r in enumerate(rows,1)), "missing or reordered raw MCP observations")
    if case == "MC-30":
        from review_mcp_scale import bounded_context
        return bounded_context(rows)
    if case == "MC-27":
        from review_mcp_input import verify
        return verify(rows, qualification)
    if case in READS:
        return READS[case](rows)
    if case in REVIEW:
        return REVIEW[case](rows)
    if case=="MC-01":
        return catalog(rows,qualification)
    if case in ("MC-04","MC-25"):
        return interrupted(rows,case=="MC-25")
    if case=="MC-05":
        return competing(rows)
    require(case=="MC-28","criterion outside the reviewer mandate")
    return bootstrap(rows)


def read_journal(case, row, reports):
    name = case + ".json.gz"
    require(row["evidence"] == name, "unexpected MCP evidence filename")
    raw = read_pinned(reports / name, row["sha256"], 8 << 20)
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        body = stream.read((32 << 20) + 1)
    require(len(body) <= 32 << 20, "oversized raw MCP trace")
    rows = json.loads(body)
    require(isinstance(rows, list) and len(rows) == row["observations"], "missing raw observations")
    return raw, rows


def inspect_case(case, row, reports, qualification):
    state = row["status"]
    require(state in {"PASS", "FAIL", "PARTIAL", "NOT_RUN"}, "unknown MCP outcome")
    if state == "NOT_RUN":
        return "not_run", 0, 0, None
    raw, rows = read_journal(case, row, reports)
    if state == "PASS":
        return "pass", len(rows), evaluate(case, rows, qualification), raw
    return ("fail" if state == "FAIL" else "not_run"), len(rows), 0, raw


def review(frozen, subject_sha, manifest_sha, qualification, reports, index_sha, output, group="core"):
    mandate = GROUPS[group]
    dossier = frozen/"dossier"
    manifest = object_record(dossier/"manifest.json",manifest_sha)
    subject = object_record(dossier/"subject.json",subject_sha)
    require(manifest["subject"]==subject_sha and subject["profile"]==H2_PROFILE,"unexpected release subject")
    runtime, worker = validate_h2_delivery(dossier,subject["inputs"])
    scope_hash = subject["inputs"]["migrationScope"]
    source = object_record(dossier/"objects"/scope_hash,scope_hash)["source"]
    checkout = subprocess.check_output(["git","-C",qualification,"rev-parse","HEAD"],text=True).strip()
    require(checkout==source,"review checkout differs from release")
    raw_index = read_pinned(reports/"index.json",index_sha)
    report = json.loads(raw_index)
    require(report["schema"]=="sobol.installed-mcp-cases.v1" and
            report["subject"]=={"runtimeSha256":runtime["tarSha256"],"generation":runtime["generation"]},"different installed receiver subject")
    require(set(report["cases"])=={f"MC-{i:02}" for i in range(1,31)},"wrong installed case inventory")
    paths = ("MCP_ACCEPTANCE.md","native_mcp.py","installed.py","office_mcp_scenario.py","resource_scenario.py","mcp_receiver_owner.mjs",
             "mcp_receiver_office.mjs","mcp_receiver_push.py","mcp_receiver_branches.py","mcp_receiver_scale.py","mcp_receiver_evidence.py",
             "installed_mcp_cases.py","contracts/mcp-tools.v1.json","contracts/mcp-tool-catalog.v1.json","contracts/fixtures/requests.valid.json")
    require(report["verifierFiles"]=={name:sha((qualification/name).read_bytes()) for name in paths},"receiver source differs from checkout")
    output.mkdir()
    (output/"receiver-index.json").write_bytes(raw_index)
    files = {"receiver-index.json":index_sha}
    receipts = {}
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp)/"review.key"
        public = output/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",public],check=True)
        signer = key_identity(public)
        require(signer not in subject["producerKeys"],"producer cannot sign installed receiver observations")
        trust = output/"trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{signer:{"criteria":list(mandate),"publicKey":public.read_text()}}}))
        trust_sha = sha(trust.read_bytes())
        for case in mandate:
            row = report["cases"][case]
            verdict, executed, assertions, raw = inspect_case(case, row, reports, qualification)
            observed = [index_sha]
            if raw is not None:
                name = row["evidence"]
                (output/name).write_bytes(raw)
                files[name]=row["sha256"]
                observed.append(row["sha256"])
            idx = output/(case+".index.json")
            idx.write_bytes(canonical({"format":"sobol.h2-execution.v1","subject":subject_sha,"criterion":case,"installed":True,
                "source":source,"runtimeSha256":runtime["tarSha256"],"workerSha256":worker["archiveSha256"],
                "counts":{"executed":executed,"assertions":assertions,"failed":int(verdict=="fail"),"skipped":int(verdict=="not_run")},
                "observations":observed}))
            files[idx.name]=sha(idx.read_bytes())
            receipt=output/(case+".receipt.json")
            receipts[receipt.name]=sign(dossier,subject_sha,H2_PROFILE,trust,trust_sha,signer,key,case,verdict,[idx],receipt)
        package=output/"review.json"
        package.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,
            "subject":subject_sha,"source":source,"reviewer":signer,"trust":{"path":"trust.json","sha256":trust_sha},"receipts":receipts,"evidence":files}))
        return {"review":sha(package.read_bytes()),"trust":trust_sha}


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for item in ("frozen","reports","output"):
        p.add_argument("--"+item,required=True,type=Path)
    for item in ("subject","manifest","index"):
        p.add_argument("--"+item,required=True)
    p.add_argument("--group", choices=GROUPS, default="core")
    args=p.parse_args()
    print(json.dumps(review(args.frozen,args.subject,args.manifest,HERE.parent,args.reports,args.index,args.output,args.group)))
