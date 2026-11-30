import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import component_stage as components


class ComponentStage(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.demo = self.root / "demo"
        self.pkg = HERE.parents[1]
        self.dest = self.root / "generation"
        self.files = components.source_evidence(self.demo, self.pkg)
        self.files["source-receipt.json"].parent.mkdir(parents=True)
        self.t3, self.oc = (self.demo / "source" / n for n in (components.T3, components.OC))
        self.native = self.demo / "source" / components.NATIVE_OC
        self.native.parent.mkdir(parents=True)
        self.t3.parent.mkdir(parents=True)
        self.oc.parent.mkdir(parents=True)
        self.t3.write_text("export default 'synthetic compiled entry'")
        self.compile("opencode v2.4.3")
        shutil.copy2(self.oc, self.native)
        self.populate()

    def compile(self, version):
        subprocess.run(["cc", "-x", "c", "-", "-o", str(self.oc)], input=(
            '#include <stdio.h>\nint main(void) { puts("' + version + '"); return 0; }').encode(), check=True)

    def populate(self):
        def write(name, data):
            self.files[name].write_text(json.dumps(data))
        lock_hash = components.digest(self.files["candidate.lock.json"])
        lock = json.loads(self.files["candidate.lock.json"].read_bytes())
        observed, sealed = {}, {}
        for key, value in lock["sources"].items():
            observed[key] = {"commit": value["commit"], "patchedTree": value["patchedTree"], "dependencyLockSHA256": value["dependencyLock"]["sha256"]}
            sealed[key] = {"commit": value["commit"], "patchedTree": value["patchedTree"], "dependencyLockSha256": value["dependencyLock"]["sha256"]}
        write("source-receipt.json", {"candidateLockSha256": lock_hash, "sources": sealed})
        write("build-inputs.cdx.json", {"bomFormat": "CycloneDX", "components": [{"name": "fixture"}]})
        write("native-a1.json", {"status": "PASS", "scope": "native-a1-retained-worker", "workspaceMarkerCreated": False,
              "fixtureReturnedToolDenial": True, "browserImageAtModelBoundary": {"sha256": "b" * 64},
              "sources": {"candidateLockSHA256": lock_hash, **observed}, "executables": {
                  "t3": {"type": "node-bundle", "entrySHA256": components.digest(self.t3)},
                  "opencode": {"type": "compiled-binary", "entrySHA256": components.digest(self.oc), "version": "opencode v2.4.3"}}})
        profile = lock["sources"]["opencode"].get("productProfile")
        tested = [(components.T3,self.t3),(components.OC,self.oc)]
        if profile:
            native_src = lock["sources"]["opencode"]
            physical = {}
            if profile["kind"]=="upstream-native-physical-admission":
                counts={"ordinary":1,"tampered":0,"missing":0,"denied":0,"non200":0,"malformed":0,"mismatch":0,
                        "two-steps":2,"second-denied":1,"retry":2,"settle-failed":1,"subagent":1}
                cases=[]
                for name,n in counts.items():
                    attempts = [name+str(i) for i in range(2 if name in {"two-steps","second-denied","retry"} else 1)]
                    if name in {"ordinary","missing","tampered"}:
                        attempts=[]
                    settled = {"two-steps":attempts,"second-denied":attempts[:1],"retry":attempts[1:],
                               "settle-failed":attempts*2,"subagent":attempts}.get(name,[])
                    cases.append({"case":name,"posts":[str(i+1)*64 for i in range(n)],"reserves":attempts,"settlements":settled})
                physical={"productTree":profile["patchedTree"],"patches":profile["patches"],
                          "physicalAdmission":{"format":"sobol.native-physical-admission.v1","status":"PASS","executableSha256":components.digest(self.native),"cases":cases}}
            write(components.NATIVE_RECEIPT, {**physical,"format":"sobol.native-opencode-inference.v1","status":"PASS",
                  "executableSha256":components.digest(self.native),"upstreamCommit":native_src["commit"],
                  "upstreamTree":profile["tree"],"dependencyLockSha256":native_src["dependencyLock"]["sha256"],
                  "selection":"release-witness-provider/release-witness-model","physicalRequests":1,
                  "replyObserved":True,"requestSha256":"c"*64})
            tested.append((components.NATIVE_OC,self.native))
        self.files["build-output.sha256"].write_text("".join(f"{components.digest(path)}  {name}\n" for name, path in
                                                          tested))
        self.anchor = components.subject(components.read_evidence(self.files))

    def stage(self):
        return components.stage(self.demo, self.pkg, self.dest, self.anchor)

    def test_quarantine_offline_check_retry_and_wrong_platform(self):
        self.assertEqual(self.stage(), self.stage())
        shutil.rmtree(self.demo)
        result = components.check(self.dest, self.anchor)
        self.assertEqual((result["files"], result["productionActivated"]), (3, False))
        with mock.patch.object(components.platform, "machine", return_value="unknown"):
            with self.assertRaisesRegex(ValueError, "unsupported component host"):
                components.check(self.dest, self.anchor)
        (self.dest / "surplus").mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "unexpected staged directory"):
            components.check(self.dest, self.anchor)

    def test_stock_opencode_requires_a_physical_model_receipt_for_these_bytes(self):
        native = json.loads(self.files[components.NATIVE_RECEIPT].read_bytes())
        profile=json.loads(self.files["candidate.lock.json"].read_bytes())["sources"]["opencode"]["productProfile"]
        if profile["kind"]=="upstream-native-physical-admission":
            from copy import deepcopy
            report=deepcopy(native)
            case=next(c for c in report["physicalAdmission"]["cases"] if c["case"]=="two-steps")
            case["settlements"]=case["settlements"][:1]
            self.files[components.NATIVE_RECEIPT].write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "settle two physical requests"):
                components.read_evidence(self.files)
            wrong_native = {**native, "physicalAdmission":{**native["physicalAdmission"], "executableSha256":"0"*64}}
            self.files[components.NATIVE_RECEIPT].write_text(json.dumps(wrong_native))
            with self.assertRaisesRegex(ValueError, "native product inference evidence"):
                components.read_evidence(self.files)
        for change in ({"physicalRequests":0},{"upstreamTree":"0"*40},{"executableSha256":"0"*64}):
            self.files[components.NATIVE_RECEIPT].write_text(json.dumps({**native, **change}))
            with self.assertRaisesRegex(ValueError, "native product inference evidence"):
                components.read_evidence(self.files)

    def test_exit_zero_wrong_version_never_publishes(self):
        self.compile("2.4.3-other")
        self.populate()
        with self.assertRaisesRegex(ValueError, "running OpenCode version"):
            self.stage()
        self.assertFalse(self.dest.exists())

    def test_changed_bytes_pin_and_unsafe_inventory(self):
        self.t3.write_text("modified since smoke")
        with self.assertRaisesRegex(ValueError, "compiled bytes differ"):
            self.stage()
        self.assertFalse(self.dest.exists())
        self.files["build-output.sha256"].write_text("0" * 64 + "  ../../escape\n")
        with self.assertRaisesRegex(ValueError, "unexpected or duplicate"):
            components.read_evidence(self.files)

    def test_receipt_mixup_and_symlink_input(self):
        src = json.loads(self.files["source-receipt.json"].read_bytes())
        src["sources"]["t3"]["patchedTree"] = "bad"
        self.files["source-receipt.json"].write_text(json.dumps(src))
        with self.assertRaisesRegex(ValueError, "revision or dependency"):
            self.stage()
        self.populate()
        p = self.t3.parent
        moved = self.root / "outside"
        p.rename(moved)
        p.symlink_to(moved)
        with self.assertRaisesRegex(ValueError, "unsafe component parent"):
            self.stage()


if __name__ == "__main__":
    unittest.main()
