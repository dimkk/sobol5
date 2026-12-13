"""Cross-check the native receiver's S08/S12/S15/S17 evidence with the detached S21 verifier."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "independent")]
from advisor_scenario import NativeOfficeActor, Step, TOOLS
from repair_parity_bytes import canonical, sha
from repair_seed import temporary_authority
from repair_parity_world import check_resume_grant, fixture_rate
from repair_worker_preview import player_from_ocr


class PlayerIdentity(unittest.TestCase):
    def test_verbatim_hex_crop_requires_consensus_and_full_status(self):
        uuid = "f0000000-0000-4000-8000-000000000001"
        line = "Player £0000000-0000-4000-8000-000000000001 | Players 0 | Hits 0"
        hints = {scale: uuid for scale in (4, 5, 6)}
        self.assertEqual(player_from_ocr(lambda _: line, hints.__getitem__), uuid)
        for scale in hints:
            for bad in (uuid[:-1]+"2", uuid.replace("f", "£"), " " + uuid):
                with self.subTest(scale=scale, bad=bad), self.assertRaises(ValueError):
                    player_from_ocr(lambda _: line, {**hints, scale: bad}.__getitem__)
        with self.assertRaises(ValueError):
            player_from_ocr(lambda _: line.replace("Hits 0", "Hits 1"), hints.__getitem__)

    def test_only_three_identical_raw_uuids_resolve_an_ambiguous_hint(self):
        uuid = "00000000-0000-4000-8000-000000000001"
        line = f"Player {uuid} | Players 0 | Hits 0"
        values = {3: line.replace("001", "00l"), 4: line, 5: line, 6: line}
        self.assertEqual(player_from_ocr({3: line}.__getitem__), uuid)
        self.assertEqual(player_from_ocr(values.__getitem__), uuid)
        for bad in (line.replace("001", "002"), line.replace("001", "0!01"), line.replace("Hits 0", "Hits 1")):
            for scale in (4, 5, 6):
                with self.subTest(scale=scale, bad=bad), self.assertRaises(ValueError):
                    player_from_ocr({**values, scale: bad}.__getitem__)
        with self.assertRaises(ValueError):
            player_from_ocr(lambda scale: values[3])


class FixtureRates(unittest.TestCase):
    def test_installed_instance_selects_tariff_not_wire_model(self):
        fixture = json.loads((HERE / "fixtures/organization.fixture.v1.json").read_bytes())
        rates = fixture["pricing"]["ratesPerToken"]
        wire = {"providerId": "release-witness-provider", "model": "release-witness-model",
                "selection": "release-witness-provider/release-witness-model"}
        self.assertNotEqual(rates["inert"], rates["inert-alt"])
        for instance, alias in (("opencode_alt", "inert-alt"), ("opencode", "inert")):
            profile = dict(wire, instanceId=instance)
            self.assertEqual(fixture_rate(profile, fixture), rates[alias])
            with self.assertRaises(ValueError):
                fixture_rate(dict(profile, model=alias), fixture)
        with self.assertRaises(ValueError):
            fixture_rate(dict(wire, instanceId="unexpected"), fixture)


class RepairAuthority(unittest.TestCase):
    def setUp(self):
        self.scope = {"organizationId": "org", "branchId": "main", "rootId": "keeper", "extent": "subtree"}
        self.cut = {"branchRevision": 17, "policyRevision": 4, "activationGeneration": 2}
        self.actor = NativeOfficeActor(SimpleNamespace(
            managed_office_code_mode=True, request_digests=["initial", "reply", "replay"], response="done"))
        self.actor.binding = {"threadId": "keeper-thread"}
        self.actor._provision = lambda op, *_: {"commitSeq": 10 if op == "control.grant" else 12}

    def observe(self, operation, rights, target, replay):
        """Generate retained call records through the same conditional dispatch and tool receiver."""
        actor = self.actor
        command = {"scope": target, "expected": self.cut, "requestId": "request", "args": {}}
        intent = {"schemaVersion": "sobol.office-mcp.v1", "operation": operation, **command}
        receipt = {"schemaVersion": intent["schemaVersion"], "requestId": command["requestId"],
                   "operationId": "op", "status": "succeeded", "commitSeq": 11,
                   "intentDigest": "sha256:"+sha(canonical(intent)),
                   "audit": {"actorRef": "native:keeper-thread", "operation": operation, "channel": "mcp",
                             "causationRequestId": command["requestId"], "expected": self.cut}}
        actor.grant(self.scope, rights)
        tools = [{"function": {"name": "execute"}}]
        actor.queue.put(Step(operation, command, False, self.scope))
        selected = actor.answer({"tools": tools}, 1)
        for i in range(2 if replay else 1):
            call_id = "tool-" + str(i)
            function = {"name": selected["name"], "arguments": canonical(selected["arguments"]).decode()}
            request = {"tools": tools, "messages": [
                {"role": "assistant", "tool_calls": [{"id": call_id, "function": function}]},
                {"role": "tool", "tool_call_id": call_id, "content": canonical(receipt).decode()}]}
            actor.queue.put(Step(operation, command, False) if replay and not i else None)
            selected = actor.answer(request, i+2)
            self.assertIsNone(actor.failure)
        if replay:
            actor.revoke(self.scope, rights)
        return command, receipt

    def check_keeper(self, operation):
        right = TOOLS[operation][1]
        args = self.observe(operation, [right, "sobol:read"], self.scope, True)
        calls, grants = self.actor.calls, self.actor.grants
        temporary_authority(*args, calls, grants, right)
        for edit in (lambda gs: gs.pop(), lambda gs: gs[0].update(commitSeq=11),
                     lambda gs: gs[1].update(commitSeq=11), lambda gs: gs[0]["permissions"].append("sobol:control"),
                     lambda gs: gs[0]["permissions"].remove("sobol:read"),
                     lambda gs: gs[1].update(scope={**self.scope, "branchId": "other"})):
            changed = deepcopy(grants)
            edit(changed)
            with self.assertRaises(ValueError):
                temporary_authority(*args, calls, changed, right)
        for edit in (lambda cs: cs[0].pop("guardScope"), lambda cs: cs[0]["guardScope"].update(rootId="other"),
                     lambda cs: cs[0]["expected"].update(activationGeneration=7),
                     lambda cs: cs[1].update(guardScope=self.scope)):
            changed = deepcopy(calls)
            edit(changed)
            with self.assertRaises(ValueError):
                temporary_authority(*args, changed, grants, right)

    def test_scoped_delegate(self):
        self.check_keeper("workOrder.delegate")

    def test_scoped_review_request(self):
        self.check_keeper("acceptance.request")

    def test_sealed_finalizer_cannot_gain_read_access(self):
        rights = ["sobol:acceptance:record"]
        self.actor.grant(self.scope, rights)
        self.actor.revoke(self.scope, rights)
        args = ({"scope": self.scope}, {"commitSeq": 11}, [{}, {}], self.actor.grants, rights[0])
        temporary_authority(*args)
        for grant in self.actor.grants:
            grant["permissions"].append("sobol:read")
        with self.assertRaises(ValueError):
            temporary_authority(*args)

    def test_resume_uses_distinct_keeper_scope_original_model_and_exact_tool_receipt(self):
        model = "local"
        model_id = "t3."+sha(canonical(["opencode", model]))
        target = {**self.scope, "rootId": "child", "extent": "self"}
        args = self.observe("scope.resume", ["sobol:read", "sobol:control", "sobol:model:select:"+model_id],
                            target, False)
        routes = [{"model": model, "model_id": model_id, "work_order_id": "child"}]
        phase = {"keeperWorkOrderId": "keeper", "producerWorkOrderId": "child",
                 "grants": self.actor.grants, "calls": self.actor.calls}
        check_resume_grant(routes, phase, *args)
        for edit in (lambda x: x["grants"][0].update(scope=target),
                     lambda x: x["grants"][0]["permissions"].pop(1),
                     lambda x: x["calls"][0].update(guardScope=target),
                     lambda x: x["calls"][0]["scopeResumeDelivery"]["issuer"].update(toolCallId="other"),
                     lambda x: x["calls"][0]["scopeResumeDelivery"]["result"].update(content="{}")):
            changed = deepcopy(phase)
            edit(changed)
            with self.assertRaises(ValueError):
                check_resume_grant(routes, changed, *args)
        with self.assertRaises(ValueError):
            check_resume_grant(routes+[{**routes[0], "model": "other"}], phase, *args)
