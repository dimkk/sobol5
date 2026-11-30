"""Calibrate the fixed topology comparator with unchanged native pages and individual substitutions."""
import argparse
from copy import deepcopy
from pathlib import Path

from repair_parity_bytes import canonical, parse, require, sha
from repair_seed import topology


def run(original, fixture):
    aliases, capture = original["aliases"], original["fixture"]
    scope = original.get("fixedScope", capture["membersWithInactive"][0]["request"]["scope"])
    topology(fixture, scope, aliases, capture)
    def last_active(doc):
        return doc["membersWithoutInactive"][-1]["response"]["data"]["entities"][-1]
    changes = {
        "other-branch": lambda m:m["membersWithInactive"][0]["request"]["scope"].update(branchId="other"),
        "missing-page": lambda m:m["membersWithInactive"].pop(),
        "wrong-row-count": lambda m:m["membersWithoutInactive"][0]["response"]["page"].update(returned=1),
        "unissued-cursor": lambda m:m["membersWithInactive"][-1]["request"]["page"].update(cursor="unissued"),
        "other-cut": lambda m:m["dependencyPages"][0]["response"]["readPoint"].update(commitSeq=capture["commitSeq"]+1),
        "other-parent": lambda m:last_active(m).update(parentId=aliases["reviewer_a"]),
        "other-role": lambda m:last_active(m).update(role="unknown-fixture"),
        "dormant-visible": lambda m:last_active(m).update(id=aliases["dormant"]),
        "external-edge": lambda m:m["dependencyPages"][0]["response"]["data"]["items"][0].update(external=True),
        "different-relation": lambda m:m["dependencyPages"][0]["response"]["data"]["items"][0].update(relation="other"),
    }
    rejected = []
    for label, mutate in changes.items():
        altered = deepcopy(capture)
        mutate(altered)
        try:
            topology(fixture, scope, aliases, altered)
        except ValueError:
            rejected.append(label)
        else:
            raise ValueError("surviving topology substitution " + label)
    return {"commitSeq":capture["commitSeq"], "members":len(aliases), "edges":capture["dependencies"],
            "rejected":rejected}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fixture", type=Path, required=True)
    p.add_argument("--observation", type=Path, required=True)
    p.add_argument("--clean-install", type=Path)
    args = p.parse_args()
    raw = args.observation.read_bytes()
    observed = parse(raw)
    if args.clean_install:
        fresh = args.clean_install.read_bytes()
        saved = observed["installation"]
        require(saved["originalReceiptSha256"] == sha(fresh) and saved["databaseAbsentBeforeInstall"] is True
                and all(saved.get(k) == v for k,v in parse(fresh).items()),
                "diagnostic observation changed its original installation")
    result = run(observed, parse(args.fixture.read_bytes()))
    print(canonical({"originalSha256":sha(raw), **result}).decode())
