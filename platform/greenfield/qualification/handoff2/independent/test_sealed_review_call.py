"""Pin the write-only finalizer receiver to the exact two native intents and issuer."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from handoff_host import canonical
from sealed_review_call import review_response


class SealedRetryTest(unittest.TestCase):
    def setUp(self):
        self.original = {"requestId": "initial", "scope": {"rootId": "finalizer"},
                         "expected": {"policyRevision": 2, "branchRevision": 23, "activationGeneration": 1},
                         "args": {"signedEvidenceRef": {"id": "event", "digest": "digest"}}}
        self.current = {**self.original["expected"], "branchRevision": 24}
        self.effective = {**self.original, "requestId": "retry", "expected": self.current}

        def receipt(command, status):
            intent = {"schemaVersion": "sobol.office-mcp.v1", "operation": "acceptance.record", **command}
            return {"schemaVersion": intent["schemaVersion"], "operationId": "record-" + command["requestId"],
                    "requestId": command["requestId"], "intentDigest": "sha256:" + hashlib.sha256(canonical(intent)).hexdigest(),
                    "status": status, "audit": {"actorRef": "native:finalizer", "channel": "mcp",
                    "causationRequestId": command["requestId"], "operation": "acceptance.record", "expected": command["expected"],
                    "actual": self.current}}

        self.initial = receipt(self.original, "rejected")
        self.initial.update(resultRef=None, phase=None, nextAction=None)
        self.initial["error"] = {"code": "STALE_REVISION", "current": self.current}
        self.retry = receipt(self.effective, "succeeded")
        self.wire = {"schema": "sobol.h2.sealed-review-call.v1", "initial": self.initial, "retry": self.retry}

    def verify(self, wire):
        return review_response(json.dumps(wire), self.original, "retry", "finalizer")

    def test_both_typed_receipts_and_direct_success(self):
        self.assertEqual(self.verify(self.wire), (self.effective, self.retry,
                         [{"command": self.original, "receipt": self.initial}]))
        direct = {"schema": self.wire["schema"], "initial": self.retry, "retry": None}
        self.assertEqual(review_response(json.dumps(direct), self.effective, "another", "finalizer"),
                         (self.effective, self.retry, []))
        refusal = {**self.wire, "retry": None}
        self.assertEqual(self.verify(refusal), (self.original, self.initial, []))

    def test_wrong_preconditions_actor_and_identity(self):
        changes = [("initial.resultRef", {"id": "result"}), ("initial.phase", "published"),
                   ("initial.nextAction", "execute"), ("initial.error.code", "FORBIDDEN"), ("initial.error.current.policyRevision", 3),
                   ("initial.error.current.activationGeneration", 2), ("initial.audit.actual.branchRevision", 29),
                   ("initial.audit.actorRef", "native:other"), ("retry.audit.actorRef", "native:other"),
                   ("retry.requestId", "unrelated"), ("retry.operationId", self.initial["operationId"]),
                   ("retry.intentDigest", self.initial["intentDigest"]), ("initial.intentDigest", self.retry["intentDigest"])]
        for path, replacement in changes:
            # Simulate received bytes. Each field is independent even when our construction reused a cut object.
            wire = json.loads(json.dumps(self.wire))
            keys = path.split(".")
            target = wire
            for field in keys[:-1]:
                target = target[field]
            target[keys[-1]] = replacement
            with self.subTest(path=path), self.assertRaises(AssertionError):
                self.verify(wire)
        changed = deepcopy(self.original)
        changed["args"]["signedEvidenceRef"]["id"] = "different-event"
        with self.assertRaises(AssertionError):
            review_response(json.dumps(self.wire), changed, "retry", "finalizer")
