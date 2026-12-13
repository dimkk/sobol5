from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scenario_surface import ScenarioSurface


class SurfaceGrant(unittest.TestCase):
    def test_control_pair_validates_both_steps_and_grants_once_per_scope(self):
        surface = ScenarioSurface.__new__(ScenarioSurface)
        surface.variant = "mcp"
        surface.scenario_id = "E2E-02"
        pair = [("S15", "scope.pause"), ("S17", "scope.resume")]
        surface.steps = {k: {"operation": op} for k, op in pair}
        surface.catalog = {op: {"neededPermission": "sobol:control"} for _, op in pair}
        grants = []
        surface.grant_mcp = lambda scope, rights: grants.append((scope, rights))
        with self.assertRaises(ValueError):
            surface.prepare_group("child", [pair[0], ("S17", "scope.pause")])
        self.assertEqual(grants, [])
        surface.prepare_group("child", pair)
        surface.prepare_group("other", pair)
        self.assertEqual(grants, [("child", ["sobol:control"]), ("other", ["sobol:control"])])
        surface.variant = "office"
        surface.prepare_group("manual", pair)
        self.assertEqual(len(grants), 2)
