"""Verify the frozen topology and delegation using independently retained fixed native pages."""
from repair_parity_bytes import canonical, parse, require, sha


def collection(pages, operation, scope, cut, args, field):
    require(pages, "missing fixed pages for " + operation)
    rows, visited, cursor, revision = [], set(), None, None
    for index, page in enumerate(pages):
        request, response = page["request"], page["response"]
        item, meta = response["data"][field], response["page"]
        require(page["operation"] == operation and request["scope"] == scope and request["readPoint"] == cut
                and request["args"] == args and request["page"].get("cursor") == cursor and cursor not in visited
                and type(request["page"]["limit"]) is int and 0 < request["page"]["limit"] <= 200
                and response["readPoint"]["branchId"] == cut["branchId"] and response["readPoint"]["commitSeq"] == cut["commitSeq"]
                and meta["returned"] == len(item) <= request["page"]["limit"]
                and meta["hasMore"] == (index + 1 < len(pages)), "invalid fixed page, continuation or cut for " + operation)
        if revision is None:
            revision = response["readPoint"]["branchRevision"]
        require(response["readPoint"]["branchRevision"] == revision, "fixed read changed native revision")
        visited.add(cursor)
        cursor = meta["nextCursor"]
        if meta["hasMore"]:
            require(isinstance(cursor, str) and cursor and item, "fixed response has no continuation")
        else:
            require(cursor is None, "terminal page issued an extra continuation")
        rows.extend(item)
    return rows, revision


def topology(fixture, scope, aliases, capture):
    nodes = fixture["organization"]["nodes"]
    edges = fixture["organization"]["dependencies"]
    require(set(aliases) == {n["alias"] for n in nodes} and len(set(aliases.values())) == len(nodes)
            and capture["members"] == len(nodes) and capture["dependencies"] == len(edges)
            and capture["fixtureDigest"] == sha(canonical(fixture)), "fixture topology identities or definition differ")
    cut = {"mode":"at", "branchId":scope["branchId"], "commitSeq":capture["commitSeq"]}
    groups = []
    revisions = set()
    for key, inactive in (("membersWithInactive",True),("membersWithoutInactive",False)):
        values, rev = collection(capture[key], "organization.get", scope, cut, {"includeInactive":inactive}, "entities")
        revisions.add(rev)
        require(all(p["response"]["data"]["organizationId"] == scope["organizationId"]
                    and p["response"]["data"]["advisorId"] == aliases["advisor"] for p in capture[key]),
                "fixed page moved to a different organization or advisor")
        rows = {v["id"]:v for v in values}
        require(len(rows) == len(values), "fixed topology duplicated an entity")
        groups.append(rows)
    all_members, active = groups
    dormant = {aliases[n["alias"]] for n in nodes if n["initialState"] == "inactive"}
    require(set(all_members) == set(aliases.values()) and
            active == {k:v for k,v in all_members.items() if k not in dormant}, "active membership changed a row or the dormant set")
    roles = {None:None, "keeper":"guardian", "advisor":"advisor", "executor":"worker", "researcher":"worker", "reviewer":"worker"}
    for node in nodes:
        row = all_members[aliases[node["alias"]]]
        require(row["parentId"] == aliases.get(node["parentAlias"]) and row["role"] == roles[node["role"]]
                and row["kind"] == ("organization" if node["kind"] == "module" else node["kind"])
                and row["originId"] == row["id"], "wrong origin, parent, role or kind at " + node["alias"])
    dependencies, revision = collection(capture["dependencyPages"], "dependencies.list", scope, cut, {}, "items")
    expect = {(aliases[e["from"]],aliases[e["to"]],e["type"]) for e in edges}
    require(revisions == {revision} and len(dependencies) == len(expect)
            and all(row["external"] is False and row["sourceBranchId"] is None for row in dependencies)
            and {(e["fromId"],e["toId"],e["relation"]) for e in dependencies} == expect,
            "fixed native dependencies differ from the three frozen edges")


def delegation(receipt, scope, aliases):
    parent_id, child_id = aliases["keeperOrder"], aliases["producerOrder"]
    parent, child = (receipt["delegationRows"][kind] for kind in ("parent","child"))
    require(parent_id != child_id and parent["work_order"] == parent_id and child["work_order"] == child_id
            and parent["parent_order"] is None and child["parent_order"] == parent_id
            and parent["state"] == child["state"] == "active" and parent["units"] == 24 and child["units"] == 12,
            "foreign, expired or widened native delegation")
    read_commands = [["shell","cat /state/sobol-feedback.json"],["shell","cat app.mjs"],["browser_screenshot","http://127.0.0.1:41073/"]]
    build_commands = [["shell", "mkdir -p results && cp app.mjs results/app.mjs"],
                      ["shell", "sed -i 's/) + 2;/) + 1;/' app.mjs && cp app.mjs results/app.mjs"]]
    actions = {sha(canonical(v)) for v in read_commands + build_commands}
    def actual_actions(row):
        actual = parse(row["actions"])
        require(isinstance(actual, list) and len(set(actual)) == len(actual), "duplicate or missing native tool action set")
        return set(actual)
    require(actual_actions(parent) == actions and actual_actions(child) == actions
            and (parent["expires_at"] is None or (isinstance(child["expires_at"],int) and child["expires_at"] <= parent["expires_at"])),
            "child lacks its required bound actions or exceeded the parent's authority")
    require(parse(parent["lineage"]) == [aliases["keeper_product"]] and parse(child["lineage"]) == {
        "keeper":aliases["keeper_product"], "module":aliases["product"], "owners":[aliases["builder"]]},
        "native grant belongs to another keeper, module or assignee")
    parent_view, child_view = receipt["parentEnvelope"], receipt["childEnvelope"]
    require(parent_view["branch"] == child_view["branch"] == scope["branchId"] and parent_view["units"] == parent["units"]
            and parent_view["activeEscrow"] == child_view["units"] == child["units"] == child_view["available"]
            and parent_view["spent"] + parent_view["available"] + parent_view["activeEscrow"] == parent["units"]
            and child_view["parentOrderId"] == parent_id and child_view["admissible"] is True,
            "published parent and child do not conserve the actual attempt escrow")
    cut = receipt["parentWalletPages"][0]["request"]["readPoint"]
    require(cut["mode"] == "at" and cut["branchId"] == scope["branchId"] and cut["commitSeq"] >= receipt["delegation"]["commitSeq"],
            "budget observations precede the issued delegation")
    for label, order in (("parent",parent_id),("child",child_id)):
        groups, _ = collection(receipt[label+"WalletPages"], "resources.get", {**scope,"rootId":order}, cut, {}, "groups")
        require(groups and all(g["limit"]["money"]["currency"] == "XTS" for g in groups)
                and sum(g["limit"]["money"]["minorUnits"] for g in groups) == receipt[label+"MoneyLimit"] == 20000,
                "the child transfer lost, duplicated or widened the fixed native XTS budget")
