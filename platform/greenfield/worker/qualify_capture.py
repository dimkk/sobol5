#!/usr/bin/env python3
"""Qualify the production observation helper using an independent rootless OCI and Git store."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid

import worker
import worker_capture as capture


def main(receipt_path):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        store = root / "assets.git"
        subprocess.run(["git", "init", "--bare", store], check=True, stdout=subprocess.DEVNULL)
        report = json.dumps({"decision": "repair", "challenge": uuid.uuid4().hex}).encode()
        def blob(data):
            return capture.git(store, ["hash-object", "-w", "--stdin"], data).decode().strip()
        entry = (capture.HERE / "fixtures" / "shared-canvas.mjs").read_bytes()
        source_oid, report_oid = blob(entry), blob(report)
        tree = capture.git(store, ["mktree"], f"100644 blob {source_oid}\tapp.mjs\n".encode()).decode().strip()
        thread = str(uuid.uuid4())
        generation = "1"
        preview = {"runtime":"node", "entry":"app.mjs", "args":["/state/score.json","41073"], "url":"http://127.0.0.1:41073/"}
        req = {"sourceTree":tree,"reportOid":report_oid,"thread":thread,"generation":1,"preview":preview}
        def invoke(payload):
            result = subprocess.run([sys.executable, "-I", str(capture.HERE/"worker_capture.py"), str(store)],
                                    input=json.dumps(payload).encode(), capture_output=True, timeout=185, check=True)
            return json.loads(result.stdout)
        summary = {}
        try:
            for action in ("report","screenshot"):
                key = hashlib.sha256((thread + action).encode()).hexdigest()
                payload = req | {"kind":action,"binding":key}
                observation = invoke(payload)
                if observation.get("failed") or observation.get("sourceTree") != tree or observation["reportOid"] != report_oid:
                    raise RuntimeError("Rootless worker failed to observe the supplied bytes")
                # A lost reply can recover exactly the same object without starting the worker again.
                if observation != invoke(payload | {"recover":True}):
                    raise RuntimeError("Worker readback does not reproduce the original receipt")
                if observation["reportSha256"] != hashlib.sha256(report).hexdigest():
                    raise RuntimeError("Report bytes changed")
                if action == "report":
                    if observation.pop("stdout").encode() != report:
                        raise RuntimeError("Worker returned a different signed report")
                else:
                    png=capture.checked_blob(store,observation["pngOid"],capture.MAX_PNG)
                    if hashlib.sha256(png).hexdigest()!=observation["pngSha256"] or len(png)!=observation["sizeBytes"]:
                        raise RuntimeError("PNG payload differs from worker observation")
                    (receipt_path.parent / "worker.png").write_bytes(png)
                summary[action]=observation
            if summary["report"]["workerId"]!=summary["screenshot"]["workerId"]:
                raise RuntimeError("Separate actions used distinct worker bindings")
            terminal = {"retire":True,"thread":thread,"generation":1}
            if invoke(terminal)!={"retired":True} or invoke(terminal)!={"retired":True}:
                raise RuntimeError("Terminal retirement cannot be replayed")
            name,_=worker.binding("office-"+thread,generation)
            if worker.engine("container","exists",name,check=False).returncode!=1:
                raise RuntimeError("Isolated worker still running after terminal retirement")
            late=req | {"kind":"screenshot","binding":hashlib.sha256((thread+"late").encode()).hexdigest()}
            if invoke(late)!={"failed":True} or worker.engine("container","exists",name,check=False).returncode!=1:
                raise RuntimeError("Retired rootless worker was reactivated by a late invocation")
            summary["terminalRetirement"]="observed"
            summary["sourceEntryOid"]=source_oid
            summary["generation"]=int(generation)
            receipt_path.write_text(json.dumps(summary, indent=2)+"\n")
        finally:
            name, labels = worker.binding("office-"+thread, generation)
            lookup = worker.engine("container","exists",name,check=False)
            if lookup.returncode == 0:
                ref=worker.inspect("container",name)["Id"]
                subprocess.run([*capture.CLI, "retire", ref, "office-"+thread, generation],check=True)
            for volume in (name+"-state",name+"-work"):
                if worker.engine("volume","exists",volume,check=False).returncode==0:
                    worker.validate_volume(worker.inspect("volume",volume),volume,labels)
                    worker.engine("volume","rm",volume)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("receipt", type=Path)
    main(parser.parse_args().receipt.resolve())
