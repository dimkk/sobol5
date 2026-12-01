"""Offline controls for the normal Actions origin and delivered LIFE-05 byte checks."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import lifecycle_delivery as delivery


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def make_zip(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, contents in files.items():
            archive.writestr(name, contents)
    return out.getvalue()


def make_tar(files):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:") as archive:
        for name, contents in files.items():
            item = tarfile.TarInfo("./" + name)
            item.size = len(contents)
            archive.addfile(item, io.BytesIO(contents))
    return out.getvalue()


class ActionsOrigin(unittest.TestCase):
    def setUp(self):
        self.source = "a" * 40
        self.run = {"id": 1, "name": "Linux candidate", "head_sha": self.source,
                    "path": delivery.WORKFLOW, "event": "push", "head_branch": "qualification/offline-bundle",
                    "repository": {"full_name": delivery.REPOSITORY}, "head_repository": {"full_name": delivery.REPOSITORY},
                    "run_attempt": 2}
        self.jobs = {}
        self.artifacts = []
        for index, (key, name) in enumerate(delivery.JOBS.items(), 1):
            self.jobs[key] = {"name": name, "id": index, "run_id": 1, "run_attempt": 2, "head_sha": self.source,
                              "status": "completed", "conclusion": "success", "steps": []}
        for index, (name, producer, step) in enumerate(delivery.PUBLICATIONS.values(), 1):
            self.jobs[producer]["steps"].append({"name": step, "status": "completed", "conclusion": "success",
                                                "started_at": "2000-01-02T00:00:00Z", "completed_at": "2000-01-02T00:00:10Z"})
            self.artifacts.append({"id": index, "name": name, "digest": "sha256:" + "b"*64,
                                   "size_in_bytes": 4, "expired": False, "created_at": "2000-01-02T00:00:05Z",
                                   "workflow_run": {"id": 1, "head_sha": self.source}})
        self.anchors = {"subject": "d"*64, "manifest": "e"*64, "profile": delivery.H2_PROFILE, "receiptCount": 0}
        self.log = b"2000-01-02T00:00:05.001Z " + canonical(self.anchors) + b"\n"

    def capture(self):
        def api(path):
            if path == delivery.BASE + "/runs/1":
                return self.run
            if path == delivery.BASE + "/runs/1/attempts/2/jobs?per_page=100&page=1":
                return {"jobs": list(self.jobs.values())}
            if path == delivery.BASE + "/runs/1/artifacts?per_page=100&page=1":
                return {"artifacts": self.artifacts}
            self.fail("unexpected origin endpoint")

        def command(args, **options):
            if args == ["gh", "api", "--allow-escape-sequences", delivery.BASE + "/jobs/4/logs"]:
                return self.log
            self.assertEqual(args, ["git", "rev-parse", self.source + ":product"])
            return "b" * 40

        with patch.object(delivery, "api", side_effect=api), patch.object(delivery.subprocess, "check_output", side_effect=command):
            return delivery.discover(self.source, 1)

    def test_exact_attempt_and_publications(self):
        self.artifacts.append({**self.artifacts[0], "id": 4, "created_at": "1999-12-30T00:00:00Z"})
        origin = self.capture()
        self.assertEqual(origin["anchors"], self.anchors)
        self.assertEqual(origin["originAttempt"], 2)
        self.assertEqual(origin["jobs"], {name: j["id"] for name, j in self.jobs.items()})
        self.assertEqual(origin["artifacts"]["runtime"]["id"], 1)

    def test_different_run_attempt_or_publication_is_rejected(self):
        substitutions = [
            (self.run, "path", "other.yml"), (self.run, "head_sha", "c"*40),
            (self.jobs["offline"], "status", "in_progress"), (self.jobs["freeze"], "conclusion", "failure"),
            (self.jobs["native"], "run_attempt", 1), (self.jobs["worker"], "head_sha", "c"*40),
            (self.artifacts[0]["workflow_run"], "id", 2), (self.artifacts[1], "created_at", "1999-12-30T00:00:00Z"),
            (self.artifacts[2], "digest", "unknown"), (self.jobs["worker"]["steps"][0], "conclusion", "failure"),
        ]
        for data, key, wrong in substitutions:
            with self.subTest(field=key, replacement=wrong), patch.dict(data, {key: wrong}), self.assertRaises(ValueError):
                self.capture()
        self.artifacts.append(copy.deepcopy(self.artifacts[0]))
        with self.assertRaises(ValueError):
            self.capture()

    def test_only_one_complete_empty_h2_record_from_freeze(self):
        for log in (self.log + self.log, b"command: " + self.log, self.log.replace(b'"receiptCount":0', b'"receiptCount":true'),
                    self.log.replace(delivery.H2_PROFILE.encode(), b"other-profile")):
            with self.subTest(log=log), patch.object(self, "log", log), self.assertRaises(ValueError):
                self.capture()


class FrozenDelivery(unittest.TestCase):
    def setUp(self):
        self.source, self.product = "a"*40, "b"*40
        self.registry, self.extractor = b"test registry", b"test extractor"
        runtime, worker = b"test runtime", b"test worker"
        runtime_record = canonical({"format": "sobol.offline-delivery.v1", "tarBytes": len(runtime),
                                    "tarSha256": digest(runtime), "generation": "c"*64, "extractorSha256": digest(self.extractor)})
        worker_record = canonical({"verdict": "pass", "runtime": {"chromiumDom": True},
                                   "restore": {"archiveSha256": digest(worker), "architecture": "amd64"}})
        scope = canonical({"source": self.source, "productTree": self.product, "productionActivated": False, "profile": delivery.H2_PROFILE})
        lock = canonical({"sources": {"t3": {"patchedTree": self.product}}})
        inputs = {field: "e"*64 for field in delivery.subject_fields(delivery.H2_PROFILE)}
        inputs.update(runtimeDelivery=digest(runtime_record), workerDelivery=digest(worker_record), migrationScope=digest(scope),
                      candidateLock=digest(lock), runtimeClosure="c"*64)
        subject = canonical({"format": "sobol.release-subject/v1", "profile": delivery.H2_PROFILE,
                             "registry": digest(self.registry), "inputs": inputs})
        manifest = canonical({"format": "sobol.release-dossier/v1", "subject": digest(subject), "receipts": []})
        anchors = {"profile": delivery.H2_PROFILE, "receiptCount": 0, "subject": digest(subject), "manifest": digest(manifest)}
        tar_files = {"anchors.json": canonical(anchors), "dossier/subject.json": subject, "dossier/manifest.json": manifest}
        for raw in (runtime_record, worker_record, scope, lock):
            tar_files["dossier/objects/" + digest(raw)] = raw
        self.tar = make_tar(tar_files)
        self.archives = {"frozen": make_zip({"h2-release-subject.tar": self.tar}),
                         "runtime": make_zip({"sobol-engineering-linux-x64.tar.gz": runtime, "extract_kit.py": self.extractor,
                                              "delivery.json": runtime_record}),
                         "worker": make_zip({"worker.oci.tar": worker, "oci-delivery.json": worker_record})}
        self.origin = {"source": self.source, "originRun": 1, "productTree": self.product, "anchors": anchors, "artifacts": {}}
        self.downloads = []
        for i, (key, raw) in enumerate(self.archives.items(), 1):
            self.origin["artifacts"][key] = {"id": i, "name": delivery.PUBLICATIONS[key][0], "zipBytes": len(raw), "zipSha256": digest(raw)}
        self.enterContext(patch.object(delivery, "api", side_effect=self.api))
        self.enterContext(patch.object(delivery.subprocess, "run", side_effect=self.command))
        self.enterContext(patch.object(delivery.subprocess, "check_output", side_effect=self.read_git))
        self.enterContext(patch.dict(os.environ, {"GITHUB_REPOSITORY": delivery.REPOSITORY}))

    def artifact_key(self, route):
        artifact_id = int(route.removesuffix("/zip").rsplit("/", 1)[1])
        return next(key for key, pin in self.origin["artifacts"].items() if pin["id"] == artifact_id)

    def api(self, route):
        pin = self.origin["artifacts"][self.artifact_key(route)]
        return {"id": pin["id"], "name": pin["name"], "expired": False, "digest": "sha256:" + pin["zipSha256"],
                "size_in_bytes": pin["zipBytes"], "workflow_run": {"id": 1, "head_sha": self.source}}

    def command(self, args, **options):
        if args[:2] == ["git", "merge-base"]:
            self.assertEqual(args, ["git", "merge-base", "--is-ancestor", self.source, "HEAD"])
            return
        self.assertEqual(len(args), 4)
        self.assertEqual(args[:3], ["gh", "api", "--allow-escape-sequences"])
        key = self.artifact_key(args[3])
        self.assertEqual(args[3], f"{delivery.BASE}/artifacts/{self.origin['artifacts'][key]['id']}/zip")
        self.downloads.append(key)
        options["stdout"].write(self.archives[key])

    def read_git(self, args, **options):
        if args == ["git", "rev-parse", "HEAD:product"]:
            return self.product
        self.assertEqual(args[:2], ["git", "show"])
        if args[2] == self.source + ":platform/greenfield/ops/release/h2-registry.json":
            return self.registry
        self.assertEqual(args[2], self.source + ":platform/greenfield/ops/recovery/offline_bundle.py")
        return self.extractor

    def test_binding_and_three_independent_receivers(self):
        with tempfile.TemporaryDirectory() as area, patch.object(delivery, "discover", return_value=self.origin):
            root = Path(area)
            def execute(role, binding=None):
                place = root / role
                place.mkdir()
                self.downloads.clear()
                variables = {"GITHUB_OUTPUT": str(place/"outputs")}
                if binding is not None:
                    variables["LIFECYCLE_BINDING"] = json.dumps(binding)
                with patch.dict(os.environ, variables):
                    delivery.run(role, self.source, "1", place)
                return place

            bound = execute("bind")
            binding = json.loads((bound/"outputs").read_text().removeprefix("binding="))
            self.assertEqual(self.downloads, ["frozen"])
            for role in ("capture", "review", "donor", "receiver"):
                place = execute(role, binding)
                if role in ("capture", "review"):
                    self.assertEqual(self.downloads, ["frozen"])
                    self.assertEqual(json.loads((place/"frozen/origin.json").read_bytes()), self.origin)
                    self.assertEqual((place/"frozen/h2-release-subject.tar").read_bytes(), self.tar)
                    self.assertEqual((place/"frozen/h2-release-subject.zip").read_bytes(), self.archives["frozen"])
                else:
                    self.assertEqual(self.downloads, ["runtime", "worker"])
                    self.assertEqual(len((place/"outputs").read_text().splitlines()), 4)

    def test_unrelated_source_product_archive_and_coordinates_are_rejected(self):
        with tempfile.TemporaryDirectory() as area:
            pins = delivery.frozen(self.origin, Path(area))
        for key in ("subject", "manifest", "source", "productTree"):
            data = self.origin["anchors"] if key in ("subject", "manifest") else self.origin
            wrong = "0"*len(data[key])
            with self.subTest(field=key), patch.dict(data, {key: wrong}), tempfile.TemporaryDirectory() as area, self.assertRaises(ValueError):
                delivery.frozen(self.origin, Path(area))
        for key in ("runtime", "generation", "worker", "runtimeDelivery", "workerDelivery", "extractor", "bytes"):
            wrong = {**pins, key: "0"*64}
            with self.subTest(field=key), tempfile.TemporaryDirectory() as area, self.assertRaises(ValueError):
                delivery.receiving_host(self.origin, wrong, Path(area))
        for key, original in self.archives.copy().items():
            damaged = original[:-1] + bytes([original[-1] ^ 1])
            with self.subTest(archive=key), patch.dict(self.archives, {key: damaged}), tempfile.TemporaryDirectory() as area, self.assertRaises(ValueError):
                if key == "frozen":
                    delivery.frozen(self.origin, Path(area))
                else:
                    delivery.receiving_host(self.origin, pins, Path(area))


if __name__ == "__main__":
    unittest.main()
