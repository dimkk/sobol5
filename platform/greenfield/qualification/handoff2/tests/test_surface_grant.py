from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scenario_surface import ScenarioSurface
from experiment_scenario import configure_experiment_child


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

    def test_child_advisor_is_bound_to_the_final_policy_before_s10(self):
        pair = [("S15", "scope.pause"), ("S17", "scope.resume")]
        child = {"branchId": "child"}
        rights = ["sobol:branch:configure", "sobol:control"]
        settings = {"targetBranchId": "child", "modelId": "alternate"}
        for variant in ("mcp", "office", "api"):
            with self.subTest(variant=variant):
                surface = ScenarioSurface.__new__(ScenarioSurface)
                surface.variant = variant
                surface.scenario_id = "E2E-02"
                surface.steps = {k: {"operation": op} for k, op in pair}
                surface.catalog = {op: {"neededPermission": "sobol:control"} for _, op in pair}
                grants = []

                class Actor:
                    def grant(self, scope, permissions):
                        grants.append(("advisor", scope, permissions))
                        self.policy = len(grants)
                        return {"policyRevision": self.policy}

                    def call(self, operation, intent):
                        if self.policy != len(grants):
                            raise AssertionError("stale native advisor")
                        return operation, intent

                surface.grant_mcp = lambda scope, permissions: grants.append(("external", scope, permissions))

                def envelope(scope, args):
                    return {"scope": scope, "args": args, "expected": {"policyRevision": len(grants)}}

                configured = configure_experiment_child(surface, Actor(), child, rights, envelope, settings)
                external = [("external", child, ["sobol:control"])] if variant == "mcp" else []
                self.assertEqual(grants, external + [("advisor", child, rights)])
                self.assertEqual(configured, ("branch.configure", envelope(child, settings)))

                def changed(scope, args):
                    issued = envelope(scope, args)
                    issued["expected"]["policyRevision"] += 1
                    return issued

                grants.clear()
                with self.assertRaisesRegex(AssertionError, "policy changed"):
                    configure_experiment_child(surface, Actor(), child, rights, changed, settings)
                self.assertEqual(grants, external + [("advisor", child, rights)])
