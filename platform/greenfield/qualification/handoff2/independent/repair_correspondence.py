"""Construct the permitted per-installation identity bijection from actual births and operations."""
import base64
from collections import Counter
from repair_parity_bytes import canonical, parse, require, sha


class Correspondence:
    def __init__(self):
        self.by_value = {}
        self.by_role = {}

    def bind(self, actual, role):
        require(isinstance(actual, str) and actual and role, "missing correspondence")
        if role in self.by_role:
            require(self.by_role[role] == actual, "one role was reassigned to another original identity")
        self.by_role[role] = actual
        if actual not in self.by_value:
            self.by_value[actual] = role
        return self.by_value[actual]

    def normalize(self, value):
        if isinstance(value, dict):
            return {k:self.normalize(v) for k,v in value.items()}
        if isinstance(value, list):
            return [self.normalize(v) for v in value]
        if isinstance(value, str):
            return self.by_value.get(value, value)
        return value


def b64(value):
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


def register_people(c, awards, observations):
    for slot, award in awards.items():
        if slot not in ("rejection", "acceptance"):
            continue
        for person in ("producer", "reviewer"):
            for key, actual in sorted(award[person].items()):
                if key != "generation":
                    c.bind(actual, slot + "/" + person + "/" + key)
        c.bind(award["receipt"]["operationId"], slot + "/publication")
        c.bind(award["receipt"]["requestId"], slot + "/request")
        c.bind(award["receipt"]["resultRef"]["id"], slot + "/marker")
        c.bind(award["evidenceRef"]["id"], slot + "/native-event")
        finalizer = award["nativeFinalization"]
        c.bind(finalizer["workOrderId"], slot + "/finalizer")
        require(finalizer["receipt"] == award["receipt"] and finalizer["signedEvidenceRef"] == award["evidenceRef"] and
                finalizer["receipt"]["audit"]["actorRef"] == "native:" + finalizer["binding"]["threadId"],
                "independent decision was finalized by another actor")
    for s in ("S08", "S12", "S15", "S17"):
        event = observations[s]
        if "keeperWorkOrderId" in event:
            c.bind(event["keeperWorkOrderId"], s + "/keeper-task")


def register_entities(c, terminal, entities):
    births = terminal["nativeBirths"]
    require({e["id"] for e in entities} == {b["id"] for b in births} and len(births) == len(entities)
            and [b["revision"] for b in births] == sorted({b["revision"] for b in births}), "original birth sequence differs")
    index = {e["id"]:e for e in entities}
    sibling = Counter()
    for b in births:
        value = parse(b["body"])
        e = index[b["id"]]
        components = b["id"].split(".")
        require(len(components) == 3 and components[0] == "s5" and components[2] == b64(b["key"])
                and sha(b["body"].encode()) == b["bodySha256"] and value["key"] == b["key"] and
                value["kind"] == b["kind"] == e["kind"] and value["origin"] == b["originId"] == e["originId"]
                and b["originId"] == b["id"] and b["revision"] <= terminal["readPoint"]["branchRevision"],
                "first native put differs from entity origin")
        if value["parent"] is None:
            require(b["parentId"] is None, "unexpected parent at birth")
            parent = "root"
        else:
            require(b["parentId"] == ".".join(components[:2] + [b64(value["parent"])])
                    and b["parentId"] in c.by_value, "unobserved parent at birth")
            parent = c.by_value[b["parentId"]]
        channel = (parent, b["kind"])
        sibling[channel] += 1
        c.bind(b["id"], "birth/" + parent + "/" + b["kind"] + "/" + str(sibling[channel]))
    # Owner/signer aliases can be attached before first put. ID collisions are preserved in the returned relation.
    for b in births:
        entity = index[b["id"]]
        role = c.by_value[b["id"]]
        for key in ("runtimeId", "nativeSessionId"):
            if entity[key]:
                c.bind(entity[key], role + "/" + key)


def command_projection(c, ops):
    sequence = []
    counts = Counter()
    for op in ops:
        step, name = op["stepId"], op["operation"]
        counts[step, name] += 1
        role = step + "/" + name + "/" + str(counts[step,name])
        result = op["response"]
        if not result.get("requestId"):
            continue
        c.bind(result["requestId"], role + "/request")
        c.bind(result["operationId"], role + "/operation")
    writes = [op for op in ops if op["response"].get("requestId")]
    for op in writes:
        result, request = op["response"], op["request"]
        translated = c.normalize(dict(request))
        # Compare the actual revision expectations and result order. Unexpected
        # policy/branch observations remain visible rather than being discarded.
        typed = {"schemaVersion":result["schemaVersion"], "operation":op["operation"], **translated}
        sequence.append({"step":op["stepId"], "intent":typed, "intentSha256":sha(canonical(typed)),
                         "status":result["status"], "error":result["error"], "phase":result["phase"], "nextAction":result["nextAction"],
                         "revision":result["branchRevision"], "resultKind":result["resultRef"]["kind"],
                         "resultId":c.normalize(result["resultRef"]["id"])})
    return sequence


def effective_grant(observation, terminal):
    grants = terminal["effectiveGrants"]
    scope = {"organizationId":observation["aliases"]["organization"], "branchId":observation["aliases"]["branch"],
             "extent":"subtree", "rootId":None}
    require(set(grants) == {"api","mcp","office"}, "three final capability witnesses are required")
    projections = {}
    for channel, row in grants.items():
        require(row["request"] == {"scope":scope, "readPoint":{"mode":"live"}, "args":{}},
                "wrong effective capability request scope")
        data = row["response"]["data"]
        require(isinstance(data["availableOperations"],list) and data["availableOperations"] and
                isinstance(data["disabledOperations"],list) and isinstance(data["allowedModelIds"],list),
                "incomplete effective grant")
        projections[channel] = {"availableOperations":sorted(data["availableOperations"], key=canonical),
                                "disabledOperations":sorted(data["disabledOperations"], key=canonical),
                                "allowedModelIds":sorted(data["allowedModelIds"]), "nativeFork":data["nativeFork"],
                                "responseBudgetBytes":data["responseBudgetBytes"]}
    require(grants["office"] == terminal["office"]["capabilities"], "physical Office capability result was substituted")
    return projections[terminal["variant"]]


def creation_origin(aliases, terminal, creation):
    scope = creation["resultRef"]["scope"]
    roots = [node for node in terminal["nativeBirths"] if node["parentId"] is None]
    require(len(roots) == 1, "missing original root organization")
    root = roots[0]
    # Office scopes use the organization's logical key. Graph entities expose the
    # branch namespace and encoded key as their public ID. They are distinct.
    actual = parse(root["body"])
    require(root["kind"] == actual["kind"] == "organization" and actual["parent"] is None
            and root["key"] == actual["key"] == aliases["organization"] == scope["organizationId"] == creation["resultRef"]["id"]
            and root["id"] == root["originId"] == actual["origin"] == aliases["org"]
            and aliases["branch"] == scope["branchId"], "created scope and public root graph identity disagree")


def semantic(o, terminal, phases, ops, graph, grades, modeled):
    c = Correspondence()
    for alias, value in sorted(o["aliases"].items()):
        c.bind(value, "fixture/" + alias)
    creation_origin(o["aliases"], terminal, phases["S05"]["receipt"])
    register_people(c, o["awards"], phases)
    register_entities(c, terminal, graph)
    commands = command_projection(c, ops)
    role_relation = {k:c.normalize(v) for k,v in sorted(c.by_role.items())}
    org = dict(terminal["organization"])
    org["entities"] = sorted(c.normalize(graph), key=lambda e:e["id"])
    escrow = o["escrow"]
    require(escrow == phases["S08"] and escrow["childMoneyLimit"] == 20000 and escrow["parentEnvelope"]["units"] == 24
            and escrow["childEnvelope"]["units"] == escrow["childEnvelope"]["available"] == 12
            and escrow["workOrderId"] == o["aliases"]["producerOrder"] and escrow["parentOrderId"] == o["aliases"]["keeperOrder"],
            "keeper's immutable delegation, child or wallet changed")
    auth = o["effectiveOwnerGrant"]
    require(auth == phases["S02"]["capabilities"] and phases["S02"]["grantDigest"] == "sha256:" + sha(canonical(auth)),
            "authentication receipt changed")
    permissions = []
    for step in ("S08","S12","S14","S15","S17","S19"):
        event = phases[step]
        if step in ("S14", "S19"):
            finalizer = o["awards"]["rejection" if step == "S14" else "acceptance"]["nativeFinalization"]
            require(event["receipt"] == finalizer["receipt"] and event["binding"] == finalizer["binding"], "rebound finalizer")
            event = finalizer
        grants = event["grants"]
        require(grants and all(g["permissions"] and g["scope"]["rootId"] and g["scope"]["branchId"] == o["aliases"]["branch"]
                               for g in grants), "native actor used an unbounded grant")
        permissions.append([{"operation":g["operation"],"scope":c.normalize(g["scope"]), "permissions":sorted(g["permissions"])} for g in grants])
    capabilities = effective_grant(o, terminal)
    assets = {}
    for name, entry in o["assets"]["retained"].items():
        assets[name] = {"bytes":entry["size"],"gitOid":entry["gitOid"],"sha256":entry["sha256"]}
    summary = {"roles":role_relation, "organization":c.normalize(org), "commands":commands,
               "ownerGrant":c.normalize(capabilities),"nativeGrants":permissions,
               "routes":c.normalize(modeled),"producerEscrow":c.normalize({k:escrow[k] for k in
                    ("childEnvelope","parentEnvelope","childMoneyLimit","delegationProfile")}),"assets":assets,
               "gradeArtifacts":{k:{"program":v["artifact"],"clientNormalizedViewport":v["normalizedPng"]}
                                 for k,v in grades.items()}, "paidMinorUnits":o["paidProviderCharge"]["minorUnits"]}
    return summary, c.by_role
