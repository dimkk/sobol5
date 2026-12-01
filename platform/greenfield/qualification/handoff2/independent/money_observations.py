"""Reconcile canonical wallet balances with the SQLite physical charge in each generated schedule."""
import json
from uuid import UUID


def same(got, expected, message):
    if json.dumps(got, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(message)


def resource(units, currency="XTS"):
    return {"money": {"currency": currency, "minorUnits": units}, "tokens": None, "wallTimeMs": None}


def verify_money(money, plan):
    count = 0
    invalid = [(["XTS"], 1), ("XTS", 0.5), ("XTS", -1), ("XTS", 1 << 53)]
    same(money["invalidOpenings"], [
        {"amount": {"currency": currency, "minorUnits": units}, "code": "INVALID_ARGUMENT", "openings": 0}
        for currency, units in invalid
    ], "invalid monetary input created an opening or changed its typed refusal")
    count += len(invalid)

    cuts = money["cuts"]
    allocated, delegated, fork = (plan[key] for key in ("allocated", "delegated", "fork"))
    limits = [plan["envelope"] - allocated - fork, allocated - delegated, delegated, fork]
    phases = [("allocationConservation", 0, 0), ("reservationConservation", delegated, 0),
              ("settlementConservation", 0, plan["spent"])]
    same(sorted(cuts), sorted(label for label, _, _ in phases), "missing or unrelated money cut")
    identities = [a["key"] for a in cuts["allocationConservation"]["wallets"]]
    if len(identities) != 4 or len(set(identities)) != 4 or any(str(UUID(key)) != key for key in identities):
        raise ValueError("four distinct canonical wallets required")
    origin = [[identities[0], 1, resource(plan["envelope"])]]
    same(money["foreignAllocation"], {"amount": resource(allocated, "EUR"), "status": "rejected",
         "code": "INVALID_ARGUMENT", "before": origin, "after": origin}, "foreign currency altered the opening account")
    count += 1
    for label, held, spent in phases:
        wallets = [{"key": key, "limit": resource(limit), "reserved": resource(held if index == 2 else 0),
                    "spent": resource(spent if index == 2 else 0)} for index, (key, limit) in enumerate(zip(identities, limits))]
        same(cuts[label]["wallets"], wallets, "currency, identity or balance changed at " + label)
        charge = {"attempt": "generated-attempt", "account": identities[2], "hold": resource(delegated),
                  "settlement": [spent, 0] if spent else None}
        same(cuts[label]["charges"], [charge] if held or spent else [], "durable physical charge differs at " + label)
        count += len(wallets) + 1
    return count
