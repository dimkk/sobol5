#!/usr/bin/env python3
"""Resolve a matryoshka's pinned Git home for a bounded, policy-checked handoff."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "organization"))
import portable

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}")
CONTOURS = {"public", "internal", "restricted"}
MATERIALS = {"knowledge", "skill", "instruction", "memory"}
MAX_MANIFEST = 128 * 1024
MAX_ASSET = 256 * 1024
NATIVE_FIELDS = {"key", "kind", "origin", "parent", "model", "links", "refs", "text", "state"}


class Hold(ValueError):
    """A typed preflight outcome. Never include source bytes in a hold reason."""


def need(condition, code):
    if not condition:
        raise Hold(code)


def ident(x):
    need(isinstance(x, str) and ID.fullmatch(x), "invalid-identifier")
    return x


def tags(values):
    need(isinstance(values, list) and len(values) <= 32, "invalid-tags")
    found = [ident(t) for t in values]
    need(len(found) == len(set(found)), "duplicate-tag")
    return set(found)


class HomeTree:
    def __init__(self, repo, reader, root):
        self.algorithm, self.reader, self.root = repo.algorithm, reader, root
        self.cache = {}
        self.trees = {}
        self.remaining = 8 * 1024 * 1024

    def object(self, oid, kind):
        need(isinstance(oid, str) and portable.OID_RE[self.algorithm].fullmatch(oid), "invalid-git-oid")
        if oid not in self.cache:
            try:
                actual, raw = self.reader(oid, min(MAX_ASSET, self.remaining))
            except ValueError:
                raise Hold("unavailable-or-oversized-home-object") from None
            digest = hashlib.new(self.algorithm, f"{actual} {len(raw)}\0".encode() + raw).hexdigest()
            need(digest == oid, "damaged-home-object")
            self.remaining -= len(raw)
            self.cache[oid] = (actual, raw)
        actual, raw = self.cache[oid]
        need(actual == kind, "wrong-home-object-type")
        return raw

    def entries(self, tree):
        if tree not in self.trees:
            raw = self.object(tree, "tree")
            # Common Git transport validation checks path safety, types and truncation.
            children = portable.children("tree", raw, self.algorithm)
            at = 0
            items = {}
            size = 20 if self.algorithm == "sha1" else 32
            for oid, kind in children:
                end = raw.index(b"\0", at)
                mode, name = raw[at:end].split(b" ", 1)
                items[name] = (kind, oid, mode)
                at = end + 1 + size
            self.trees[tree] = items
        return self.trees[tree]

    def locate(self, path, expected_oid=None):
        need(isinstance(path, str) and len(path) <= 256, "invalid-home-path")
        parts = path.split("/")
        need(len(parts) <= 16 and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", p) for p in parts),
             "invalid-home-path")
        tree = self.root
        for i, part in enumerate(parts):
            entry = self.entries(tree).get(part.encode("ascii"))
            need(entry is not None, "missing-home-path")
            kind, oid, mode = entry
            if i == len(parts) - 1:
                need(kind == "blob" and mode in (b"100644", b"100755"), "home-path-is-not-a-file")
                need(expected_oid is None or oid == expected_oid, "stale-home-content")
                return oid
            need(kind == "tree", "home-path-is-not-a-directory")
            tree = oid

    def json(self, path, oid=None):
        return portable.decode(self.object(self.locate(path, oid), "blob"))


def inspect_home(tree):
    root = tree.json("home.json")
    need(isinstance(root, dict) and set(root) == {"format", "contour", "definition", "assets"} and
         root["format"] == "sobol.home.v1" and root["contour"] in CONTOURS, "invalid-home-manifest")
    d = root["definition"]
    need(isinstance(d, dict) and set(d) == {"id", "oid"} and ident(d["id"]), "invalid-definition-pin")
    need(isinstance(d["oid"], str) and portable.OID_RE[tree.algorithm].fullmatch(d["oid"]), "invalid-definition-pin")
    definition = tree.json("definition.json", d["oid"])
    need(isinstance(definition, dict) and set(definition) == {"format", "id", "capabilities"} and
         definition["format"] == "sobol.definition.v1" and definition["id"] == d["id"],
         "wrong-definition-version")
    required_capabilities = tags(definition["capabilities"])
    assets = root["assets"]
    need(isinstance(assets, list) and len(assets) <= 256, "invalid-asset-index")
    used_ids, used_paths = set(), {"home.json", "definition.json"}
    for asset in assets:
        need(isinstance(asset, dict) and set(asset) ==
             {"id", "kind", "path", "oid", "state", "mustInclude", "tags", "contour", "decision"},
             "invalid-asset-record")
        name = ident(asset["id"])
        need(isinstance(asset["path"], str) and isinstance(asset["oid"], str)
             and portable.OID_RE[tree.algorithm].fullmatch(asset["oid"]), "invalid-material-pin")
        need(name not in used_ids and asset["kind"] in MATERIALS and asset["path"] not in used_paths,
             "duplicate-or-unsupported-asset")
        used_ids.add(name)
        used_paths.add(asset["path"])
        need(isinstance(asset["mustInclude"], bool) and asset["contour"] in CONTOURS and
             asset["state"] in {"accepted", "historical", "withdrawn"}, "invalid-asset-state")
        need(asset["path"].startswith("materials/"), "invalid-material-path")
        tags(asset["tags"])
        tree.locate(asset["path"], asset["oid"])
        decision = asset["decision"]
        need(isinstance(decision, dict) and set(decision) == {"path", "oid"}
             and isinstance(decision["path"], str) and decision["path"].startswith("decisions/")
             and isinstance(decision["oid"], str) and portable.OID_RE[tree.algorithm].fullmatch(decision["oid"]),
             "invalid-home-provenance")
        record = tree.json(decision["path"], decision["oid"])
        need(isinstance(record, dict) and set(record) == {"format", "asset", "oid", "state", "source"} and
             record["format"] == "sobol.home-decision.v1" and record["asset"] == name and
             record["oid"] == asset["oid"] and record["state"] == asset["state"] and ident(record["source"]),
             "home-provenance-mismatch")
        if asset["mustInclude"]:
            need(asset["state"] == "accepted", "required-asset-unaccepted")
        asset["source"] = record["source"]
    return root, required_capabilities


def graph(view, key):
    need(isinstance(view, dict) and type(view.get("at")) is int and isinstance(view.get("entities"), list),
         "invalid-native-view")
    entities = {e["key"]: e for e in view["entities"]}
    need(len(entities) == len(view["entities"]), "ambiguous-native-instance")
    owner = entities.get(key)
    need(owner and owner["kind"] == "matryoshka" and owner.get("origin") and owner.get("id"),
         "matryoshka-unavailable")
    return owner, entities


def own_obligations(entities, owner, order_key=None):
    # A native execution may receive the assigned order and independently open
    # owner duties. Another order's work remains outside this delivery.
    def relevant(e):
        if order_key is None:
            return True
        if e["kind"] == "order":
            return e["key"] == order_key
        node = entities.get(e.get("parent"))
        trail = set()
        while node and node["kind"] not in ("order", "matryoshka"):
            need(node["key"] not in trail, "invalid-native-hierarchy")
            trail.add(node["key"])
            node = entities.get(node.get("parent"))
        return node is not None and node["key"] in (order_key, owner["key"])

    children = defaultdict(list)
    for e in entities.values():
        children[e.get("parent")].append(e)
    seen = set()
    obligations = []
    pending = [owner]
    while pending:
        e = pending.pop()
        need(e["key"] not in seen, "invalid-native-hierarchy")
        seen.add(e["key"])
        if e["kind"] in ("order", "obligation") and relevant(e) and e.get("state") not in ("accepted", "completed", "cancelled"):
            obligations.append({"key": e["key"], "id": e["id"], "origin": e["origin"], "state": e.get("state")})
        pending.extend(x for x in children[e["key"]] if x["kind"] != "matryoshka")
    return sorted(obligations, key=lambda e: e["key"])


def resolve(view, key, repo, policy, topics, *, model=None, expected_home=None, limit=8, order_key=None):
    owner, entities = graph(view, key)
    homes = [r["oid"] for r in owner["refs"] if r["kind"] == "home"]
    need(len(homes) == 1, "missing-or-ambiguous-home")
    home = homes[0]
    need(expected_home is None or expected_home == home, "stale-home-pin")
    need(type(limit) is int and 1 <= limit <= 16, "unsupported-selection-limit")
    query = tags(topics)
    choosing_model = model is not None
    current, parents = owner, set()
    while model is None:
        need(current["key"] not in parents, "invalid-native-hierarchy")
        parents.add(current["key"])
        if current.get("model"):
            model = current["model"]
        else:
            current = entities.get(current.get("parent"))
            need(current is not None, "no-effective-model")
    route = ident(model)
    need(isinstance(policy, dict) and set(policy) == {"format", "routes"} and
         policy["format"] == "sobol.home-policy.v1" and isinstance(policy["routes"], dict),
         "invalid-route-policy")
    profile = policy["routes"].get(route)
    need(isinstance(profile, dict) and set(profile) == {"location", "contours", "capabilities", "maxBytes"} and
         profile["location"] in ("local", "cloud"), "model-route-unavailable")
    contours, capabilities, budget = tags(profile["contours"]), tags(profile["capabilities"]), profile["maxBytes"]
    need(contours <= CONTOURS and type(budget) is int and 512 <= budget <= 65536, "invalid-route-policy")
    with repo.reader() as read:
        tree = HomeTree(repo, read, home)
        manifest, required = inspect_home(tree)
        need(required <= capabilities, "route-missing-capability")
        need(manifest["contour"] in contours, "data-contour-denied")
        if choosing_model:
            need(all(a["contour"] in contours for a in manifest["assets"] if a["state"] == "accepted"),
                 "data-contour-denied")
        obligations = own_obligations(entities, owner, order_key)
        result = {"format": "sobol.home-context.v1", "branch": view["branch"], "revision": view["at"],
                  "instance": owner["id"], "origin": owner["origin"], "home": home,
                  "definition": manifest["definition"], "model": route, "location": profile["location"],
                  "policySha256": portable.sha(portable.canonical(policy)),
                  "obligations": obligations[:8], "totalObligations": len(obligations),
                  "obligationsSha256": portable.sha(portable.canonical(obligations)), "materials": []}
        need(len(portable.canonical(result)) <= budget, "identity-exceeds-context-budget")
        candidates = [(asset, len(query & set(asset["tags"]))) for asset in manifest["assets"]
                      if asset["state"] == "accepted"]
        selected = sorted(((a, score) for a, score in candidates if a["mustInclude"] or score),
                          key=lambda x: (not x[0]["mustInclude"], -x[1], x[0]["id"]))
        for a, _ in selected:
            need(a["contour"] in contours, "data-contour-denied")
            if len(result["materials"]) == limit:
                need(not a["mustInclude"], "required-material-exceeds-selection-limit")
                continue
            body = tree.object(a["oid"], "blob")
            need(not body.startswith(b"version https://git-lfs.github.com/spec/v1") and b"\0" not in body,
                 "unavailable-text-material")
            entry = {"id": a["id"], "kind": a["kind"], "oid": a["oid"], "decision": a["decision"]["oid"],
                     "source": a["source"], "use": "reviewed-instruction" if a["kind"] == "instruction" else "reference",
                     "text": body.decode("utf-8")}
            result["materials"].append(entry)
            if len(portable.canonical(result)) > budget:
                result["materials"].pop()
                need(not a["mustInclude"], "required-material-exceeds-context-budget")
        return result


def switch_request(view, key, model, request_id):
    e, _ = graph(view, key)
    item = {k: e[k] for k in NATIVE_FIELDS if k in e}
    # Public views expand native link identifiers. Preserve only original references.
    item["links"] = [{"rel": l["rel"], "to": l["to"], **({"external": l["source"]} if l.get("external") else {})}
                     for l in e["links"]]
    item["model"] = model
    return {"op": "put", "branch": view["branch"], "expected": view["at"], "request": request_id, "entity": item}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["resolve", "switch"])
    parser.add_argument("branch")
    parser.add_argument("instance", help="origin key in the selected branch")
    parser.add_argument("git_repo")
    parser.add_argument("route_policy", help="operator-owned policy outside the home and producer workspace")
    parser.add_argument("--topic", action="append", default=[])
    parser.add_argument("--home", help="expected immutable home tree, rejects stale selections")
    parser.add_argument("--limit", type=int, default=8)
    parser.add_argument("--model", help="proposed route, required for switch")
    parser.add_argument("--at", type=int, help="expected native revision, required for switch and retries")
    parser.add_argument("--request", help="stable native request ID, required for switch")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--server", help="T3 numeric loopback origin")
    mode.add_argument("--t3", help="locked T3 checkout for offline qualification")
    parser.add_argument("--database", help="offline fixture DB")
    parser.add_argument("--token-fd", type=int)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    try:
        if args.action == "switch":
            need(args.model and args.at is not None and args.request, "switch-requires-route-revision-request")
        else:
            need(not args.model and not args.request, "resolve-uses-effective-native-route")
        policy = portable.decode(portable.limited(args.route_policy, MAX_MANIFEST))
        selector = {"op": "view", "branch": args.branch}
        if args.at is not None:
            selector["at"] = args.at
        # A live switch makes two calls with one operator-provided descriptor.
        bearer = portable.read_token(args.token_fd) if args.server else None
        def rpc(command):
            return portable.native(args, command, bearer=bearer)
        view = rpc(selector)
        context = resolve(view, args.instance, portable.Git(args.git_repo), policy, args.topic,
                          model=args.model, expected_home=args.home, limit=args.limit)
        if args.action == "switch":
            receipt = rpc(switch_request(view, args.instance, args.model, args.request))
            # Output describes the exact preflight plus the authoritative native receipt.
            output = {"status": "switched", "preflight": context, "native": receipt}
        else:
            output = {"status": "ready", "context": context}
    except (ValueError, TypeError, OSError, KeyError, RuntimeError, portable.http.client.HTTPException,
            portable.subprocess.SubprocessError) as error:
        # CI/owner receives a typed hold. Source data and proposed context are never output on denial.
        reason = str(error) if isinstance(error, Hold) else "unavailable-or-invalid-native-home"
        print(json.dumps({"status": "hold", "reason": reason}))
        return 2
    print(json.dumps(output, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
