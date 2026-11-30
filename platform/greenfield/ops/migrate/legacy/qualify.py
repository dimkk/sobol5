#!/usr/bin/env python3
"""Check synthetic passport/home/task/message/config import against SQL and exact source bytes."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import uuid

import import_capture as adapter


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def seed(root, dataset, label):
    files = {
        "matryoshkas/advisor/MATRYOSHKA.yaml": encode({"id":"counsel","status":"active","default_model":"historical-local"}),
        "matryoshkas/advisor/CONTRACT.md": b"Historical prose; preserve for review.",
        "matryoshkas/keeper/MATRYOSHKA.yaml": encode({"id":"keeper","parent":"counsel","status":"active"}),
        "matryoshkas/keeper/memory/INDEX.md": b"Historical context without execution rights.",
        "matryoshkas/keeper/skills/INDEX.md": b"Unactivated synthetic skill.",
        "tracker/EXPORT.json": encode({"format":"sobol.legacy-tracker.v1","full_export_verified":False,
            "tasks":[{"id":"unfinished","owner":"keeper","status":"in_progress","title":"Count synthetic observations."}],
            "messages":[{"id":"first","from":"counsel","to":"keeper","task":"unfinished","text":label}]}),
        "runtime/models.json": encode({"format":"sobol.legacy-models.v1","entries":[{"id":"old-model","transport":"loopback","capabilities":["text"]}]}),
        "runtime/mcp.json": encode({"format":"sobol.legacy-mcp.v1","entries":[{"id":"old-mcp","transport":"stdio","capabilities":["read"]}]}),
        "legacy/UNKNOWN.bin": b"Unclassified fixture\x00byte\xff",
    }
    for path, raw in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    (root / "capture.json").write_bytes(encode({"format":"sobol.legacy-synthetic-capture.v1","synthetic":True,
                      "dataset":dataset,"files":{p:sha(data) for p,data in files.items()}}))
    return files


def check(db, gitdir, branch, files, expected_counts):
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        conn.execute("BEGIN")
        facts = conn.execute("""SELECT e.rev,e.subject,e.value,v.body FROM sobol_org_events e
                 LEFT JOIN sobol_org_versions v ON e.value=v.digest WHERE e.branch=? ORDER BY e.rev""", (branch,)).fetchall()
        receipts = dict(conn.execute("SELECT request,reply FROM sobol_org_receipts").fetchall())
        assert [rev for rev, _, _, _ in facts] == list(range(1, len(facts)+1))
        latest = {}
        for rev, target, digest, body in facts:
            assert sha(body.encode()) == digest
            ack = [json.loads(r) for r in receipts.values() if json.loads(r).get("at") == rev]
            assert len(ack) == 1 and ack[0]["digest"] == digest and ack[0]["key"] == target and ack[0]["branch"] == branch
            e = json.loads(body)
            assert e["key"] == target
            latest[target] = e
        assert len(facts) == len(receipts)
    counts = dict(collections.Counter(e["kind"] for e in latest.values()))
    assert counts == expected_counts
    seen = {}
    for entity in latest.values():
        assert "model" not in entity and entity.get("state","").startswith("legacy-")
        for ref in entity["refs"]:
            assert ref["kind"] == "legacy-source"
            oid = ref["oid"]
            found = subprocess.check_output(["git","--git-dir",gitdir,"rev-parse","refs/sobol/legacy-assets/"+oid]).strip().decode()
            assert found == oid
            data = subprocess.check_output(["git","--git-dir",gitdir,"cat-file","blob",oid])
            assert hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()==oid
            seen[data] = entity
    assert all(raw in seen for raw in files.values())
    seats = [e for e in latest.values() if e["kind"]=="matryoshka"]
    root = next(e for e in seats if e["parent"] is None)
    child = next(e for e in seats if e["parent"]==root["key"])
    duty = next(e for e in latest.values() if e["kind"]=="obligation")
    assert duty["parent"]==child["key"] and duty["state"]=="legacy-in-progress"
    first = next(e for e in latest.values() if e["kind"]=="message" and all(l["rel"]!="corrects" for l in e["links"]))
    assert first["parent"]==root["key"] and {l["to"] for l in first["links"]}=={child["key"],duty["key"]}
    assert seen[files["legacy/UNKNOWN.bin"]]["state"]=="legacy-quarantined"
    assert len([e for e in latest.values() if e.get("state")=="legacy-disabled"])==2
    return len(facts)


def qualify(cli):
    with tempfile.TemporaryDirectory() as tmp:
        w=Path(tmp)
        root, store, db = w/"closed-synthetic-input", w/"private-stage", w/"rehearsal.sqlite"
        root.mkdir()
        dataset, op = str(uuid.uuid4()),str(uuid.uuid4())
        branch="e1-synthetic-org"
        first = seed(root,dataset,"first unmodified message")
        def run(operation,**kw): return adapter.run(root,store,db,cli,branch,operation,**kw)
        def interrupt(n):
            if n==3: raise InterruptedError("reviewer crash")
        try: run(op,fault=interrupt)
        except InterruptedError: pass
        else: raise AssertionError("crash did not interrupt")
        receipt=run(op)
        expected={'matryoshka':2,'instruction':1,'knowledge':4,'skill':1,'obligation':1,'message':1,'artifact':4}
        facts=check(db,store/"legacy-assets.git",branch,first,expected)
        assert receipt==run(op) and receipt["at"]==facts
        repeat=run(str(uuid.uuid4()))
        assert repeat["at"]==facts and repeat["targetDigest"]==receipt["targetDigest"]
        assert set(receipt["unresolved"])=={"unclassified_capture_record","incomplete_tracker_export"}
        second=seed(root,dataset,"corrected communication")
        try: run(op)
        except ValueError:pass
        else:raise AssertionError("changed input reused operation")
        second_op=str(uuid.uuid4())
        rerun=run(second_op)
        corrected=check(db,store/"legacy-assets.git",branch,second,{**expected,"message":2})
        assert corrected==facts+2 and rerun["at"]==corrected
        assert run(str(uuid.uuid4()))["at"]==corrected
        # Replay the historical acknowledgment with the original closed input:
        # already accepted new revisions must remain present.
        seed(root,dataset,"first unmodified message")
        assert run(op)==receipt
        assert adapter.native(cli,db,{"op":"view","branch":branch})["at"]==corrected
        return {"format":"sobol.e1.legacy-capture-qualification.v1","result":"pass",
                "sourceFiles":len(first),"initialKinds":expected,"initialRevision":facts,
                "afterCorrection":corrected,"sameSourceAdditionalWrites":0,"additionalMessageVersions":1,
                "crashAfterWrites":3,"unknownBytesRecovered":True,"configurationEnabled":False,
                "sourceEnabledForExecution":False,"productionWrites":0}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("native_cli",type=Path)
    args=p.parse_args()
    print(json.dumps(qualify(args.native_cli.resolve(strict=True)),sort_keys=True))
