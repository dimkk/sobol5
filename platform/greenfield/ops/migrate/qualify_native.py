#!/usr/bin/env python3
"""Run inert import commands through the native T3 fixture process, then inspect independent stores."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import uuid

import discover_git
import native_inventory
import stage_inventory as e1


def qualify(cli):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        source = root / "legacy"
        source.mkdir()
        raw_repo = source / "source.git"
        subprocess.run(["git", "init", "--quiet", "--bare", raw_repo], check=True)
        def git(*args, data=None):
            return subprocess.check_output(["git", "--git-dir", raw_repo, *args], input=data).strip().decode()
        proof = "refs/e1/raw-fixture"
        def revise(value):
            blob = git("hash-object", "-w", "--stdin", data=value)
            git("update-ref", proof, blob)
        db = root / "rehearsal.sqlite"
        branch = "e1-rehearsal"
        def native(op):
            out = subprocess.check_output(["node", "--disable-warning=ExperimentalWarning", cli, db],
                                          input=json.dumps(op).encode())
            return json.loads(out)
        native({"op": "init", "branch": branch})
        def view():
            return native({"op": "view", "branch": branch})
        key = b"synthetic-rehearsal-key".ljust(32, b".")
        dataset = str(uuid.uuid4())
        store = root / "private-stage"
        def stage():
            raw = e1.canonical(discover_git.inspect(source, identity_key=key))
            return e1.stage(raw, store, dataset, str(uuid.uuid4()))["step"]
        def plan(step):
            return native_inventory.prepare(store, step, view())

        revise(b"original bytes")
        first = stage()
        one = plan(first)
        assert len(one["commands"]) == 2
        # Processor crash after one successful mutation: the persisted receipt
        # recovers its exact reply and replanning emits only the remaining entity.
        a, b = one["commands"]
        ack = native(a)
        assert native(a) == ack
        assert plan(first)["commands"] == [b]
        native(b)
        assert plan(stage())["commands"] == []
        original = view()
        assert original["at"] == 2
        revise(b"revised bytes")
        new_step = stage()
        change = plan(new_step)
        assert len(change["commands"]) == 1
        native(change["commands"][0])
        latest = view()
        assert latest["at"] == 3
        assert {e["id"] for e in original["entities"]} == {e["id"] for e in latest["entities"]}
        assert sorted(len(e["refs"]) for e in latest["entities"]) == [1, 2]
        assert all(e["state"] == "legacy-observed" and e["kind"] == "knowledge" for e in latest["entities"])
        assert plan(new_step)["commands"] == []
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as conn:
            facts = conn.execute("SELECT count(*) FROM sobol_org_events WHERE branch=?", (branch,)).fetchone()[0]
            receipts = conn.execute("SELECT count(*) FROM sobol_org_receipts").fetchone()[0]
            assert facts == receipts == 3
        for entity in latest["entities"]:
            for reference in entity["refs"]:
                obj = subprocess.check_output(["git", "--git-dir", store / "evidence.git", "cat-file",
                                               "blob", reference["oid"]])
                assert json.loads(obj)["codec"] == e1.CODEC
        return {"schema": "sobol.e1.native-rehearsal-drill/v1", "verdict": "pass", "nativeFacts": facts,
                "nativeReceipts": receipts, "instances": len(latest["entities"]), "sourceRevisions": 2,
                "replayedPriorAck": True, "inferenceOrProviderCalls": 0, "productionWrites": 0}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("org_cli", type=Path, help="apps/server/src/sobol/orgCli.ts in the prepared T3 checkout")
    args = p.parse_args()
    print(json.dumps(qualify(args.org_cli.resolve(strict=True)), sort_keys=True))
