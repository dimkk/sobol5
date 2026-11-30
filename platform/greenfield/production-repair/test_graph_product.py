import base64
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import grader
from contract import BRIEF, CRITERIA, PLAN_DIGEST
from graph_product import git_tree, verify_public


def oid(content):
    return hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()


class GraphReviewTest(unittest.TestCase):
    def test_real_signature_workspace_and_cross_job_receipt_binding(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp)
            key, public = grader.keys(bundle)
            (bundle / "producer-grader-public.pem").write_bytes(public.read_bytes())
            store = bundle / "store"
            source = bundle / "input"
            source.mkdir()
            repo = bundle / "source.git"
            subprocess.run(["git", "init", "--bare", "--quiet", repo], check=True)
            owner = "s5.source.work"
            result = {
                "format": "sobol.graph-product.v1",
                "sourceOrder": owner,
                "forkOrder": "s5.child.work",
                "sourceOrigin": owner,
                "forkOrigin": owner,
                "planDigest": PLAN_DIGEST,
                "planRevision": 1,
                "signed": {},
                "transfer": {
                    "decisionMode": "verified",
                    "from": "producer",
                    "branch": "alternate",
                    "key": "release",
                    "decision": "accepted-decision",
                },
                "isolatedRestoredWorker": True,
                "gcVerified": True,
            }
            native = {"repair": {"workOrderId": owner, "organizationPlanVersions": [{"revision": 1, "digest": PLAN_DIGEST}]}, "plan": {"digest": PLAN_DIGEST}}
            for name, slot, total in (("repair", "before", 4), ("accepted", "after", 2)):
                (source / "app.mjs").write_text("export const total=" + str(total) + ";\n")
                version = grader.freeze.freeze_closed(source, store)
                closed = (store / (version + ".json")).read_bytes()
                evidence = {
                    "clickTotals": [total // 2, total],
                    "beforeRestart": [total, total],
                    "afterRestart": [total, total],
                    "identitiesDistinct": True,
                    "identitiesStable": True,
                    "viewportChanged": True,
                }
                body = {
                    "format": "sobol.tally-verdict.v1",
                    "decision": name,
                    "evidence": evidence,
                    "binding": {
                        "input": grader.freeze.sha(BRIEF.encode()),
                        "criteria": grader.freeze.sha(grader.freeze.canonical(CRITERIA)),
                        "artifact": version,
                        "workOrderId": owner,
                        "generation": 1,
                        "plan": PLAN_DIGEST,
                    },
                }
                envelope = {
                    "body": body,
                    "signature": base64.b64encode(
                        grader.verify.openssl(grader.freeze.canonical(body), key)
                    ).decode(),
                }
                proof = grader.freeze.canonical(envelope)
                result["signed"][name] = {
                    "command": {
                        "op": "review.submit",
                        "branch": "producer",
                        "order": "work",
                        "criteria": "criterion",
                        "key": name + "-decision",
                        "generation": 1,
                        "expectedPlanRevision": 1,
                        "result": "initial" if slot == "before" else "release",
                        "receiptOid": oid(proof),
                        "inputOid": oid(BRIEF.encode()),
                        "criteriaOid": oid(grader.freeze.canonical(CRITERIA)),
                        "artifactOid": oid(closed),
                    },
                    "ack": {"decision": name, "receiptRef": "sha256:" + grader.freeze.sha(proof)},
                    "signed": envelope,
                }
                native["repair"][slot] = body
                if slot == "after":
                    native["repair"]["acceptedArtifact"] = result["frozenArtifact"] = version
                    result["artifact"] = oid(closed)
                    result["workspace"] = git_tree(repo, json.loads(closed)["entries"])

            def write(data):
                raw = grader.freeze.canonical(data)
                (bundle / "organization.json").write_bytes(raw)
                native["repair"]["organizationReceiptDigest"] = grader.freeze.sha(raw)

            write(result)
            self.assertEqual(verify_public(bundle, native)["artifact"], result["artifact"])
            for key_path, fake in [
                (("workspace",), "f" * 40),
                (("transfer", "decisionMode"), "owner"),
                (("sourceOrigin",), "different"),
                (("signed", "repair", "command", "artifactOid"), result["artifact"]),
                (("signed", "repair", "command", "expectedPlanRevision"), 2),
                (
                    ("signed", "accepted", "signed", "signature"),
                    result["signed"]["repair"]["signed"]["signature"],
                ),
            ]:
                forged = copy.deepcopy(result)
                item = forged
                for field in key_path[:-1]:
                    item = item[field]
                item[key_path[-1]] = fake
                write(forged)
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    verify_public(bundle, native)
            def resign(item, digest):
                signed = item["signed"]
                signed["body"]["binding"]["plan"] = digest
                body = grader.freeze.canonical(signed["body"])
                signed["signature"] = base64.b64encode(grader.verify.openssl(body, key)).decode()
                raw = grader.freeze.canonical(signed)
                item["ack"]["receiptRef"] = "sha256:" + grader.freeze.sha(raw)
                item["command"]["receiptOid"] = oid(raw)

            other = copy.deepcopy(result)
            resign(other["signed"]["repair"], "f" * 64)
            write(other)
            with self.assertRaises(ValueError):
                verify_public(bundle, native)

            updated = copy.deepcopy(result)
            next_plan = grader.freeze.sha(b"independent revision with different plan")
            updated["planRevision"], updated["planDigest"] = 2, next_plan
            accepted = updated["signed"]["accepted"]
            accepted["command"]["expectedPlanRevision"] = 2
            resign(accepted, next_plan)
            updated_native = copy.deepcopy(native)
            updated_native["plan"]["digest"] = next_plan
            updated_native["repair"]["after"] = accepted["signed"]["body"]
            updated_native["repair"]["organizationPlanVersions"].append({"revision": 2, "digest": next_plan})
            write(updated)
            updated_native["repair"]["organizationReceiptDigest"] = native["repair"]["organizationReceiptDigest"]
            self.assertEqual(verify_public(bundle, updated_native)["planRevision"], 2)
            write(result)
            native["repair"]["organizationReceiptDigest"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "receipt substitution"):
                verify_public(bundle, native)


if __name__ == "__main__":
    unittest.main()
