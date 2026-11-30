#!/usr/bin/env python3
"""Rehearse a bounded cutover on a disposable synthetic installation; no production route."""
import argparse
import contextlib
import hmac
import json
import multiprocessing
import os
import sqlite3
from pathlib import Path
import subprocess
import tempfile
import uuid

import discover_git
import native_inventory
import stage_inventory as e1
from rehearsal import fenced_switch as fence
from rehearsal import reconcile


class Fixture:
    def __init__(self, root, cli):
        self.root, self.cli = root, cli
        self.install = root / "installation"
        fence.install_fixture(self.install)
        self.source_root = root / "source"
        self.source_root.mkdir(mode=0o700)
        self.source = self.source_root / "legacy.git"
        subprocess.run(["git", "init", "--bare", "--quiet", self.source], check=True)
        self.stage = root / "private-stage"
        self.evidence = self.stage / "evidence.git"
        self.db, self.branch = root / "target.sqlite", "e1-cutover"
        self.dataset, self.key = str(uuid.uuid4()), os.urandom(32)
        self.native({"op": "init", "branch": self.branch})

    def native(self, cmd):
        return json.loads(subprocess.check_output(["node", "--disable-warning=ExperimentalWarning", self.cli, self.db],
                                                  input=json.dumps(cmd).encode()))

    def view(self):
        return self.native({"op": "view", "branch": self.branch})

    def update_legacy(self, name, data):
        with fence.writer(self.install, 0, "legacy"):
            oid = reconcile.git(self.source, "hash-object", "-w", "--stdin", data=data).strip()
            reconcile.git(self.source, "update-ref", name, oid)

    def import_observed(self):
        with fence.writer(self.install, 0, "legacy"):
            self._import_observed()

    def _import_observed(self):
        inventory = discover_git.inspect(self.source_root, identity_key=self.key)
        step = e1.stage(e1.canonical(inventory), self.stage, self.dataset, str(uuid.uuid4()))
        if step["sourceCoverage"] != "observed_within_scope" or step["dispositions"]:
            raise ValueError("incomplete synthetic source")
        plan = native_inventory.prepare(self.stage, step["step"], self.view())
        for command in plan["commands"]:
            self.native(command)
        # This codec preserves exact bytes for direct Git blobs, including
        # unknown namespaces. No executable or runtime capability is inferred.
        source_loc = os.fsencode(self.source.relative_to(self.source_root))
        repo_id = inventory["repositories"][0]["id"]
        raw = reconcile.git(self.source, "for-each-ref", "--format=%(refname) %(objectname) %(objecttype)")
        for line in sorted(raw.splitlines()):
            name, oid, kind = line.split(b" ", 2)
            if kind != b"blob":
                continue
            ref_id = hmac.digest(self.key, b"ref\0" + source_loc + b"\0" + name, "sha256").hex()
            origin = e1.ident("sobol.e1.source-ref/v1", self.dataset, repo_id, ref_id)
            content = reconcile.git(self.source, "cat-file", "blob", oid)
            pin = native_inventory.git(self.evidence, "hash-object", "-w", "--stdin", data=content).stdout.decode().strip()
            native_inventory.git(self.evidence, "update-ref", "refs/sobol/e2/bytes/" + pin, pin)
            state = "legacy-preserved" if name.startswith(b"refs/sobol/fixture/") else "legacy-quarantined"
            entity = {"key": "raw." + origin[:36], "kind": "artifact", "state": state, "parent": None,
                      "links": [], "refs": [{"kind": "source-blob", "oid": pin}], "text": "E2 direct blob " + origin}
            view = self.view()
            prior = next((e for e in view["entities"] if e["key"] == entity["key"]), None)
            if prior:
                if prior["kind"] != "artifact" or prior["text"] != entity["text"]:
                    raise ValueError("source identity conflict")
                if all(prior.get(k) == v for k, v in entity.items()):
                    continue
            self.native({"op": "put", "expected": view["at"], "branch": self.branch,
                         "request": e1.ident("sobol.e2.inert-put/v1", self.branch, view["at"], entity), "entity": entity})

    def verify(self):
        return reconcile.audit(self.source, self.evidence, self.db, self.branch, self.dataset, self.key,
                               locator=os.fsencode(self.source.relative_to(self.source_root)))

    def consent(self):
        return {"kind": "synthetic-fixture-decision", "from": "legacy", "to": "candidate",
                "expectedEpoch": 0, "evidenceDigest": fence.digest(self.verify())}

    def journal(self):
        return json.loads((self.install / "maintenance.json").read_bytes())


def crash_switch(f, operation, decision, point):
    def attempt():
        def stop(stage):
            if stage == point:
                os._exit(79)
        fence.activate(f.install, operation, decision, f.verify, stop)
    child = multiprocessing.get_context("fork").Process(target=attempt)
    child.start()
    child.join(10)
    if child.is_alive():
        child.kill()
        child.join()
    assert child.exitcode == 79


@contextlib.contextmanager
def active_writer(f):
    ctx = multiprocessing.get_context("fork")
    ready, release = ctx.Event(), ctx.Event()
    def hold_writer():
        with fence.writer(f.install, 0, "legacy"):
            ready.set()
            if not release.wait(15):
                raise TimeoutError("fixture writer was not released")
    child = ctx.Process(target=hold_writer)
    child.start()
    try:
        assert ready.wait(5)
        yield
    finally:
        release.set()
        child.join(5)
        if child.is_alive():
            child.kill()
            child.join()
        assert child.exitcode == 0


def denied(action, expected_error):
    try:
        action()
    except expected_error:
        return
    raise AssertionError("unexpectedly accepted the blocked operation")


def qualify(cli):
    with tempfile.TemporaryDirectory() as temp, tempfile.TemporaryDirectory() as uncertain:
        f = Fixture(Path(temp), cli)
        f.update_legacy("refs/sobol/fixture/first", b"first\x00raw\x80")
        f.update_legacy("refs/sobol/fixture/second", b"second")
        f.import_observed()
        first = f.verify()
        assert (first["verdict"], first["sourceRefs"], first["retainedRawBlobs"]) == ("pass", 2, 2)
        # Verify malformed copies independently without altering the source target.
        def copy_db(name):
            output = f.root / name
            with contextlib.closing(sqlite3.connect(f.db)) as src, contextlib.closing(sqlite3.connect(output)) as dst:
                src.backup(dst)
            return output
        no_receipts = copy_db("missing-receipts.sqlite")
        with contextlib.closing(sqlite3.connect(no_receipts)) as broken:
            triggers = broken.execute("SELECT name,sql FROM sqlite_schema WHERE type='trigger' AND tbl_name='sobol_org_receipts'").fetchall()
            for name, _ in triggers:
                broken.execute('DROP TRIGGER "' + name.replace('"', '""') + '"')
            broken.execute("DELETE FROM sobol_org_receipts")
            for _, ddl in triggers:
                broken.execute(ddl)
            broken.commit()
        copy = copy_db("extra-branch.sqlite")
        for op in ({"op": "init", "branch": "unexpected"},
                   {"op": "put", "branch": "unexpected", "expected": 0, "request": "other-lease",
                    "entity": {"key": "hidden-lease", "kind": "lease", "state": "active", "parent": None}}):
            subprocess.run(["node", "--disable-warning=ExperimentalWarning", f.cli, copy],
                           input=json.dumps(op).encode(), stdout=subprocess.DEVNULL, check=True)
        for path, reason in ((no_receipts, "native_receipts_disagree_with_events"),
                             (copy, "unexpected_native_branch_scope")):
            bad = reconcile.audit(f.source, f.evidence, path, f.branch, f.dataset, f.key, locator=b"legacy.git")
            assert bad["verdict"] == "blocked" and reason in bad["issues"] and bad["target"] != first["target"]
        initial_decision = f.consent()
        with active_writer(f):
            denied(lambda: fence.activate(f.install, "initial-op", initial_decision, f.verify), BlockingIOError)
        assert f.journal()["epoch"] == 0

        f.update_legacy("refs/sobol/fixture/first", b"final-delta")
        assert f.verify()["verdict"] == "blocked"
        denied(lambda: fence.activate(f.install, "initial-op", initial_decision, f.verify), ValueError)
        assert not f.journal()["operations"]
        f.import_observed()
        settled = f.verify()
        assert settled["verdict"] == "pass" and first["target"] != settled["target"]
        starting_revision = f.view()["at"]
        f.import_observed()
        assert f.view()["at"] == starting_revision
        denied(lambda: fence.activate(f.install, "initial-op", initial_decision, f.verify), ValueError)

        decision = f.consent()
        crash_switch(f, "initial-op", decision, "after_prepare")
        assert f.journal()["operations"]["initial-op"]["phase"] == "prepared" and f.journal()["epoch"] == 0
        crash_switch(f, "initial-op", decision, "after_switch")
        assert f.journal()["operations"]["initial-op"]["phase"] == "switched" and f.journal()["epoch"] == 1
        ack = fence.activate(f.install, "initial-op", decision, f.verify)
        assert fence.activate(f.install, "initial-op", decision, f.verify) == ack
        denied(lambda: fence.activate(f.install, "competing-op", decision, f.verify), ValueError)
        denied(lambda: f.update_legacy("refs/sobol/fixture/forbidden", b"no effect"), ValueError)
        denied(f.import_observed, ValueError)
        assert len(reconcile.references(f.source)) == 2

        with fence.writer(f.install, 1, "candidate"):
            f.native({"op": "put", "branch": f.branch, "expected": starting_revision, "request": "post-switch",
                      "entity": {"key": "new-fact", "kind": "decision", "state": "accepted", "parent": None}})
        denied(lambda: fence.activate(f.install, "reverse", {**decision, "from": "candidate", "to": "legacy"},
                                      f.verify), ValueError)
        assert f.view()["at"] == starting_revision + 1 and f.journal()["epoch"] == 1
        assert fence.activate(f.install, "initial-op", decision, f.verify) == ack

        # A present loose Git object without any retained ref cannot qualify.
        raw_ref = reconcile.git(f.evidence, "for-each-ref", "--count=1", "--format=%(refname)", "refs/sobol/e2").strip()
        pin = reconcile.git(f.evidence, "show-ref", "--verify", "--hash", raw_ref).strip()
        reconcile.git(f.evidence, "update-ref", "-d", raw_ref, pin)
        assert "unretained_target_evidence" in f.verify()["issues"]
        reconcile.git(f.evidence, "update-ref", raw_ref, pin)

        u = Fixture(Path(uncertain), cli)
        u.update_legacy("refs/sobol/new-unknown", b"preserve this unpublished input")
        u.import_observed()
        blocked = u.verify()
        assert blocked["verdict"] == "blocked" and blocked["issues"] == ["preserved_unknown_ref"]
        assert blocked["retainedRawBlobs"] == 1
        denied(lambda: fence.activate(u.install, "blocked-op", u.consent(), u.verify), ValueError)
        assert u.journal()["epoch"] == 0 and not u.journal()["operations"]

        return {"schema": "sobol.e2.synthetic-cutover-drill/v1", "verdict": "pass",
                "scope": settled["scope"], "independentEvidence": settled, "unknownContour": blocked,
                "pausedWriterBlockedCutover": True, "staleWriterBlockedAfterSwitch": True,
                "finalSourceDeltaInvalidatedConsent": True, "interruptedAt": ["after_prepare", "after_switch"],
                "finalEpoch": f.journal()["epoch"], "retainedNewFacts": 1,
                "rejectedMissingNativeReceipts": True, "rejectedUnreviewedBranch": True,
                "actualOwnerDecisions": 0, "productionWrites": 0, "externalEffects": 0}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("org_cli", type=Path)
    args = p.parse_args()
    print(json.dumps(qualify(args.org_cli.resolve(strict=True)), sort_keys=True))
