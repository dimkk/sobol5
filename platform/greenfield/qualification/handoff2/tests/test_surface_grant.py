import hashlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scenario_surface import ScenarioSurface
from experiment_scenario import configure_experiment_child, experiment_resume_selection
from compare_experiment_worlds import digest, validate_operation
from handoff_host import canonical


class SurfaceGrant(unittest.TestCase):
    def test_receipt_requires_visible_localized_status_and_phase_even_if_resealed(self):
        world = {"variant":"office", "scenarioId":"E2E-02"}
        step = {"id":"S15", "operation":"scope.pause"}
        request = {"requestId":"req", "expected":{}, "args":{"reason":"observed pause"}, "scope":self.child}
        intent = {"schemaVersion":"sobol.office-mcp.v1","operation":"scope.pause",**request}
        audit = {"operation":"scope.pause","causationRequestId":"req","expected":{},
                 "channel":"office","actorRef":"installation-owner"}
        result = {"schemaVersion":intent["schemaVersion"],"operationId":"op","requestId":"req",
                  "commitSeq":9,"status":"succeeded","phase":"paused","audit":audit,
                  "resultRef":{"id":"experiment"},"intentDigest":"sha256:"+digest(intent)}
        visible = ("Статус\nВыполнено\nОперация\nop\nЗапрос\nreq\nФиксация\n9\nФаза\nНа паузе\n"
                   "Канал\noffice\nОтпечаток\n"+result["intentDigest"]+"\nРезультат\nexperiment")
        def verify(text):
            ui = {"staged":True,"confirmed":True,"visibleReceipt":True,"uiRequestId":"req",
                  "renderedReceipt":text,"renderedSha256":hashlib.sha256(text.encode()).hexdigest()}
            row = {"scenarioId":world["scenarioId"],"surface":"office","worldSha256":digest(world),
                   "operation":"scope.pause","request":request,"response":result,"durableReceipt":result,
                   "requestSha256":digest(request),"responseSha256":digest(result),"requestId":"req","commitSeq":9,
                   "outcome":"succeeded","auditChannel":"office","actorRef":audit["actorRef"],"physical":ui}
            return validate_operation(row,world,step)
        self.assertEqual(verify(visible)["phase"], "paused")
        for old,new in (("Статус\nВыполнено\n",""),("Выполнено","Запрос принят"),("На паузе","paused"),
                        ("На паузе","В работе"),("experiment","another"),("req","unrelated")):
            with self.subTest(field=old), self.assertRaisesRegex(ValueError, "rendered DOM receipt"):
                verify(visible.replace(old,new))

    def setUp(self):
        self.study = {"branchId":"source", "organizationId":"org", "rootId":"study", "extent":"subtree"}
        self.child = {**self.study, "branchId":"experiment", "rootId":None}
        self.primary, self.alternate = ("t3." + c*64 for c in "ab")
        self.settings = {"modelId":self.alternate,"targetBranchId":"experiment"}
        intent = {"schemaVersion":"sobol.office-mcp.v1", "operation":"branch.configure", "scope":self.child,
                  "requestId":"configure", "expected":{"policyRevision":11}, "args":self.settings}
        self.receipt = {"operationId":"s10", "requestId":"configure", "status":"succeeded",
                        "intentDigest":"sha256:"+hashlib.sha256(canonical(intent)).hexdigest(),
                        "resultRef":{"id":"experiment","scope":self.child},
                        "audit":{"expected":intent["expected"],"operation":"branch.configure",
                                 "channel":"mcp","actorRef":"native:advisor"}}
        self.policy = 20
        self.models = []
        self.changes, self.observed = [], []

    def caps(self, region):
        models = [self.primary] if region == self.study else self.models
        return {"readPoint":{"branchId":region["branchId"]},
                "data":{"allowedModelIds":list(models),"availableOperations":["scope.pause","scope.resume"],
                        "serverEpoch":"one","bindingEpoch":0,"policyRevision":self.policy}}

    def change(self, op, region, expected, permissions):
        self.assertEqual((self.child, self.policy, ["sobol:model:select:"+self.alternate]),
                         (region, expected, permissions))
        self.changes.append(op)
        self.models = [self.alternate] if op=="control.grant" else []
        self.policy += 1
        return {"policyRevision":self.policy}

    def resume(self, variant, caps=None):
        return experiment_resume_selection(variant, self.study, self.child, self.settings, self.receipt,
                                           caps or self.caps, self.change, self.observed.append)

    def test_owner_uses_existing_selection_and_mcp_returns_it_even_on_failure(self):
        self.models = [self.primary, self.alternate]
        for variant in ("api", "office"):
            with self.resume(variant):
                self.assertEqual(self.changes, [])
        self.models = []
        with self.assertRaisesRegex(RuntimeError, "producer failed"):
            with self.resume("mcp"):
                self.assertEqual(self.models, [self.alternate])
                raise RuntimeError("producer failed")
        self.assertEqual(self.changes, ["control.grant", "control.revoke"])
        row = self.observed[-1]
        self.assertEqual([row[k]["allowedModelIds"] for k in ("before","active","after")],
                         [[],[self.alternate],[]])
        self.assertEqual(row["sourceAfter"]["allowedModelIds"], [self.primary])

    def test_s17_rejects_another_configuration_or_already_wider_client(self):
        self.settings["modelId"] = self.primary
        with self.assertRaisesRegex(AssertionError, "configured experimental child"):
            with self.resume("mcp"):
                self.fail("another selection reached the producer")
        self.settings["modelId"] = self.alternate
        self.models = [self.primary]
        with self.assertRaisesRegex(AssertionError, "unexpected authority"):
            with self.resume("mcp"):
                self.fail("already-authorized client reached the producer")
        self.assertEqual(self.changes, [])

    def test_s17_refuses_an_extra_model_and_releases_the_single_selection(self):
        def extra(region):
            result = self.caps(region)
            if self.models:
                result["data"]["allowedModelIds"].append(self.primary)
            return result
        with self.assertRaisesRegex(AssertionError, "exceeded"):
            with self.resume("mcp", extra):
                self.fail("unbounded selection reached the producer")
        self.assertEqual(self.changes, ["control.grant", "control.revoke"])
        self.assertEqual(self.models, [])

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
