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


def mutation(operation, request, response, actor, channel, statuses=("succeeded",)):
    intent = {"schemaVersion":response["schemaVersion"], "operation":operation, **request}
    audit, ref = response["audit"], response["resultRef"]
    require(response["status"] in statuses and response["error"] is None and response["requestId"]
            == request["requestId"] == audit["causationRequestId"] and response["intentDigest"] == "sha256:"+sha(canonical(intent))
            and audit["operation"] == operation and audit["expected"] == request["expected"]
            and (audit["actorRef"],audit["channel"]) == (actor,channel) and response["commitSeq"] == ref["commitSeq"]
            and response["branchRevision"] == ref["branchRevision"], "unbound native command or publication: " + operation)
    return ref


def budget_at(pages, scope, cut):
    groups, revision = collection(pages, "resources.get", scope, cut, {}, "groups")
    require(len(groups) == 1 and groups[0]["subjectId"] == scope["rootId"]
            and groups[0]["metrics"]["measuredThroughCommitSeq"] == cut["commitSeq"], "budget belongs to another cut or order")
    limit = groups[0]["limit"]
    require(limit["money"]["currency"] == "XTS" and type(limit["money"]["minorUnits"]) is int
            and type(limit["tokens"]) is int and limit["wallTimeMs"] is None, "unknown or widened resource bound")
    return limit, revision


def amount(units):
    return {"money":{"currency":"XTS", "minorUnits":units}, "tokens":units, "wallTimeMs":None}


def delegation_commit(receipt, scope, aliases, criteria, principal):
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
    parent_scope, child_scope = {**scope,"rootId":parent_id}, {**scope,"rootId":child_id}
    issued = receipt["funding"]
    request, approval = issued["request"], issued["response"]
    require(issued["operation"] == "budget.allocate" and request["scope"] == request["args"]["sourceScope"] == scope
            and request["args"]["targetScope"] == parent_scope and request["args"]["amount"] == amount(40000),
            "parent allocation was earned by another scope or for another amount")
    allocation = mutation("budget.allocate", request, approval, "installation-owner", "office")
    require(allocation["kind"] == "budget" and allocation["scope"] == parent_scope
            and approval["commitSeq"] < receipt["delegation"]["commitSeq"], "parent funding was not committed before delegation")
    before_cut = {**cut,"commitSeq":approval["commitSeq"]}
    before, _ = budget_at(receipt["fundedParentWalletPages"], parent_scope, before_cut)
    retained, parent_rev = budget_at(receipt["parentWalletPages"], parent_scope, cut)
    transferred, child_rev = budget_at(receipt["childWalletPages"], child_scope, cut)
    require(before == amount(40000) and retained == transferred == amount(20000) and parent_rev == child_rev
            and retained["money"]["minorUnits"] == receipt["parentMoneyLimit"]
            and transferred["money"]["minorUnits"] == receipt["childMoneyLimit"],
            "parent and child limits did not conserve the actual funded money and tokens")

    command, result = receipt["delegationRequest"], receipt["delegation"]
    args = command["args"]
    require(command["scope"] == parent_scope and args["assigneeId"] == aliases["builder"]
            and args["parentWorkOrderId"] == parent_id and args["criteriaRef"] == criteria
            and args["bounds"]["targetScope"] == {**scope,"rootId":aliases["builder"]}
            and sorted(args["bounds"]["allowedActionClasses"]) == ["produce","read"] and args["bounds"]["budget"] == transferred,
            "typed child command is not bound to the original keeper, scope, rights, criteria and transfer")
    native = mutation("workOrder.delegate", command, result, principal, "mcp")
    require(native["scope"] == parent_scope and native["kind"] == "workOrder" and native["id"] == child_id, "native issued child was reassigned")
    return command, result


def delegation(receipt, scope, aliases, criteria, routes):
    binding = receipt["keeperBinding"]
    command, result = delegation_commit(receipt, scope, aliases, criteria, "native:"+binding["threadId"])
    parent_id, parent_scope = aliases["keeperOrder"], command["scope"]
    managed_calls("workOrder.delegate", command, result, binding, receipt["settlement"], receipt["calls"], routes, parent_id, 2)
    temporary_authority(command, result, receipt["calls"], receipt["grants"], "sobol:work:delegate")


def check_guard(call, scope, command, result):
    expected = command["expected"]
    require(set(expected) == {"branchRevision", "policyRevision", "activationGeneration"}
            and all(type(value) is int and value >= 0 for value in expected.values())
            and all(scope[k] == command["scope"][k] for k in ("organizationId", "branchId"))
            and call.get("guardScope") == scope and call.get("expected") == expected == result["audit"]["expected"],
            "the conditional Office command lacks its scoped live revision")


def temporary_authority(command, result, calls, grants, permission):
    """The keeper reads one live cut. The sealed finalizer stays write-only. Neither replay refreshes it."""
    first, replay = calls
    scope = command["scope"]
    rights = [permission]
    if permission != "sobol:acceptance:record":
        check_guard(first, scope, command, result)
        rights.append("sobol:read")
    else:
        require("guardScope" not in first and "expected" not in first, "unexpected finalizer read")
    require("guardScope" not in replay and "expected" not in replay, "replay requested a fresh read")
    require([g["operation"] for g in grants] == ["control.grant", "control.revoke"]
            and all(type(row["commitSeq"]) is int for row in [*grants, result])
            and 0 < grants[0]["commitSeq"] < result["commitSeq"] < grants[1]["commitSeq"]
            and all(g["permissions"] == sorted(rights) and g["scope"] == scope for g in grants),
            "the native operation used a different or persistent grant")


def managed_calls(name, command, result, binding, settlement, calls, routes, order, count):
    require(binding["originId"] == order and all(settlement[k] == binding[k] for k in
            ("nativeSessionId","providerSessionId","attemptId","runId")), "native caller changed before its settlement")
    require(len(calls) == count and len({c["toolCallId"] for c in calls}) == len({c["physicalRequestSha256"] for c in calls}) == count
            and all(c["toolCallId"] and c["operation"] == name and c["discardedAtModel"] is False
                    and c["inputSha256"] == sha(canonical(command)) and c["resultSha256"] == sha(canonical(result)) for c in calls),
            "missing the original scoped command or publication on the receiving model calls")
    for call in calls:
        matched = [r for r in routes if r["body_digest"] == call["physicalRequestSha256"]]
        require(len(matched) == 1 and matched[0]["work_order_id"] == order and matched[0]["session_id"] == binding["nativeSessionId"]
                and matched[0]["turn_attempt"] == binding["attemptId"], "tool reply is not on its own native provider route")
