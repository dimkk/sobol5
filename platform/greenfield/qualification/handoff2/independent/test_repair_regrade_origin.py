"""Offline controls for the repair verifier. Synthetic ZIPs in these tests never qualify a product."""
import ast
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import compare_repair_worlds as checker
import review_repair_parity as signer


LEGACY = "aa2c3870aebb7e49f8ddd22bf60523864cadd17c"
GUARDED = "dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args], text=True, stderr=subprocess.PIPE).strip()


class SourceGuardTest(unittest.TestCase):
    def test_real_historical_producer_programs(self):
        files = ("execution_scenario.py", "signed_scenario.py")
        subjects = (
            (LEGACY, False, ("6b8485274ccc36d851977a8b5c3345fdf4ba7fe0", "1c6beaababc8d3d5aca700b3ea013eeef564d81c")),
            (GUARDED, True, ("6b9c53fc499a5661ceadea02f97757e195eec84a", "0ce8ef892b985127bbdbf4e43e2073814f74704d")),
        )
        for subject, fresh, pins in subjects:
            trees = []
            for name, blob in zip(files, pins):
                path = checker.HERE.parent / name
                rel = path.relative_to(checker.REPO).as_posix()
                self.assertEqual(git(checker.REPO, "rev-parse", subject + ":" + rel), blob)
                trees.append(ast.parse(checker.committed(subject, path)))
            for tree, op in ((trees[0], "workOrder.delegate"), (trees[1], "acceptance.request"), (trees[1], "scope.resume")):
                with self.subTest(subject=subject, operation=op):
                    self.assertIs(checker.guarded_call(tree, op), fresh)

    def test_invalid_fresh_guard_cannot_be_interpreted_as_legacy(self):
        correct = 'payload, receipt = actor.call_fresh("scope.resume", payload, guard_scope=local)'
        for fragment in ("", correct + "\n" + correct, correct.replace("local", "target"),
                         correct.replace("call_fresh", "other"), correct.replace(", guard_scope=local", "")):
            with self.subTest(fragment=fragment), self.assertRaises(ValueError):
                checker.guarded_call(ast.parse(fragment), "scope.resume")


class DetachedOriginTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        (self.repo / "product").mkdir()
        (self.repo / "product" / "version").write_text("synthetic product")
        self.source = self.commit("upstream test subject")
        (self.repo / "verifier").write_text("new verifier only")
        self.verifier = self.commit("verifier revision")
        changes = (patch.object(checker, "REPO", self.repo),
                   patch.dict(os.environ, {"GITHUB_SHA": self.verifier, "GITHUB_REPOSITORY": "example/test",
                                           "GITHUB_RUN_ID": "200", "GITHUB_RUN_ATTEMPT": "2"}))
        for change in changes:
            change.start()
            self.addCleanup(change.stop)
        self.binding_path = self.root / "repair-origin.json"
        self.raw = {}
        self.worlds = {}
        for i, variant in enumerate((*checker.VARIANTS, "parity"), 1):
            raw = json.dumps({"synthetic": True, "variant": variant}).encode()
            self.raw[variant] = raw
            path = self.root / (variant + ".zip")
            with ZipFile(path, "w") as archive:
                archive.writestr("parity.json" if variant == "parity" else "receipt.json", raw)
            body = path.read_bytes()
            self.worlds[variant] = {"id": i, "jobId": 10 + i, "name": f"h2-installed-repair-{variant}-1",
                "jobName": ("installed-repair-parity / parity" if variant == "parity"
                            else f"installed-repair-variants / repair ({variant})"),
                "zipBytes": len(body), "zipSha256": sha(body)}
        self.binding = {"format": "sobol.h2.repair-regrade-input.v1",
            "upstream": {"format": "sobol.h2.lifecycle-origin.v1", "repository": "example/test", "source": self.source,
                "originRun": 100, "originAttempt": 1, "workflow": ".github/workflows/candidate.yml",
                "productTree": git(self.repo, "rev-parse", self.source + ":product"),
                "jobs": {k: 30+i for i,k in enumerate(("native","worker","offline","freeze"))},
                "artifacts": {k: {"id": 40+i, "name": label, "zipBytes": 1, "zipSha256": sha(k.encode())}
                              for i,(k,label) in enumerate((("runtime","engineering-runtime-linux-x64"),
                                  ("worker","engineering-worker-oci-linux-x64"),("frozen","h2-release-subject")))},
                "anchors": {"profile": signer.H2_PROFILE, "receiptCount": 0, "subject": "1"*64, "manifest": "2"*64}},
            "worlds": {v: self.worlds[v] for v in checker.VARIANTS}, "previousParity": self.worlds["parity"]}
        self.write_binding(self.binding)

    def commit(self, title):
        git(self.repo, "add", ".")
        git(self.repo, "-c", "user.name=Unit Test", "-c", "user.email=unit@example.invalid", "commit", "-qm", title)
        return git(self.repo, "rev-parse", "HEAD")

    def write_binding(self, value):
        self.binding_path.write_text(json.dumps(value))

    def test_revision_requires_identical_product_and_ancestry(self):
        self.assertEqual(checker.compiler(self.source, True), self.verifier)
        self.assertEqual(checker.compiler(self.verifier, False), self.verifier)
        with self.assertRaises(ValueError):
            checker.compiler(self.source, False)
        git(self.repo, "checkout", "-q", "--detach", self.source)
        with patch.dict(os.environ, {"GITHUB_SHA": self.source}), self.assertRaises(subprocess.CalledProcessError):
            checker.compiler(self.verifier, True)
        (self.repo / "product" / "version").write_text("different synthetic product")
        changed = self.commit("changed product")
        with patch.dict(os.environ, {"GITHUB_SHA": changed}), self.assertRaisesRegex(ValueError, "product trees"):
            checker.compiler(self.source, True)

    def test_each_world_reads_exact_original_zip_member(self):
        for v in checker.VARIANTS:
            with self.subTest(variant=v), checker.original_zip(self.root / (v + ".zip"), self.worlds[v]) as archive:
                directory = self.root / v
                directory.mkdir()
                receipt = directory / "receipt.json"
                receipt.write_bytes(self.raw[v])
                store = checker.ArchivedOriginals(v, directory, self.root / "cache", archive)
                self.assertEqual(store.read("receipt.json"), self.raw[v])
                self.assertEqual(store.entries["receipt.json"]["sha256"], sha(self.raw[v]))
                receipt.write_bytes(b"X" * len(self.raw[v]))
                with self.assertRaisesRegex(RuntimeError, "differs from original ZIP"):
                    store.read("receipt.json")
        # A ZIP from a different world and a different same-size ZIP must both be rejected.
        with self.assertRaisesRegex(ValueError, "original ZIP"):
            with checker.original_zip(self.root / "api.zip", self.worlds["mcp"]):
                pass
        path = self.root / "api.zip"
        body = path.read_bytes()
        path.write_bytes(bytes([body[0] ^ 1]) + body[1:])
        with self.assertRaisesRegex(ValueError, "original ZIP"):
            with checker.original_zip(path, self.worlds["api"]):
                pass

    def test_signed_report_requires_distinct_product_and_verifier_coordinates(self):
        _, expected = checker.upstream_binding(self.binding_path, self.source)
        self.assertEqual(expected, {"sourceRun":100, "sourceAttempt":1, "verifierSource":self.verifier,
                                   "upstreamBindingSha256":sha(self.binding_path.read_bytes())})
        runtime, worker = {"tarSha256":"a"*64,"generation":"b"*64}, {"archiveSha256":"c"*64}
        report = {"format":"sobol.h2.installed-repair-parity.v1","scenarioId":signer.CASE,"step":"S21",
            "disposition":"pass","reasons":{},"source":self.source,"runtimeSha256":runtime["tarSha256"],
            "generation":runtime["generation"],"workerSha256":worker["archiveSha256"],
            "fixtureSha256":signer.DEFINITIONS[signer.CASE],"run":"200","attempt":"2"}
        for k in ("worldAudits","originalReceiptSha256","observedBoots"):
            report[k] = {v:sha(self.raw[v]) for v in checker.VARIANTS}
        args = (self.source, runtime, worker, "200", "2")
        signer.admit_parity(report, *args)
        with self.assertRaises(ValueError):
            signer.admit_parity(report, *args, provenance=expected)
        detached = {**report, **expected}
        signer.admit_parity(detached, *args, provenance=expected)
        with self.assertRaises(ValueError):
            signer.admit_parity(detached, *args)
        for k, v in (("sourceRun",200), ("sourceAttempt",2), ("verifierSource",self.source),
                     ("upstreamBindingSha256","f"*64), ("run","100"), ("attempt","1")):
            with self.subTest(field=k), self.assertRaises(ValueError):
                signer.admit_parity({**detached,k:v}, *args, provenance=expected)

    def test_substituted_upstream_or_reused_job_is_refused(self):
        for k, v in (("source",self.verifier), ("originRun",200), ("originAttempt","1"),
                     ("productTree","f"*40), ("repository","other/project")):
            altered = copy.deepcopy(self.binding)
            altered["upstream"][k] = v
            self.write_binding(altered)
            with self.subTest(field=k), self.assertRaises(ValueError):
                checker.upstream_binding(self.binding_path, self.source)
        altered = copy.deepcopy(self.binding)
        altered["worlds"]["office"]["jobId"] = altered["worlds"]["api"]["jobId"]
        self.write_binding(altered)
        with self.assertRaisesRegex(ValueError, "reused original"):
            checker.upstream_binding(self.binding_path, self.source)

    def test_signing_another_freeze_fails_before_reading_parity_or_signing(self):
        frozen = self.root / "frozen"
        dossier = frozen / "dossier"
        objects = dossier / "objects"
        objects.mkdir(parents=True)
        scope = json.dumps({"source":self.source}).encode()
        (objects / sha(scope)).write_bytes(scope)
        subject = json.dumps({"profile":signer.H2_PROFILE,"inputs":{"migrationScope":sha(scope)}}).encode()
        manifest = json.dumps({"format":"sobol.release-dossier/v1","subject":sha(subject),"receipts":[]}).encode()
        (dossier / "subject.json").write_bytes(subject)
        (dossier / "manifest.json").write_bytes(manifest)
        # Delivery validation is orthogonal here. Real object hashes and both freeze-anchor checks execute.
        with patch.object(signer, "validate_h2_delivery", return_value=({},{})), patch.object(signer, "sign") as sign:
            for field in ("subject","manifest"):
                altered = copy.deepcopy(self.binding)
                altered["upstream"]["anchors"] = {"subject":sha(subject),"manifest":sha(manifest),field:"f"*64}
                self.write_binding(altered)
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "different original freeze"):
                    signer.review(frozen, self.root/"no-parity", self.root/"no-destination",
                                  sha(subject), sha(manifest), "0"*64, "200", "2", self.binding_path)
            sign.assert_not_called()
            self.assertFalse((self.root/"no-destination").exists())


if __name__ == "__main__":
    unittest.main()
