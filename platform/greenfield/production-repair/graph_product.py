"""Owner-side qualification of a real generator, verifier and organization fork."""

import contextlib
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import tempfile
import time
import urllib.error

import grader
import org_branch
import worker_probe
from contract import BRIEF, CRITERIA
from seal import git_tree, seal
from workspace import materialize


def require(value, reason):
    if not value:
        raise ValueError(reason)


def one(view, key):
    (item,) = (e for e in view["entities"] if e["key"] == key)
    return item


class Product:
    def __init__(self, control, base, output):
        self.control, self.database, self.output = control, base / "userdata/statev2.sqlite", output
        self.repo = control / "product.git"
        self.seals = control / "product-seals"
        self.seals.mkdir(mode=0o700)
        self.private = control / "only-verifier"
        self.private.mkdir(mode=0o700)
        self.secret, self.public = grader.keys(self.private)
        subprocess.run(["git", "init", "--bare", "--quiet", self.repo], check=True)
        self.stop = threading.Event()
        self.reviewed = threading.Event()
        self.review_error = None
        self.signed = {}

    def env(self):
        return {
            "SOBOL_ORG_GIT_DIR": str(self.repo),
            "SOBOL_ORG_SEALS_DIR": str(self.seals),
            "SOBOL_ORG_WORKSPACE_RECEIPT": str(self.control / "producer-workspace.json"),
            "SOBOL_VERIFIER_PUBLIC_KEY": str(self.public),
        }

    def git(self, *commands, data=None):
        return subprocess.check_output(["git", "--git-dir", self.repo, *commands], input=data).strip()

    def blob(self, data):
        return self.git("hash-object", "-w", "--stdin", data=data).decode()

    def call(self, **cmd):
        try:
            return org_branch.request(self.origin, self.bearer, cmd)
        except urllib.error.HTTPError as error:
            # Only synthetic operation labels belong in a public qualification log.
            print(f"Product owner command {cmd['op']} ({cmd.get('request', 'read')}) returned HTTP {error.code}", file=sys.stderr)
            raise

    def start(self, origin, bearer, model):
        self.origin, self.bearer = origin, bearer
        self.call(op="init", branch="producer")
        self.input = self.blob(BRIEF.encode())
        self.criteria = self.blob(grader.freeze.canonical(CRITERIA))
        self.put("advisor", "matryoshka", None)
        order = self.put("work", "order", "advisor", refs=[{"kind": "input", "oid": self.input}], model=model)
        self.put("criterion", "criteria", "work", refs=[{"kind": "criteria", "oid": self.criteria}])
        self.order = order["id"]
        return self.order

    def revision(self, branch="producer"):
        return self.call(op="view", branch=branch)["at"]

    def put(self, key, kind, parent, **attrs):
        return self.call(
            op="put",
            branch="producer",
            request="put-" + key,
            expected=self.revision(),
            entity={"key": key, "kind": kind, "parent": parent, **attrs},
        )

    def install_workspace(self, binding, snapshot, source, before):
        self.before = before
        self.first_artifact = self.blob(snapshot)
        self.put("initial", "artifact", "work", refs=[{"kind": "artifact", "oid": self.first_artifact}])
        self.tree = git_tree(self.repo, json.loads(snapshot)["entries"])
        self.put("files", "workspace", "work", refs=[{"kind": "workspace-tree", "oid": self.tree}])
        materialize(self.repo, self.tree, *binding[:2], 1, self.control / "producer-workspace.json")
        require(
            worker_probe.cli("exec", *binding, "--", "cat", "app.mjs") == source.rstrip(),
            "materialized producer bytes differ",
        )
        self.early = self.call(
            op="checkpoint", branch="producer", request="before-execution", root="advisor", scope="subtree"
        )
        self.call(op="fork", branch="alternate", request="early-fork", checkpoint=self.early["checkpoint"])

    def grade(self, store, digest, order, plan):
        # Only this verifier subprocess gets the private key. Its rootless
        # browsers and producer container cannot read the host's private path.
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("grade_once.py")),
                str(store),
                digest,
                order,
                plan,
                str(self.secret),
            ],
            check=True,
            capture_output=True,
            timeout=150,
            env={
                k: v
                for k, v in os.environ.items()
                if k in {"PATH", "HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "LANG"}
            },
        )
        return json.loads(result.stdout)

    def plan(self):
        with contextlib.closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(
                """SELECT revision,digest FROM sobol_plan_versions WHERE work_order_id=? AND generation=1
                                ORDER BY revision DESC LIMIT 1""",
                (self.order,),
            ).fetchone()

    def plan_history(self):
        with contextlib.closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                """SELECT v.revision,v.expected_revision,v.digest,b.body,r.command_type,e.event_type
                   FROM sobol_plan_versions v JOIN sobol_plan_blobs b ON b.digest=v.digest
                   JOIN orchestration_command_receipts r ON r.command_id=v.native_command_id
                   JOIN orchestration_events e ON e.sequence=r.result_sequence AND e.command_id=r.command_id
                   WHERE v.work_order_id=? AND v.generation=1 ORDER BY v.revision""",
                (self.order,),
            ).fetchall()
        versions = []
        for index, (revision, previous, digest, body, command, event) in enumerate(rows, start=1):
            require(revision == index and previous == index - 1 and command == "sobol.plan.record"
                    and event == "sobol.plan.committed" and hashlib.sha256(body.encode()).hexdigest() == digest,
                    "native plan history differs")
            versions.append({"revision": revision, "digest": digest})
        return versions

    def watch(self, model):
        def retain():
            try:
                while not self.stop.wait(0.1):
                    plan = self.plan()
                    if plan:
                        revision, digest = plan
                        receipt = model.report
                        if receipt["body"]["binding"]["plan"] != digest:
                            receipt = self.grade(self.output / "store", self.before, self.order, digest)
                        self.submit("repair", "initial", self.first_artifact, receipt, revision)
                        return
            except Exception as exc:
                self.review_error = exc
            finally:
                self.reviewed.set()

        self.observer = threading.Thread(target=retain, daemon=True)
        self.observer.start()

    def stop_watching(self):
        self.stop.set()
        if hasattr(self, "observer"):
            self.observer.join(timeout=155)

    def submit(self, decision, subject, artifact, receipt, plan_revision):
        require(receipt["body"]["decision"] == decision, "wrong independent decision")
        proof = grader.freeze.canonical(receipt)
        cmd = {
            "op": "review.submit",
            "branch": "producer",
            "request": "review-" + decision,
            "expected": self.revision(),
            "order": "work",
            "result": subject,
            "criteria": "criterion",
            "key": decision + "-decision",
            "generation": 1,
            "expectedPlanRevision": plan_revision,
            "artifactOid": artifact,
            "criteriaOid": self.criteria,
            "inputOid": self.input,
            "receiptOid": self.blob(proof),
        }
        # T3 records physical attempts and plan changes into the same graph while
        # this independent observer grades. Re-evaluate only a changed branch CAS.
        for _ in range(24):
            try:
                ack = self.call(**cmd)
                break
            except urllib.error.HTTPError as error:
                current = self.revision()
                if error.code != 409 or current == cmd["expected"]:
                    raise
                cmd["expected"] = current
                time.sleep(0.02)
        else:
            raise RuntimeError("signed verdict could not obtain a stable branch revision")
        require(ack["decision"] == decision and self.call(**cmd) == ack, "signed review ACK replay differs")
        require(ack["receiptRef"] == "sha256:" + hashlib.sha256(proof).hexdigest(), "review reference differs")
        self.signed[decision] = {"command": cmd, "ack": ack, "signed": receipt}

    def before_freeze(self, binding):
        require(self.reviewed.wait(180), "independent repair notice did not complete")
        if self.review_error:
            raise self.review_error
        # The native turn has terminated and this isolated T3 has a single
        # owner launch intent. Revoke that generation before first freezing
        # bytes for grading; a new turn cannot rebind it. SQLite admission
        # also requires an active native run for this exact binding.
        with contextlib.closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                """SELECT r.status FROM sobol_bindings b JOIN orchestration_v2_projection_runs r
                ON r.run_id=b.run_id AND r.thread_id=b.thread_id
                WHERE b.work_order_id=? AND b.generation=1""",
                (self.order,),
            ).fetchone()
        require(row == ("completed",), "producer execution still active at publication")
        (self.control / "work-order.json").rename(self.control / "terminated-work-order.json")

    def finish(self, binding, after, receipt, model):
        blob = self.blob((self.output / "store" / (after + ".json")).read_bytes())
        self.put("release", "artifact", "work", refs=[{"kind": "artifact", "oid": blob}])
        revision, digest = self.plan()
        require(digest == receipt["body"]["binding"]["plan"], "verifier plan differs from actual native plan")
        self.submit("accepted", "release", blob, receipt, revision)
        # The stopped workspace and signed result are published together. Seal
        # the organization scope only after its immutable decisions exist.
        self.sealed = seal(
            lambda cmd: self.call(**cmd),
            self.repo,
            self.seals,
            "producer",
            "work",
            "files",
            binding[0],
            1,
            self.revision(),
            "seal-workspace",
        )
        require(after == self.sealed["frozenDigest"], "host-sealed and graded workers differ")
        final = self.call(
            op="checkpoint", branch="producer", root="advisor", scope="subtree", request="accepted-checkpoint"
        )
        self.call(op="fork", branch="accepted-fork", checkpoint=final["checkpoint"], request="accepted-fork")
        views = {
            b: self.call(op="view", branch=b, root="advisor", scope="subtree")
            for b in ["producer", "accepted-fork", "alternate"]
        }
        src, child = views["producer"], views["accepted-fork"]
        src_work, child_work = one(src, "work"), one(child, "work")
        require(
            src_work["id"] == self.order
            and src_work["id"] != child_work["id"]
            and src_work["origin"] == child_work["origin"],
            "fork reused work order identity",
        )
        require(
            one(child, "release")["refs"] == [{"kind": "artifact", "oid": blob}]
            and one(child, "files")["refs"] == [{"kind": "workspace-tree", "oid": self.sealed["tree"]}]
            and one(child, "accepted-decision")["kind"] == "acceptance",
            "fork changed accepted provenance or workspace",
        )
        require(
            all(e["key"] != "release" for e in views["alternate"]["entities"]), "earlier fork saw later changes"
        )
        transfer = self.call(
            **{
                "op": "transfer",
                "branch": "alternate",
                "request": "import-release",
                "expected": views["alternate"]["at"],
                "from": "producer",
                "sourceAt": src["at"],
                "key": "release",
                "decision": "accepted-decision",
            }
        )
        require(transfer["decisionMode"] == "verified", "selective transfer lost verified provenance")
        require(
            one(self.call(op="view", branch="alternate"), "release")["refs"] == one(src, "release")["refs"],
            "selective transfer differs",
        )
        require(self.revision() == src["at"], "selective transfer modified source")
        with worker_probe.isolated(child_work["id"]) as fresh:
            require(fresh[0] != binding[0], "fork reused producer worker")
            materialize(
                self.repo,
                self.sealed["tree"],
                fresh[0],
                child_work["id"],
                1,
                self.control / "fork-workspace.json",
            )
            actual = worker_probe.cli("exec", *fresh, "--", "cat", "app.mjs")
            require(
                actual == grader.snapshot_source(self.output / "store", after).rstrip(),
                "recovered fork product differs",
            )
        self.git("gc", "--prune=now")
        for val in self.signed.values():
            for k in ("receiptOid", "inputOid", "artifactOid", "criteriaOid"):
                self.git("cat-file", "-e", val["command"][k])
        result = {
            "format": "sobol.graph-product.v1",
            "sourceOrder": self.order,
            "forkOrder": child_work["id"],
            "sourceOrigin": src_work["origin"],
            "forkOrigin": child_work["origin"],
            "earlyCheckpoint": self.early["checkpoint"],
            "checkpoint": final["checkpoint"],
            "workspace": self.sealed["tree"],
            "artifact": blob,
            "frozenArtifact": after,
            "planDigest": digest,
            "planRevision": revision,
            "signed": self.signed,
            "transfer": transfer,
            "isolatedRestoredWorker": True,
            "gcVerified": True,
        }
        history = self.plan_history()
        require(history and history[-1] == {"revision": revision, "digest": digest}, "final native plan history differs")
        model.proof["organizationPlanVersions"] = history
        grader.freeze.publish_once(self.output / "organization.json", grader.freeze.canonical(result))
        model.proof["organizationReceiptDigest"] = hashlib.sha256(grader.freeze.canonical(result)).hexdigest()


def verify_public(bundle, native):
    raw = (bundle / "organization.json").read_bytes()
    require(
        native["repair"].get("organizationReceiptDigest") == hashlib.sha256(raw).hexdigest(),
        "organization receipt substitution",
    )
    evidence = json.loads(raw)
    require(
        evidence["format"] == "sobol.graph-product.v1"
        and evidence["sourceOrder"] == native["repair"]["workOrderId"]
        and evidence["sourceOrder"] != evidence["forkOrder"]
        and evidence["sourceOrigin"] == evidence["forkOrigin"] == evidence["sourceOrder"]
        and evidence["planDigest"] == native["plan"]["digest"]
        and evidence["frozenArtifact"] == native["repair"]["acceptedArtifact"]
        and evidence["transfer"]["decisionMode"] == "verified"
        and evidence["transfer"]["from"] == "producer"
        and evidence["transfer"]["branch"] == "alternate"
        and evidence["transfer"]["key"] == "release"
        and evidence["transfer"]["decision"] == "accepted-decision"
        and evidence["isolatedRestoredWorker"]
        and evidence["gcVerified"],
        "native accepted organization tuple differs",
    )
    frozen = json.loads((bundle / "store" / (evidence["frozenArtifact"] + ".json")).read_bytes())
    with tempfile.TemporaryDirectory(prefix="sobol-review-workspace-") as sandbox:
        git_dir = Path(sandbox) / "compare.git"
        subprocess.run(["git", "init", "--bare", "--quiet", git_dir], check=True)
        require(
            git_tree(git_dir, frozen["entries"]) == evidence["workspace"],
            "fork workspace differs from frozen product",
        )
    versions = native["repair"].get("organizationPlanVersions")
    if versions is None:
        # The first hosted engineering capsule shipped one canonical plan version
        # in the separate native receipt. It can establish only that one revision.
        current = native["plan"]
        require(current.get("revision") == 1 and current.get("expectedRevision") == 0
                and current.get("receiptAndEvent") is True, "missing retained native plan history")
        versions = [{"revision": 1, "digest": current["digest"]}]
    require(isinstance(versions, list) and versions and all(
        isinstance(row, dict) and type(row.get("revision")) is int and row["revision"] == i
        and isinstance(row.get("digest"), str) and re.fullmatch(r"[0-9a-f]{64}", row["digest"])
        for i, row in enumerate(versions, start=1)
    ) and versions[-1] == {"revision": evidence["planRevision"], "digest": evidence["planDigest"]},
            "invalid retained native plan history")
    key = bundle / "producer-grader-public.pem"
    for name, slot in (("repair", "before"), ("accepted", "after")):
        item = evidence["signed"][name]
        r = item["signed"]
        digest = native["repair"][slot]["binding"]["artifact"]
        revision = item["command"].get("expectedPlanRevision")
        require(type(revision) is int and 1 <= revision <= len(versions), "unknown native review plan revision")
        plan = versions[revision - 1]["digest"]
        require(
            grader.verify_receipt(r, key, evidence["sourceOrder"], digest, plan) == name,
            "invalid organizational signature",
        )
        proof = grader.freeze.canonical(r)
        oid = lambda body: hashlib.sha1(b"blob " + str(len(body)).encode() + b"\0" + body).hexdigest()
        cmd = item["command"]
        require(
            cmd["op"] == "review.submit"
            and cmd["branch"] == "producer"
            and cmd["order"] == "work"
            and cmd["criteria"] == "criterion"
            and cmd["generation"] == 1
            and cmd["result"] == ("initial" if name == "repair" else "release")
            and cmd["key"] == name + "-decision"
            and item["ack"]["decision"] == name,
            "organizational subject differs",
        )
        require(
            item["ack"]["receiptRef"] == "sha256:" + hashlib.sha256(proof).hexdigest()
            and cmd["receiptOid"] == oid(proof)
            and cmd["inputOid"] == oid(BRIEF.encode())
            and cmd["criteriaOid"] == oid(grader.freeze.canonical(CRITERIA))
            and cmd["artifactOid"] == oid((bundle / "store" / (digest + ".json")).read_bytes()),
            "organization Git closure differs",
        )
        if name == "accepted":
            require(
                r["body"] == native["repair"]["after"]
                and cmd["artifactOid"] == evidence["artifact"]
                and revision == evidence["planRevision"] and plan == evidence["planDigest"],
                "organization acceptance differs from native product",
            )
    return evidence
