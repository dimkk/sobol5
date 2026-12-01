"""Independent oracle for every measured PROP-03 budget, scope and recovery cut."""
import copy
import hashlib
import json

from money_observations import verify_money

def require(condition, label):
    if not condition:
        raise ValueError(label)

def schedule(seed, sequence, width):
    state = seed
    def next_int():
        nonlocal state
        state ^= (state << 13) & 0xffffffff
        state ^= state >> 17
        state ^= (state << 5) & 0xffffffff
        return state
    for _ in range(sequence * width):
        next_int()
    return {"envelope":600+next_int()%201, "allocated":150+next_int()%101, "delegated":20+next_int()%51,
            "fork":30+next_int()%51, "spent":1+next_int()%15, "actions":["read","produce"] if next_int()%2 else ["read"],
            "builder":next_int()%2, "attemptUnits":1+next_int()%3}

def validate_authority(repo, source, report):
    fixture = repo/"platform/greenfield/qualification/handoff2/fixtures/generated-campaign.v1.json"
    runner = repo/"platform/greenfield/qualification/handoff2/independent/generated-authority.mjs"
    require(report["source"] == source and report["format"] == "sobol.generated-authority.v1" and
            report["criterion"] == "PROP-03", "different authority source or campaign")
    for name,path in (("fixtureSha256",fixture),("harnessSha256",runner)):
        require(report[name] == hashlib.sha256(path.read_bytes()).hexdigest(), "authority code or fixture changed")
    cfg=json.loads(fixture.read_bytes())["generator"]
    planned=[(seed,i) for seed in cfg["seedSet"] for i in range(cfg["sequencesPerSeed"])]
    require([(r["seed"],r["sequence"]) for r in report["records"]] == planned, "missing or repeated authority schedule")
    total=0
    money_checks=0
    for rec in report["records"]:
        p=schedule(rec["seed"],rec["sequence"],cfg["maxCommands"])
        require(rec["plan"] == p, "different generated authority envelope")
        money_checks += verify_money(rec["money"], p)
        limits=[p["envelope"]-p["allocated"]-p["fork"], p["allocated"]-p["delegated"], p["delegated"], p["fork"]]
        require(sum(limits)==p["envelope"] and min(limits)>0, "invalid reference funding")
        def balance(spent,held):
            return {"limits":limits,"spent":[0,0,spent,0],"held":[0,0,held,0]}
        expected={
            "unfundedResume":["INSUFFICIENT_BUDGET",0],"fundedResume":["accepted","preparing",1],
            "freshForkAuthority":0,"foreignScope":["rejected","SCOPE_MISMATCH"],"ungrantedAction":["rejected","FORBIDDEN"],
            "overdraft":["rejected","INSUFFICIENT_BUDGET"],
            "grantedAttemptScope":[p["attemptUnits"],["a"*64] if "produce" in p["actions"] else [],True],
            "boundNativeRead":True,
            "effectiveAuthority":{"stale":"BINDING_STALE","sibling":"FORBIDDEN","review":"FORBIDDEN","revoked":"FORBIDDEN"},
            "allocationConservation":balance(0,0),"reservationConservation":balance(0,p["delegated"]),
            "settlementConservation":balance(p["spent"],0),
            "parentCancellation":{"before":True,"ledger":False,"read":"BINDING_STALE","regrant":"BINDING_STALE"}}
        require([row["label"] for row in rec["trace"]] == list(expected), "incomplete authority trace")
        for row in rec["trace"]:
            label=row["label"]
            actual=row["actual"]
            require(row["expected"]==expected[label], "producer reference differs from independent oracle")
            # Python equates booleans with integers; this evidence has distinct typed fields.
            require(json.dumps(actual,sort_keys=True)==json.dumps(expected[label],sort_keys=True), "wrong observed "+label)
        total+=len(expected)
    return {"authoritySchedules":len(planned),"authorityAssertions":total,"moneyAssertions":money_checks}

def reject_incomplete_authority(repo, source, report):
    for alter in (lambda r:r["records"].pop(),
                  lambda r:r["records"][0]["trace"][8]["actual"].update(sibling="accepted"),
                  lambda r:r["records"][0]["trace"][-2]["actual"]["spent"].reverse(),
                  lambda r:r["records"][0]["plan"].update(allocated=0),
                  lambda r:r["records"][0]["money"]["foreignAllocation"]["after"].clear(),
                  lambda r:r["records"][0]["money"]["invalidOpenings"].pop(),
                  lambda r:r["records"][0]["money"]["cuts"]["reservationConservation"]["wallets"][2]["reserved"]["money"].update(currency="EUR"),
                  lambda r:r["records"][0]["money"]["cuts"]["settlementConservation"]["charges"].clear()):
        bad=copy.deepcopy(report)
        alter(bad)
        try:
            validate_authority(repo,source,bad)
        except ValueError:
            continue
        raise ValueError("authority evidence negative control survived")
