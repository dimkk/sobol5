#!/usr/bin/env python3
"""Select the qualified Node patch on an explicitly preauthorized engineering installation."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from assess import HASH, assess, object_record, read_pinned, require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "recovery"))
import runtime_switch as switch

PROFILE = "engineering-node-patch"
POLICY = "sobol.engineering-node-policy/v1"
NODE = "bin/node"
# SHA-256 of package/bin/node from the pinned linux-x64 Node archives.
NODES = {
    "26.13.0": "0adde40d1b7dfa57c8bc83cbc319758c3ec6ebba21363bb2fa752ea6b267ad1b",
    "26.13.1": "d931c649850ffa7155b8ceffb400dc916ef325866e509cc52ae36e33e8fbb9a9",
}


def check_policy(policy, installation):
    require(isinstance(policy, dict) and set(policy) == {
        "format", "profile", "installationId", "installationPath", "fromEpoch",
        "fromAnchor", "toAnchor", "dossierManifest", "reviewerTrust"
    } and policy["format"] == POLICY and policy["profile"] == PROFILE, "unsupported routine-update authorization")
    require(type(policy["fromEpoch"]) is int and policy["fromEpoch"] >= 1, "invalid authorized epoch")
    for field in ("fromAnchor", "toAnchor", "dossierManifest", "reviewerTrust"):
        value = policy[field]
        require(isinstance(value, str) and HASH.fullmatch(value), "invalid authorized digest")
    require(policy["fromAnchor"] != policy["toAnchor"] and
            policy["installationPath"] == str(installation.resolve(strict=True)) and
            switch.identifier(installation) == policy["installationId"], "different installation or generation")


def compare_generations(older, old_anchor, newer, new_anchor):
    """Check the exact allowed change before the switch verifier starts either executable."""
    manifests = []
    for root, anchor, version in ((older, old_anchor, "26.13.0"), (newer, new_anchor, "26.13.1")):
        record = json.loads(read_pinned(root / "runtime.json", anchor, 32 << 20))
        require(record.get("node") == version and record.get("schema") == "sobol.offline-linux-runtime/v1",
                "unqualified Node version")
        closure = record["closure"]
        require(set(closure) == {"files", "links", "directories", "bytes"} and
                closure["files"].get(NODE) == [NODES[version], True], "unqualified Node executable")
        require(type(closure["bytes"]) is int, "invalid runtime closure size")
        manifests.append({
            "runtime": {k: v for k, v in record.items() if k not in {"node", "toolchainChange", "closure"}},
            "files": {k: v for k, v in closure["files"].items() if k != NODE},
            "links": closure["links"], "directories": closure["directories"],
            "otherBytes": closure["bytes"] - (root / NODE).stat().st_size
        })
    require(manifests[0] == manifests[1], "changes outside bin/node require another release policy")


def select_routine(installation, generation, dossier, policy_path, policy_anchor, trust_path, *, fault=None):
    installation = installation.absolute()
    policy = object_record(policy_path, policy_anchor)
    with switch.fence(installation):
        check_policy(policy, installation)
        epoch = policy["fromEpoch"]
        source_anchor, target_anchor = policy["fromAnchor"], policy["toAnchor"]
        selected = switch.status(installation)
        retrying = (selected["epoch"], selected["anchor"]) == (epoch + 1, target_anchor)
        if retrying:
            require(selected.get("routineSelection", {}).get("policySha256") == policy_anchor,
                    "existing transition has different authorization")
        else:
            require((selected["epoch"], selected["anchor"]) == (epoch, source_anchor),
                    "authorized source epoch or anchor is stale")
        source = switch.read_epoch(installation, f"epochs/{epoch}-{source_anchor}")
        assessment = assess(dossier, policy["dossierManifest"], trust_path, policy["reviewerTrust"], PROFILE)
        require(assessment["decision"] == "qualified_for_scope", "routine release has unverified criteria")
        subject = object_record(dossier / "subject.json", assessment["subject"])
        require(subject["inputs"]["runtimeClosure"] == target_anchor, "signed dossier describes another generation")
        previous = Path(source["generation"])
        compare_generations(previous, source_anchor, generation, target_anchor)
        path, compatibility = switch.verified(installation, previous, source_anchor)
        require(path == source["generation"] and compatibility == source["compatibility"], "rollback point changed")
        # The regular switch re-verifies all candidate files, ownership, entrypoints and actual Node.
        # Evidence and old epoch travel atomically with the selected generation.
        evidence = {
            "format": "sobol.routine-selection/v1", "policySha256": policy_anchor, "installationId": policy["installationId"],
            "subject": assessment["subject"], "manifest": assessment["manifest"], "trust": assessment["trust"],
            "criteria": assessment["verified"], "fromVersion": "26.13.0", "toVersion": "26.13.1",
            "rollback": {"epoch": epoch, "anchor": source_anchor},
        }
        return switch.select_locked(installation, generation, target_anchor, epoch, evidence=evidence, fault=fault)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("installation", "generation", "dossier", "policy", "reviewer_trust"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--policy-sha256", required=True, help="operator-supplied digest from outside the dossier")
    options = parser.parse_args()
    try:
        result = select_routine(options.installation, options.generation, options.dossier,
                                options.policy, options.policy_sha256, options.reviewer_trust)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Engineering update held: {error}\n")
    print(json.dumps(result, sort_keys=True))
