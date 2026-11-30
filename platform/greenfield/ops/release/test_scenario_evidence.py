"""Contract controls for first-hand installed world inputs. No release receipts are produced."""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from scenario_evidence import DEFINITIONS, assertion_id, trace_evidence


class CrossMachineIdentity(unittest.TestCase):
    def setUp(self):
        path = next((Path(__file__).resolve().parents[2] / "qualification/handoff2/fixtures/scenarios").glob("E2E-03-*.json"))
        self.objects = {}
        self.scenario = json.loads(path.read_bytes())
        self.definition = self.put(path.read_bytes())
        self.assertEqual(self.definition, DEFINITIONS["E2E-03"])
        self.source = "c" * 40
        self.runtime = "d" * 64
        self.generation = "e" * 64
        self.subject = "f" * 64
        self.proof = self.put(b"ordinary unit-level assertion fixture")
        self.runs = {}
        self.record = {"criterion":"E2E-03","scenario":self.definition,"subject":self.subject,"runtimeSha256":self.runtime,
                       "variants":{},"counts":{"executed":1000,"assertions":1000}}
        for variant in ("api","mcp","office"):
            def world(role):
                return {"schema":"sobol.h2.scenario-variant-world.v1","phase":"scenario-variant-world",
                        "generation":self.generation,"runtimeSha256":self.runtime,"fixtureSha256":self.definition,
                        "role":role,"scenarioId":"E2E-03","variant":variant,
                        "bootSha256":assertion_id(["boot",role]),"installationSha256":assertion_id([variant,role])}
            a,b = world("donor"),world("receiver")
            machine = lambda w: {k:w[k] for k in ("installationSha256","bootSha256")}
            common = {"schema":"sobol.h2.installed-probe.v1","generation":self.generation,"runtimeSha256":self.runtime}
            transfer = {"bundleSha256":assertion_id([variant,"bundle"]),"semanticSha256":assertion_id([variant,"semantic"])}
            donor = {**common,"verified":[a],"hostExport":{"phase":"source-export-survived-sigkill",**transfer}}
            receiver = {**common,"verified":[b],"scope":"installed-distinct-host-paused-restore",
                        "producer":machine(a),"receiver":machine(b),**transfer}
            steps = []
            for item in self.scenario["steps"]:
                surface = variant if item["surface"] == "variant" else item["surface"]
                observed = {"id":item["id"],"operation":item["operation"],"surface":surface,"result":self.proof,
                            "checks":[{"assertion":assertion_id(check),"passed":True,"evidence":self.proof}
                                      for check in item["assertions"]]}
                if surface == "mcp_native":
                    observed["nativeBinding"] = self.proof
                steps.append(observed)
            self.runs[variant] = {"format":"sobol.h2-scenario-run.v1","source":self.source,"subject":self.subject,
                "scenario":self.definition,"seed":self.scenario["seed"],"variant":variant,"steps":steps,
                "installation":self.put(donor),"receiverInstallation":self.put(receiver)}

    def put(self, obj):
        raw = obj if isinstance(obj,bytes) else json.dumps(obj,sort_keys=True,separators=(",",":")).encode()
        digest = hashlib.sha256(raw).hexdigest()
        self.objects[digest] = raw
        return digest

    def check(self, runs):
        load = lambda h: json.loads(self.objects[h])
        trace_evidence({**self.record,"variants":{v:self.put(run) for v,run in runs.items()}},load,
                       lambda h:self.assertIn(h,self.objects),source=self.source,generation=self.generation,load_receipt=load)

    def test_distinct_pair_allows_other_variants_on_same_kernels(self):
        self.check(self.runs)

    def test_source_receiver_and_real_identity_substitutions_stop_release(self):
        examples = {
            "unrelated arbitrary bytes":(lambda r,raw,w:raw.clear()),
            "different variant":(lambda r,raw,w:w.update(variant="mcp")),
            "different generation":(lambda r,raw,w:w.update(generation="0"*64)),
            "different runtime":(lambda r,raw,w:raw.update(runtimeSha256="0"*64)),
            "different fixture":(lambda r,raw,w:w.update(fixtureSha256=DEFINITIONS["E2E-02"])),
            "different scenario":(lambda r,raw,w:w.update(scenarioId="E2E-02")),
            "donor as receiver":(lambda r,raw,w:w.update(role="donor")),
            "reused donor boot":(lambda r,raw,w:w.update(bootSha256=raw["producer"]["bootSha256"])),
            "reused donor installation":(lambda r,raw,w:w.update(installationSha256=raw["producer"]["installationSha256"])),
            "other peer installation":(lambda r,raw,w:raw["producer"].update(installationSha256="a"*64)),
            "different cut":(lambda r,raw,w:raw.update(bundleSha256="b"*64)),
            "different semantics":(lambda r,raw,w:raw.update(semanticSha256="a"*64)),
            "stale source":(lambda r,raw,w:r.update(source="d"*40)),
            "reused mcp receiver with fresh wrapper":(lambda r,raw,w:w.update(installationSha256=assertion_id(["mcp","receiver"]))),
        }
        for label, change in examples.items():
            runs = copy.deepcopy(self.runs)
            run = runs["api"]
            raw = json.loads(self.objects[run["receiverInstallation"]])
            world = raw["verified"][0]
            change(run,raw,world)
            if "receiver" in raw:
                raw["receiver"] = {k:world[k] for k in ("installationSha256","bootSha256")}
            run["receiverInstallation"] = self.put(raw)
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.check(runs)
        runs = copy.deepcopy(self.runs)
        del runs["office"]["receiverInstallation"]
        with self.assertRaisesRegex(ValueError,"receiverInstallation"):
            self.check(runs)
