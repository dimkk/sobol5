import copy
from pathlib import Path
import tempfile
import unittest

from index_installed_steps import canonical, DEFINITIONS, index_reports, sha


class InstalledStepIndexTest(unittest.TestCase):
    runtime = {"tarSha256":"1"*64, "generation":"2"*64}
    definitions = Path(__file__).resolve().parents[1]/"fixtures/scenarios"

    def setUp(self):
        self.world = {"schema":"sobol.h2.scenario-variant-world.v1","scenarioId":"E2E-03","variant":"office",
                      "role":"receiver","runtimeSha256":self.runtime["tarSha256"],"generation":self.runtime["generation"],
                      "fixtureSha256":DEFINITIONS["E2E-03"],"installationSha256":"3"*64,"bootSha256":"4"*64}
        self.step = {"schema":"sobol.h2.scenario-variant-operation.v1","scenarioId":"E2E-03","stepId":"S15",
                     "worldSha256":sha(canonical(self.world)), "surface":"office"}

    def index(self, rows):
        record = {"schema":"sobol.h2.receiver-counterexample.v1","runtimeSha256":self.runtime["tarSha256"],
                  "generation":self.runtime["generation"],"completed":rows}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/"receipt.json"
            path.write_bytes(canonical(record))
            index = index_reports("5"*64,self.runtime,[path],self.definitions,root/"inventory")
            self.assertEqual((root/"inventory"/sha(path.read_bytes())).read_bytes(),path.read_bytes())
            return index["scenarios"]

    def test_world_is_separate_from_step_and_original_hold_is_preserved(self):
        scene = self.index([self.world, self.step, {"phase":"E2E-03.S14"}])["E2E-03"]
        self.assertEqual([item["pointer"] for item in scene["worlds"]["office"]], ["/completed/0"])
        self.assertEqual([item["pointer"] for item in scene["steps"]["S15"]], ["/completed/1"])
        self.assertEqual(len(scene["steps"]["S14"]), 1)
        self.assertEqual(scene["steps"]["S01"], [])

    def test_mismatched_bindings_are_refused(self):
        for collection, key, bad in ((0,"fixtureSha256","9"*64), (0,"installationSha256","missing"),
                                     (1,"stepId","S99"), (1,"worldSha256","9"*64), (1,"surface","api")):
            with self.subTest(key=key):
                records = copy.deepcopy([self.world,self.step])
                records[collection][key] = bad
                with self.assertRaises(ValueError):
                    self.index(records)
