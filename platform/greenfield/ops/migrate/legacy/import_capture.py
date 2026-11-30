#!/usr/bin/env python3
"""Import a closed synthetic legacy capture into a native, inactive T3 rehearsal branch."""
import argparse
import copy
import fcntl
from collections import Counter
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stage_inventory import canonical, ident, private_dir, put, require, sha, unique_fields

FORMAT = "sobol.legacy-synthetic-capture.v1"
CODEC = "sobol.e1.legacy-import.v1"
SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")
MAX = 16 << 20


def read(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        require(stat.S_ISREG(os.fstat(fd).st_mode), "capture contains non-regular file")
        data = f.read(limit + 1)
    require(len(data) <= limit, "capture file exceeds size limit")
    return data


def load(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)


def safe(v):
    require(isinstance(v, str) and SAFE.fullmatch(v), "unsupported capture identifier")
    return v


def snapshot(root):
    require(root.is_dir() and not root.is_symlink(), "expected a closed capture directory")
    files, dirs, total = {}, 0, 0
    for folder, names, filenames in os.walk(root, followlinks=False, onerror=lambda e: (_ for _ in ()).throw(e)):
        dirs += 1
        require(dirs <= 4096, "too many capture directories")
        names.sort()
        for name in names:
            require(not (Path(folder) / name).is_symlink(), "linked capture directory")
        for name in sorted(filenames):
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            require(len(relative.encode()) <= 1024 and len(files) < 4096, "capture scope limit")
            raw = read(path, min(1 << 20, MAX - total))
            files[relative] = raw
            total += len(raw)
    require("capture.json" in files, "missing closed synthetic capture descriptor")
    desc = load(files.pop("capture.json"))
    require(desc.get("format") == FORMAT and desc.get("synthetic") is True and
            set(desc) == {"format", "synthetic", "dataset", "files"}, "unsupported capture descriptor")
    dataset = str(uuid.UUID(desc["dataset"]))
    require(desc["files"] == {p: sha(v) for p, v in files.items()}, "closed capture does not match file manifest")
    return dataset, sha(canonical(desc)), files


class Store:
    def __init__(self, location):
        private_dir(location)
        self.git_dir = location / "legacy-assets.git"
        private_dir(self.git_dir)
        self.git("init", "--bare", "--quiet", "--template=")
        self.receipts = location / "legacy-operations"
        private_dir(self.receipts)

    def git(self, *args, data=None):
        env = {"PATH": os.defpath, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_ALLOW_PROTOCOL": "", "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1"}
        return subprocess.check_output(["git", "--git-dir", self.git_dir, "-c", "core.hooksPath=/dev/null",
                                       *args], input=data, stderr=subprocess.PIPE, env=env)

    def blob(self, raw):
        return self.git("hash-object", "-w", "--stdin", data=raw).decode().strip()

    def pin(self, roots):
        # Comparing exact refs first also avoids silently repairing tampered active pins.
        for oid in sorted(set(roots)):
            ref = "refs/sobol/legacy-assets/" + oid
            if self.git("for-each-ref", "--format=%(objectname)", ref).decode().strip() == oid:
                continue
            self.git("update-ref", ref, oid, "0"*len(oid))


def native(cli, db, command):
    p = subprocess.run([os.environ.get("SOBOL_TEST_NODE", "node"), "--disable-warning=ExperimentalWarning",
                        cli, db], input=canonical(command), capture_output=True)
    require(p.returncode == 0, "native rehearsal rejected " + command["op"])
    return load(p.stdout)


def capture_graph(dataset, files, store):
    nodes, parents, issues, roots = {}, {}, set(), set()
    def key(role, identity):
        return "l." + ident(CODEC + "/" + role, dataset, identity)[:38]
    def add(role, identity, kind, state, oid, parent=None, links=None, text=None):
        gid = key(role, identity)
        require(gid not in nodes, "duplicate global source identity")
        node = {"key": gid, "kind": kind, "parent": parent, "links": links or [], "state": state,
                "refs": [{"kind": "legacy-source", "oid": oid}]}
        if text is not None:
            node["text"] = text
        nodes[gid] = node
        roots.add(oid)
        return gid

    known, homes = set(), {}
    passports = {}
    for path, raw in sorted(files.items()):
        if not re.fullmatch(r"matryoshkas/(?:[A-Za-z0-9_.-]+/)+MATRYOSHKA\.yaml", path):
            continue
        # JSON objects are a strict valid YAML subset. Unrecognized dialects retain raw bytes below.
        try:
            doc = load(raw)
            require(isinstance(doc, dict) and set(doc) <= {"id","parent","status","default_model","name"}
                    and "id" in doc, "unsupported passport")
            sid = safe(doc["id"])
            parent = safe(doc["parent"]) if doc.get("parent") is not None else None
            require(all(isinstance(doc[k], str) and len(doc[k]) <= 256 for k in doc.keys()-{"id","parent"}),
                    "invalid passport metadata")
        except (ValueError, TypeError, KeyError):
            continue
        require(sid not in passports, "duplicate source passport id")
        oid = store.blob(raw)
        seat = add("passport", sid, "matryoshka", "legacy-observed", oid)
        passports[sid] = seat
        parents[seat] = parent
        homes[path.rsplit("/", 1)[0]] = seat
        known.add(path)
    for gid, parent in parents.items():
        if parent in passports:
            nodes[gid]["parent"] = passports[parent]
        elif parent is not None:
            issues.add("missing_passport_parent")
            nodes[gid]["links"].append({"rel": "unresolved-parent", "to": key("passport", parent), "external": "legacy"})

    def seat_of(v):
        sid = safe(v)
        if sid not in passports:
            issues.add("missing_passport")
        return passports.get(sid)

    def unknown(identity, raw):
        issues.add("unclassified_capture_record")
        return add("quarantine", identity, "artifact", "legacy-quarantined", store.blob(raw))

    for path, raw in sorted(files.items()):
        if path in known:
            continue
        matches = [d for d in homes if path.startswith(d + "/")]
        home = max(matches, key=len) if matches else None
        relative = path[len(home)+1:] if home else ""
        if home and (relative in {"CONTRACT.md", "WORKLOG.md", "tools/PROVENANCE.md"} or
                     re.fullmatch(r"(?:memory|skills)/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.md", relative)):
            kind = ("instruction" if relative == "CONTRACT.md" else
                    "skill" if relative.startswith("skills/") else "knowledge")
            add("home-file", path, kind, "legacy-reference", store.blob(raw), parent=homes[home])
            continue
        if path == "tracker/EXPORT.json" or path in {"runtime/models.json", "runtime/mcp.json"}:
            try:
                doc = load(raw)
            except (ValueError, TypeError):
                unknown(path, raw)
                continue
            if path == "tracker/EXPORT.json" and isinstance(doc, dict) and set(doc) == {
                    "format", "full_export_verified", "tasks", "messages"} and doc["format"] == "sobol.legacy-tracker.v1" and (
                    type(doc["full_export_verified"]) is bool and isinstance(doc["tasks"], list)
                    and isinstance(doc["messages"], list)):
                add("archive", path, "artifact", "legacy-preserved", store.blob(raw))
                if not doc["full_export_verified"]:
                    issues.add("incomplete_tracker_export")
                for role, records in (("task", doc["tasks"]), ("message", doc["messages"])):
                    for pos, item in enumerate(records):
                        data = canonical(item)
                        fields = ({"id", "owner", "status", "title"} if role == "task" else
                                  {"id", "from", "to", "task", "text"})
                        if not isinstance(item, dict) or set(item) != fields:
                            unknown(f"{path}#{role}/{pos}/{sha(data)}", data)
                            continue
                        try:
                            sid = safe(item["id"])
                            p = seat_of(item["owner"] if role == "task" else item["from"])
                            if role == "task":
                                state = item["status"]
                                require(state in ("open", "in_progress", "done", "cancelled"), "unsupported status")
                                require(isinstance(item["title"], str), "invalid title")
                                # Legacy active work is an obligation. It cannot bind native execution.
                                node_state = "legacy-" + state.replace("_", "-")
                                add("task", sid, "obligation", node_state, store.blob(data), parent=p)
                            else:
                                require(isinstance(item["text"], str), "invalid message")
                                recipient, duty = safe(item["to"]), safe(item["task"])
                                links = [{"rel":"recipient", "to":key("passport", recipient)},
                                         {"rel":"about-task", "to":key("task", duty)}]
                                add("message", sid, "message", "legacy-observed", store.blob(data), parent=p, links=links)
                        except (ValueError, TypeError, KeyError) as exc:
                            if str(exc) == "duplicate global source identity":
                                raise
                            unknown(f"{path}#{role}/{pos}/{sha(data)}", data)
                continue
            config_format = {"runtime/models.json": "sobol.legacy-models.v1",
                             "runtime/mcp.json": "sobol.legacy-mcp.v1"}.get(path)
            if config_format and isinstance(doc, dict) and doc.get("format") == config_format and set(doc) == {"format","entries"} and isinstance(doc["entries"], list):
                add("archive", path, "artifact", "legacy-preserved", store.blob(raw))
                for pos, item in enumerate(doc["entries"]):
                    if not isinstance(item, dict) or set(item) != {"id","transport","capabilities"}:
                        unknown(f"{path}#{pos}/{sha(canonical(item))}", canonical(item))
                        continue
                    try:
                        sid, typ = safe(item["id"]), safe(item["transport"])
                        caps = item["capabilities"]
                        require(isinstance(caps, list) and len(caps) <= 32 and all(safe(c) for c in caps), "invalid capability list")
                    except (ValueError, TypeError, KeyError):
                        unknown(f"{path}#{pos}/{sha(canonical(item))}", canonical(item))
                        continue
                    add("config:" + config_format, sid, "knowledge", "legacy-disabled",
                        store.blob(canonical(item)), text=canonical({"metadataType": config_format, "transport": typ,
                                                                    "capabilities": sorted(set(caps))}).decode().strip())
                continue
        unknown(path, raw)
    for node in nodes.values():
        for link in node["links"]:
            if link["to"] not in nodes and not link.get("external"):
                link["external"] = "legacy"
                issues.add("unresolved_legacy_dependency")
    return nodes, roots, sorted(issues)


def ordered(nodes):
    pending = dict(nodes)
    done = set()
    while pending:
        batch = [k for k, v in pending.items() if v["parent"] is None or v["parent"] in done]
        require(batch, "cyclic legacy home hierarchy")
        for k in sorted(batch):
            yield pending.pop(k)
            done.add(k)


def equal(old, item):
    if not old:
        return False
    links = [{"rel": link["rel"], "to": link["to"],
              **({"external": link["source"]} if link.get("external") else {})}
             for link in old["links"]]
    return all((links if k == "links" else old.get(k)) == v for k, v in item.items())


def run(root, location, db, cli, branch, operation, *, fault=None):
    require(safe(branch).startswith("e1-"), "only isolated e1- branch supported")
    require(not location.resolve().is_relative_to(root.resolve()), "stage must be outside the closed source")
    require(not db.resolve().is_relative_to(root.resolve()), "target must be outside the closed source")
    operation = str(uuid.UUID(operation))
    dataset, manifest, files = snapshot(root)
    store = Store(location)
    with (store.receipts / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return _apply(dataset, manifest, files, store, db, cli, branch, operation, fault)


def _apply(dataset, manifest, files, store, db, cli, branch, operation, fault):
    intent = {"format": CODEC, "dataset": dataset, "manifest": manifest, "branch": branch, "operation": operation}
    running = store.receipts / (operation + ".intent")
    for pending in store.receipts.glob("*.intent"):
        other = load(read(pending, 8192))
        require(other["branch"] != branch or other["operation"] == operation or
                (store.receipts / other["operation"]).is_file(), "complete interrupted operation first")
    put(store.receipts, running.name, canonical(intent))
    nodes, roots, issues = capture_graph(dataset, files, store)
    plan = list(ordered(nodes))
    store.pin(roots)
    marker = "l." + ident(CODEC + "/capture-lineage", dataset)[:38]
    require(marker not in nodes, "source identity conflict")
    op_path = store.receipts / operation
    if op_path.exists():
        previous = load(read(op_path, 1<<20))
        require((previous["dataset"], previous["manifest"], previous["branch"], previous["operation"])
                == (dataset, manifest, branch, operation), "operation ID reused with different capture")
        # A retry never rewinds a newer import on a branch. Check completed operation against its old revision.
        view = native(cli, db, {"op": "view", "branch": branch, "at": previous["at"]})
        require(previous["at"] == view["at"] and
                view["namespace"] == previous["namespace"] and
                sha(canonical(view["entities"])) == previous["targetDigest"] and
                all(e["key"].startswith("l.") for e in view["entities"]) and
                previous["sourceFiles"] == len(files) and previous["targetEntities"] == len(view["entities"]) and
                previous["kinds"] == dict(Counter(e["kind"] for e in view["entities"])) and
                previous["productionActivated"] is False and previous["format"] == CODEC and
                set(previous["unresolved"]) in (set(issues), set(issues) | {"previous_source_record_preserved"}),
                "previous native receipt disagrees")
        for entry in view["entities"]:
            for ref in entry["refs"]:
                oid = ref["oid"]
                require(store.git("cat-file", "-t", oid).strip() == b"blob" and
                        store.git("for-each-ref", "--format=%(objectname)", "refs/sobol/legacy-assets/"+oid).strip().decode()==oid,
                        "historical operation lost protected source evidence")
        return previous
    native(cli, db, {"op": "init", "branch": branch})
    v = native(cli, db, {"op":"view", "branch":branch})
    previous = {e["key"]: e for e in v["entities"]}
    for k,e in previous.items():
        require(e["kind"] in {"artifact","knowledge","skill","instruction","matryoshka","obligation","message"}
                and e.get("state","").startswith("legacy-") and k.startswith("l."), "target is outside the rehearsal scope")
    if previous:
        require(marker in previous, "different capture lineage")
    for old in previous.values():
        for ref in old["refs"]:
            oid = ref["oid"]
            require(ref["kind"] == "legacy-source" and re.fullmatch("(?:[a-f0-9]{40}|[a-f0-9]{64})",oid),
                    "unqualified existing source reference")
            require(store.git("cat-file", "-t", oid).strip() == b"blob" and
                    store.git("for-each-ref", "--format=%(objectname)", "refs/sobol/legacy-assets/"+oid).strip().decode()==oid,
                    "missing protected prior source version")

    state = {"key":marker, "kind":"knowledge", "parent":None, "links":[], "state":"legacy-manifest",
             "refs":[{"kind":"legacy-source", "oid":store.blob(canonical({"dataset":dataset,"format":FORMAT}))}]}
    store.pin([state["refs"][0]["oid"]])
    at = v["at"]
    changed = 0
    seen = {marker}
    for item in [state] + plan:
        ent = copy.deepcopy(item)
        seen.add(ent["key"])
        old = previous.get(ent["key"])
        if old:
            refs = {x["oid"] for x in old["refs"]} | {x["oid"] for x in ent["refs"]}
            ent["refs"] = [{"kind":"legacy-source","oid":o} for o in sorted(refs)]
            if old["kind"] == "message" and not equal(old, ent):
                # Messages are append-only. Retain a correction with its own source version.
                base_key = ent["key"]
                ent = dict(ent, key="l." + ident(CODEC+"/message-correction", dataset, base_key, sorted(refs))[:38],
                           links=[*ent["links"], {"rel":"corrects","to":base_key}])
                old = previous.get(ent["key"])
        seen.add(ent["key"])
        if equal(old, ent):
            continue
        request = ident(CODEC+"/native-put", operation, branch, at, ent)
        response = native(cli, db, {"op":"put","branch":branch,"expected":at,"request":request,"entity":ent})
        at = response["at"]
        changed += 1
        if fault:
            fault(changed)
    final = native(cli, db, {"op":"view", "branch":branch})
    require(final["at"] == at and final["namespace"] == v["namespace"], "native revision moved during import")
    missing = sorted(set(previous) - seen)
    if missing:
        issues = sorted(set(issues) | {"previous_source_record_preserved"})
    receipt = {"format":CODEC, "dataset":dataset, "manifest":manifest, "operation":operation,
               "branch":branch, "namespace":v["namespace"], "at":at,
               "targetDigest":sha(canonical(final["entities"])), "sourceFiles":len(files),
               "targetEntities":len(final["entities"]), "unresolved":issues, "productionActivated":False,
               "kinds":dict(sorted(Counter(e["kind"] for e in final["entities"]).items()))}
    put(store.receipts, operation, canonical(receipt))
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("private_stage", type=Path)
    parser.add_argument("fixture_database", type=Path)
    parser.add_argument("org_cli", type=Path)
    parser.add_argument("--branch", required=True)
    parser.add_argument("--operation", required=True)
    opts = parser.parse_args()
    try:
        result = run(opts.capture, opts.private_stage, opts.fixture_database, opts.org_cli,
                     opts.branch, opts.operation)
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(2, "incomplete inactive import: " + str(error) + "\n")
    print(json.dumps(result, indent=2))
