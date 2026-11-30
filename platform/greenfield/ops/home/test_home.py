from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import home
import portable

HERE = Path(__file__).resolve().parent
POLICY = {"format": "sobol.home-policy.v1", "routes": {
    "local-small": {"location": "local", "contours": ["public", "internal", "restricted"],
                    "capabilities": ["tools"], "maxBytes": 4096},
    "local-next": {"location": "local", "contours": ["public", "internal", "restricted"],
                   "capabilities": ["tools", "image"], "maxBytes": 4096},
    "cloud-fast": {"location": "cloud", "contours": ["public"], "capabilities": ["tools"], "maxBytes": 4096}}}


def sh(*cmd, data=None, valid=True):
    p = subprocess.run(cmd, input=data, capture_output=True)
    if valid and p.returncode:
        raise AssertionError(p.stderr.decode(errors="replace")[-1000:] + p.stdout.decode(errors="replace")[-500:])
    return p


class HomeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.repo = self.folder / "source"
        self.repo.mkdir()
        self.policy = self.folder / "policy.json"
        self.policy.write_bytes(portable.canonical(POLICY))
        sh("git", "-C", self.repo, "init", "-q")
        self.asset_specs = [
            ("prompt", "instruction", "general/common.md", "Use signed facts.", True, [], "accepted", "internal"),
            ("a", "knowledge", "core/common.md", "A recognised memory.", False, ["term"], "accepted", "internal"),
            ("b", "memory", "history/common.md", "Second match.", False, ["term"], "accepted", "restricted"),
            ("unapproved", "instruction", "legacy/common.md", "UNREVIEWED-DATA", False,
             ["term"], "historical", "restricted"),
        ]
        self.manifest = self.make_home()
        self.root = self.seal()
        self.view = {"branch": "org-a", "at": 4, "entities": [
            {"key": "adviser", "id": "s5.a", "origin": "s5.origin-a", "kind": "matryoshka", "parent": None,
             "refs": [], "model": "local-small", "links": []},
            {"key": "keeper", "id": "s5.k", "origin": "s5.origin-k", "kind": "matryoshka", "parent": "adviser",
             "refs": [{"kind": "home", "oid": self.root}], "links": []},
            {"key": "unfinished", "kind": "obligation", "id": "s5.o", "origin": "s5.origin-o", "parent": "keeper",
             "state": "open", "text": "PRIVATE-MESSAGE-BODY"},
            {"key": "child", "kind": "matryoshka", "id": "s5.c", "origin": "s5.origin-c", "parent": "keeper"},
            {"key": "child-work", "kind": "order", "id": "s5.w", "origin": "s5.origin-w", "parent": "child"},
        ]}

    def write(self, path, data):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        raw = data if isinstance(data, bytes) else portable.canonical(data)
        file.write_bytes(raw)
        return sh("git", "-C", self.repo, "hash-object", "-w", file).stdout.decode().strip()

    def make_home(self):
        definition = {"format": "sobol.definition.v1", "id": "research/keeper", "capabilities": ["tools"]}
        manifest = {"format": "sobol.home.v1", "contour": "internal", "assets": [],
                    "definition": {"id": definition["id"], "oid": self.write("definition.json", definition)}}
        for key, kind, path, text, required, tags, state, contour in self.asset_specs:
            path = "materials/" + path
            oid = self.write(path, text.encode())
            decision = {"format": "sobol.home-decision.v1", "asset": key, "oid": oid, "state": state,
                        "source": "accepted/example"}
            mark = "decisions/" + key + ".json"
            asset = {"id": key, "kind": kind, "path": path, "oid": oid, "state": state, "mustInclude": required,
                     "tags": tags, "contour": contour, "decision": {"path": mark, "oid": self.write(mark, decision)}}
            manifest["assets"].append(asset)
        return manifest

    def seal(self):
        self.write("home.json", self.manifest)
        sh("git", "-C", self.repo, "add", ".")
        return sh("git", "-C", self.repo, "write-tree").stdout.decode().strip()

    def read(self, topics=None, policy=None, **kwargs):
        return home.resolve(self.view, "keeper", portable.Git(self.repo), policy or POLICY,
                            ["term"] if topics is None else topics, **kwargs)

    def test_bounded_deterministic_retrieval_and_origin(self):
        result = self.read()
        self.assertEqual(result, self.read())
        self.assertEqual(result["model"], "local-small")
        self.assertEqual([m["id"] for m in result["materials"]], ["prompt", "a", "b"])
        self.assertEqual([m["use"] for m in result["materials"]], ["reviewed-instruction", "reference", "reference"])
        self.assertEqual([o["key"] for o in result["obligations"]], ["unfinished"])
        self.assertEqual(result["origin"], "s5.origin-k")
        raw = portable.canonical(result)
        self.assertNotIn(b"UNREVIEWED-DATA", raw)
        self.assertNotIn(b"PRIVATE-MESSAGE-BODY", raw)
        budget = deepcopy(POLICY)
        budget["routes"]["local-small"]["maxBytes"] = len(portable.canonical(self.read(limit=1)))
        smaller = self.read(policy=budget)
        self.assertEqual([m["id"] for m in smaller["materials"]], ["prompt"])
        self.assertLessEqual(len(portable.canonical(smaller)), budget["routes"]["local-small"]["maxBytes"])

    def test_stale_ambiguous_missing_home_and_unavailable_material(self):
        with self.assertRaisesRegex(home.Hold, "stale-home-pin"):
            self.read(expected_home="e"*40)
        self.view["entities"][1]["refs"].append({"kind": "home", "oid": self.root})
        with self.assertRaisesRegex(home.Hold, "missing-or-ambiguous-home"):
            self.read()
        self.view["entities"][1]["refs"] = [{"kind": "home", "oid": "0"*40}]
        with self.assertRaisesRegex(home.Hold, "unavailable-or-oversized"):
            self.read()

    def test_material_oid_and_decision_are_independently_bound(self):
        d = self.manifest["assets"][1]["decision"]
        d["oid"] = self.write(d["path"], {"format": "sobol.home-decision.v1", "asset": "a", "oid": "f"*40,
                                            "state": "accepted", "source": "accepted/example"})
        self.view["entities"][1]["refs"][0]["oid"] = self.seal()
        with self.assertRaisesRegex(home.Hold, "home-provenance-mismatch"):
            self.read()
        self.manifest["assets"][1]["oid"] = "e"*40
        self.view["entities"][1]["refs"][0]["oid"] = self.seal()
        with self.assertRaisesRegex(home.Hold, "stale-home-content"):
            self.read()

    def test_holds_on_contour_capability_or_conflicting_identifiers(self):
        with self.assertRaisesRegex(home.Hold, "data-contour-denied"):
            self.read(model="cloud-fast")
        bad = deepcopy(POLICY)
        bad["routes"]["local-small"]["capabilities"] = []
        with self.assertRaisesRegex(home.Hold, "route-missing-capability"):
            self.read(policy=bad)
        self.manifest["assets"].append(deepcopy(self.manifest["assets"][1]))
        self.view["entities"][1]["refs"][0]["oid"] = self.seal()
        with self.assertRaisesRegex(home.Hold, "duplicate-or-unsupported"):
            self.read()

    @unittest.skipUnless(os.environ.get("SOBOL_TEST_T3"), "set SOBOL_TEST_T3 to the pinned patched T3 checkout")
    def test_native_recovery_and_switch_after_lost_response(self):
        t3 = Path(os.environ["SOBOL_TEST_T3"])
        src, dst = self.folder / "a.sqlite", self.folder / "b.sqlite"
        receiver = self.folder / "receiver"
        sh("git", "init", "-q", "--bare", receiver)
        entry = t3 / "apps/server/src/sobol/orgCli.ts"
        node = os.getenv("SOBOL_TEST_NODE", "node")
        def native(path, **cmd):
            return json.loads(sh(node, entry, path, data=portable.canonical(cmd)).stdout)
        native(src, op="init", branch="org-a")
        at = 0
        for e in self.view["entities"]:
            original = {k: v for k, v in e.items() if k in home.NATIVE_FIELDS and k != "origin"}
            r = native(src, op="put", branch="org-a", expected=at, request="seed-"+e["key"], entity=original)
            at = r["at"]
        checkpoint = native(src, op="checkpoint", branch="org-a", request="point")["checkpoint"]
        cli = HERE.parent / "organization/portable.py"
        wire = self.folder / "checkpoint.bundle"
        pack = json.loads(sh(sys.executable, cli, "save", checkpoint, self.repo, wire,
                             "--t3", t3, "--node", node, "--database", src).stdout)
        original_view = native(src, op="view", branch="org-a")
        self.repo.rename(self.folder / "gone")
        src.rename(self.folder / "old.sqlite")
        sh(sys.executable, cli, "restore", wire, pack["bundleSha256"], receiver, "future", "recover",
           "--t3", t3, "--node", node, "--database", dst)
        def home_cli(*args, action="resolve", valid=True):
            return sh(sys.executable, HERE / "home.py", action, "future", "keeper", receiver, self.policy,
                      "--t3", t3, "--node", node, "--database", dst, "--topic", "term", *args, valid=valid)
        old = json.loads(home_cli().stdout)["context"]
        self.assertEqual(old["origin"], next(e["origin"] for e in original_view["entities"] if e["key"] == "keeper"))
        self.assertEqual(old["model"], "local-small")
        self.assertEqual([e["key"] for e in old["obligations"]], ["unfinished"])
        held = home_cli("--model", "cloud-fast", "--at", "0", "--request", "deny", action="switch", valid=False)
        self.assertNotEqual(held.returncode, 0)
        self.assertEqual(json.loads(held.stdout), {"status": "hold", "reason": "data-contour-denied"})
        self.assertEqual(native(dst, op="view", branch="future")["at"], 0)
        switch = ("--model", "local-next", "--at", "0", "--request", "switch-1")
        changed = json.loads(home_cli(*switch, action="switch").stdout)
        self.assertEqual(changed, json.loads(home_cli(*switch, action="switch").stdout))
        new = json.loads(home_cli().stdout)["context"]
        self.assertEqual((new["model"], new["revision"]), ("local-next", 1))
        self.assertEqual(new["instance"], old["instance"])
        self.assertEqual(new["origin"], old["origin"])
        self.assertEqual(new["obligations"], old["obligations"])
        self.assertEqual(new["materials"], old["materials"])


if __name__ == "__main__":
    unittest.main()
