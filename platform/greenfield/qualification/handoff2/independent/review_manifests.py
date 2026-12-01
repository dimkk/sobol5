"""Exercise the production release and native contract verifiers on one frozen candidate."""
import argparse
import copy
import json
import tempfile
from pathlib import Path

from review_contracts import GOLDEN, git, review, validate
from review_delivery import frozen, release_view
from assess import (H2_PROFILE, assess, canonical, object_record, read_pinned, registry_for, require, sha,
                    validate_h2_delivery, validate_h2_observation, verify_subject_inputs)
from review_package import collect_review

CRITERION = "CON-05"
POSITIVE = "CON-01"
REGISTRY = "a41cd2314c94d8bde6792406a649898db99858f294f75170dd2ba200404dad21"


def exercise(args, stage):
    repo = args.repo.resolve()
    source = git(repo, "HEAD")
    dossier, subject = frozen(args.frozen, args.subject, args.manifest)
    inputs = subject["inputs"]
    objects = dossier / "objects"
    migration = object_record(objects / inputs["migrationScope"], inputs["migrationScope"])
    require(migration["source"] == source and migration["productTree"] == git(repo, "HEAD:product"),
            "different delivered source")
    runtime, worker = validate_h2_delivery(dossier, inputs)
    closure = object_record(objects / inputs["runtimeClosure"], inputs["runtimeClosure"], 32 << 20)
    release_ids = json.loads(registry_for(H2_PROFILE).read_bytes())["profiles"][H2_PROFILE]
    handoff = repo / "platform/greenfield/qualification/handoff2"
    cases = object_record(handoff / "TEST_CASE_REGISTRY.json", REGISTRY)["testCases"]
    required = {case["id"] for case in cases}
    require(len(required) == len(cases) == 80, "invalid handoff case inventory")
    for prefix, total in (("OF", 36), ("MC", 30)):
        required.update(f"{prefix}-{i:02}" for i in range(1, total + 1))
    require(len(release_ids) == 146 and set(release_ids) == required, "incomplete release test inventory")

    package_dir = args.contract
    package = object_record(package_dir / "review.json", args.review)
    trust = package_dir / "trust.json"
    collect_review(package_dir, args.review, args.trust, args.subject, source, {POSITIVE}, {"reviewers": {}},
                   {"receipts": [], "evidence": []})
    name = POSITIVE + ".receipt.json"
    receipt = read_pinned(package_dir / name, package["receipts"][name])
    evidence = package["evidence"]
    index_sha, raw_sha = evidence[POSITIVE + ".index.json"], evidence["observed.json"]
    index = object_record(package_dir / (POSITIVE + ".index.json"), index_sha)
    raw = object_record(package_dir / "observed.json", raw_sha)
    view = stage / "positive"
    manifest = release_view(dossier, args.subject, package_dir, receipt, evidence, view)
    positive = assess(view, manifest, trust, args.trust, H2_PROFILE)
    require(positive["decision"] == "hold" and positive["activated"] is False
            and positive["verified"] == {POSITIVE: {"outcome": "pass", "receipt": sha(receipt)}}
            and positive["required"] == len(required) and set(positive["missing"]) == required - {POSITIVE}
            and json.loads(receipt)["body"]["evidence"] == [index_sha] and index["observations"] == [raw_sha],
            "genuine signed positive or missing criterion IDs assessed incorrectly")
    count = validate(repo, raw)
    require(count == index["counts"]["executed"] == index["counts"]["assertions"] and
            closure["closure"]["files"]["bin/node"] == [raw["node"], True], "other Node or execution count")

    results = {}

    def refuse(label, reason, coordinate, action, *arguments):
        try:
            action(*arguments)
        except ValueError as exc:
            require(str(exc) == reason, f"{label} failed at another boundary: {exc}")
            results[label] = {"sha256": coordinate, "refusal": reason}
        else:
            raise ValueError(f"{label} incorrectly accepted")

    # A bad contract manifest must fail before its self-declared artifact pins are read.
    contract_report = handoff / "contracts/validation-report.json"
    stale = stage / "changed-source/platform/greenfield/qualification/handoff2/contracts/validation-report.json"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(read_pinned(contract_report, GOLDEN) + b"\n")
    refuse("stale-contract-hash", "dossier digest mismatch", sha(stale.read_bytes()),
           validate, stage / "changed-source", raw)

    for name in ("missing-vector", "repeated-vector", "skip-vector", "only-vector", "focused-report"):
        changed = copy.deepcopy(raw)
        reason = "missing or repeated contract vector"
        if name == "missing-vector":
            changed["rows"].pop()
        elif name == "focused-report":
            changed["selection"] = "only"
            reason = "unexpected native contract manifest fields"
        else:
            row = changed["rows"][0]
            reason = "different native value or typed refusal at " + row["id"]
            if name == "repeated-vector":
                changed["rows"][0] = changed["rows"][1]
            else:
                row["selection"] = "skip" if name == "skip-vector" else "only"
        refuse(name, reason, sha(canonical(changed)), validate, repo, changed)

    counts_message = "H2 required checks failed, skipped or empty"
    selection_message = "focused or incomplete H2 test selection"
    require(runtime["tarSha256"] != worker["archiveSha256"], "expected distinct runtime and worker artifacts")
    for field, value, reason in (("runtimeSha256", worker["archiveSha256"], "H2 evidence subject mismatch"),
                                 ("workerSha256", runtime["tarSha256"], "H2 evidence subject mismatch"),
                                 ("criterion", CRITERION, "H2 evidence subject mismatch"),
                                 ("selection", "only", selection_message), ("only", True, selection_message),
                                 ("skip", True, selection_message), ("todo", True, selection_message),
                                 ("counts.assertions-dropped", count - 1, "incomplete native contract test inventory"),
                                 ("counts.only", 1, selection_message), ("counts.todo", 1, selection_message),
                                 ("counts.quarantined", 1, selection_message),
                                 ("counts.skipped", 1, counts_message), ("counts.executed", 0, counts_message),
                                 ("counts.assertions", 0, counts_message)):
        changed = copy.deepcopy(index)
        target, key = (changed["counts"], field[7:]) if field.startswith("counts.") else (changed, field)
        target[key.removesuffix("-dropped")] = value
        payload = canonical(changed)
        ref = sha(payload)
        slot = view / "objects" / ref
        if not slot.exists():
            slot.write_bytes(payload)
        refuse(field, reason, ref, validate_h2_observation, view, ref, args.subject, POSITIVE, inputs)

    # Replace an evidence object only inside the disposable view. Release inputs in it are hard links.
    target = view / "objects" / raw_sha
    target.unlink()
    target.write_bytes(canonical({"stale": raw_sha}))
    refuse("stale-signed-evidence", "changed release evidence", sha(target.read_bytes()),
           assess, view, manifest, trust, args.trust, H2_PROFILE)
    wrong = dict(inputs, openCodeExecutable=inputs["t3Executable"])
    refuse("wrong-native-executable", "release subject differs from installed generation", sha(canonical(wrong)),
           verify_subject_inputs, dossier, wrong, H2_PROFILE)
    return {"format": "sobol.h2.manifest-controls.v1", "source": source, "subject": args.subject,
            "node": raw["node"], "runtime": runtime["tarSha256"], "worker": worker["archiveSha256"],
            "contractReview": args.review, "contractTrust": args.trust, "contractReceipt": sha(receipt),
            "contractEvidence": raw_sha, "contractManifest": GOLDEN, "registry": positive["registry"],
            "testRegistry": REGISTRY, "vectors": count, "required": len(required), "missing": positive["missing"],
            "positive": POSITIVE, "decision": positive["decision"], "controls": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "frozen", "contract"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("review", "trust", "subject", "manifest"):
        parser.add_argument("--" + name, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--observe", type=Path, help="retain the control results without issuing a verdict")
    mode.add_argument("--sign", type=Path, help="publish the newly measured scoped review")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.frozen.parent) as temp:
        stage = Path(temp)
        record = exercise(args, stage)
        raw = canonical(record)
        if args.observe:
            args.observe.write_bytes(raw)
            return {"observed": sha(raw), "controls": len(record["controls"])}
        raw_file = stage / "observed.json"
        raw_file.write_bytes(raw)

        def verified(_repo, observed):
            require(canonical(observed) == raw, "control results changed before signing")
            return len(observed["controls"]) + 1

        return review(args.repo, args.frozen, raw_file, sha(raw), args.subject, args.manifest, args.sign,
                      criterion=CRITERION, validator=verified)


if __name__ == "__main__":
    print(json.dumps(main()))
