"""Apply single-evidence substitutions to original installed variant receipts; all must be rejected."""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import tempfile

from compare_experiment_worlds import VARIANTS, WORLD_SCHEMA, OP_SCHEMA, compare, digest, one


def run_controls(sources, fixture):
    original = {key:json.loads(path.read_bytes()) for key,path in sources.items()}
    def rows(doc):
        return doc.get("verified", doc.get("completed", []))
    def world(doc):
        return one(rows(doc),"schema",WORLD_SCHEMA)
    def first(doc):
        return next(s for s in rows(doc) if s.get("schema")==OP_SCHEMA and s.get("stepId")=="S02")
    def rebind(doc):
        for record in rows(doc):
            if record.get("schema")==OP_SCHEMA:
                record["worldSha256"]=digest(world(doc))
    def reused_install(doc):
        world(doc)["installationSha256"]=world(original["api"])["installationSha256"]
        rebind(doc)
    def other_runtime(doc):
        world(doc)["runtimeSha256"]=doc["runtimeSha256"]="1"*64
        rebind(doc)
    def alter_input(doc):
        first(doc)["request"]["args"]["label"] += " changed"
    def reseal_input(doc):
        alter_input(doc)
        first(doc)["requestSha256"]=digest(first(doc)["request"])
    def relabel_actor(doc):
        rec=first(doc)
        rec["actorRef"]=rec["response"]["audit"]["actorRef"]="installation-owner"
        rec["responseSha256"]=digest(rec["response"])
    def swap_result(doc):
        rec=first(doc)
        rec["response"]=copy.deepcopy(first(original["api"])["response"])
        rec["responseSha256"]=digest(rec["response"])
    def report_ui_only(doc):
        first(doc)["physical"]["visibleReceipt"]=False
    def false_ui_id(doc):
        first(doc)["physical"]["uiRequestId"]=first(original["api"])["requestId"]
    def duplicate(doc):
        rows(doc).append(copy.deepcopy(first(doc)))
    controls=[
        ("copied-installation","mcp",reused_install,"variants reuse an installation"),
        ("different-runtime","office",other_runtime,"worlds use different installations"),
        ("different-canonical-bytes","api",alter_input,"canonical input or result differs"),
        ("resealed-input-digest","mcp",reseal_input,"different command intent"),
        ("substituted-owner-identity","mcp",relabel_actor,"missing authorized client identity"),
        ("other-world-native-receipt","office",swap_result,"different command intent"),
        ("ui-without-visible-receipt","office",report_ui_only,"missing physical UI acknowledgement"),
        ("ui-with-other-request","office",false_ui_id,"missing physical UI acknowledgement"),
        ("duplicate-step","api",duplicate,"duplicate owner step"),
    ]
    baseline = compare(sources,fixture)
    results = []
    with tempfile.TemporaryDirectory(prefix="sobol-detached-matrix-") as directory:
        for name,variant,change,reason in controls:
            doc=copy.deepcopy(original[variant])
            change(doc)
            target=Path(directory)/(name+".json")
            target.write_text(json.dumps(doc,sort_keys=True))
            try:
                compare({**sources,variant:target},fixture)
            except (KeyError,ValueError) as exc:
                if reason not in str(exc):
                    raise AssertionError(f"{name} produced an unexpected diagnostic") from exc
                results.append({"control":name,"variant":variant,"observedRefusal":str(exc)})
            else:
                raise AssertionError(name+" did not invalidate the substituted evidence")
    return {"schema":"sobol.h2.e2e02.surface-parity-controls.v1","baselineDisposition":baseline["disposition"],
            "fixtureSha256":hashlib.sha256(fixture.read_bytes()).hexdigest(),
            "sourceReceipts":{key:hashlib.sha256(path.read_bytes()).hexdigest() for key,path in sources.items()},"controls":results}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in VARIANTS:
        p.add_argument("--"+name,type=Path,required=True)
    p.add_argument("--fixture",type=Path,default=Path(__file__).parent/"fixtures/scenarios/E2E-02-history-fork-experiment.json")
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    result=run_controls({v:getattr(args,v) for v in VARIANTS},args.fixture)
    with args.output.open("x") as stream:
        json.dump(result,stream,sort_keys=True,indent=2)
        stream.write("\n")
