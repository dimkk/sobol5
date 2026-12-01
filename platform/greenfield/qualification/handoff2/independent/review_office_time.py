#!/usr/bin/env python3
"""Replay an installed OF-12 observation on its frozen subject; signing requires an external reviewer mandate."""
import argparse
from copy import deepcopy
from datetime import datetime
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "ops/release"))
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign
from installed_office_time import qualify

CASE = "OF-12"
MEMBERS = {"office-time.json", "browser.json", "initial.png", "missing.png", "known.png"}
PREFIX = "platform/greenfield/qualification/handoff2/independent/"
EFFECTS = {"sobol_control_charges", "sobol_model_attempts", "orchestration_v2_effect_outbox"}


def source_file(source, name):
    return subprocess.check_output(["git", "-C", str(HERE), "show", source + ":" + PREFIX + name])


def read_primary(archive, temporary):
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        entries = bundle.infolist()
        require(len(entries) == len(MEMBERS) and {e.filename for e in entries} == MEMBERS
                and all(0 < e.file_size <= 8 << 20 for e in entries), "incomplete timestamp receiver output")
        for entry in entries:
            (temporary / entry.filename).write_bytes(bundle.read(entry))
    return json.loads((temporary / "office-time.json").read_bytes()), json.loads((temporary / "browser.json").read_bytes())


def check_native(report, browser, directory):
    require(report["format"] == "sobol.installed-office-history-time.v1" and report["case"] == CASE
            and report["status"] == "PASS" and browser["schema"] == "sobol.office-time-browser.v1"
            and report["browser"] == browser, "independent browser record differs")
    before = report["effectsBefore"]
    require(EFFECTS <= before.keys() and before == report["effectsAfter"]
            and all(type(n) is int and n >= 0 for n in before.values()), "native side effects changed or missing")
    native = report["native"]
    writes = native["writes"]
    require([w["request"]["op"] for w in writes] == ["init", "put", "put"], "ordinal setup writes")
    first, last = writes[1:]
    scope = native["scope"]
    require(scope == {"organizationId": first["response"]["id"], "branchId": scope["branchId"],
                      "rootId": None, "extent": "subtree"}
            and all(w["request"]["branch"] == scope["branchId"] for w in writes)
            and [w["response"]["at"] for w in (first, last)] == [1, 2]
            and [w["request"]["expected"] for w in (first, last)] == [0, 1]
            and first["request"]["entity"]["parent"] is None
            and last["request"]["entity"]["parent"] == first["request"]["entity"]["key"], "native ordinal fixture mismatch")
    event, live = native["event"], native["live"]
    cut, history = live["readPoint"], live["coverage"]["history"]
    require(cut["branchRevision"] == 2 and cut["branchId"] == scope["branchId"]
            and history["timeMapping"] == "partial" and history["ordinalOnlyThroughCommitSeq"] == cut["commitSeq"]
            and event["commitSeq"] == cut["commitSeq"] and event["branchId"] == scope["branchId"]
            and event["type"] == "coverage.changed" and event["observation"] == "native"
            and event["sourceOccurredAt"] is None, "native event falsely attributes a source timestamp or cut")
    times = (native["unobserved"], event["recordedAt"])
    require(all(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", t) for t in times)
            and datetime.fromisoformat(times[0][:-1]) < datetime.fromisoformat(times[1][:-1]), "observation chronology")
    missing, known = native["missing"], native["known"]
    require(missing["_tag"] == known["_tag"] == "Success"
            and missing["value"]["error"]["code"] == "HISTORY_TIME_UNAVAILABLE"
            and known["value"]["readPoint"] == cut and known["value"]["data"] == live["data"],
            "canonical native timestamp resolution differs")
    require(len({frame["requestId"] for frame in browser["wire"]}) == 2, "timestamp wire requests are not distinct")
    require(len({entry["sha256"] for entry in browser["stages"]}) == 3, "repeated timestamp screenshot")
    qualify(report, directory)


def negative_controls(original, browser, directory):
    def mutate(name, report, peer):
        if name == "invented-source-time":
            report["native"]["event"]["sourceOccurredAt"] = report["native"]["event"]["recordedAt"]
        elif name == "wrong-native-cut":
            report["native"]["known"]["value"]["readPoint"]["commitSeq"] += 1
        elif name == "erased-side-effects":
            report["effectsBefore"] = report["effectsAfter"] = {}
        elif name == "wrong-early-refusal":
            report["native"]["missing"]["value"]["error"]["code"] = "NOT_FOUND"
            peer["wire"][0]["exit"]["value"]["error"]["code"] = "NOT_FOUND"
        elif name == "wrong-screenshot":
            peer["stages"][1]["sha256"] = "0" * 64
        else:
            raise ValueError(name)
        report["browser"] = deepcopy(peer)

    outcomes = {}
    for name in ("invented-source-time", "wrong-native-cut", "erased-side-effects", "wrong-early-refusal", "wrong-screenshot"):
        altered, peer = deepcopy(original), deepcopy(browser)
        mutate(name, altered, peer)
        try:
            check_native(altered, peer, directory)
        except ValueError as exc:
            outcomes[name] = str(exc)
        else:
            raise ValueError("accepted adverse timestamp control: " + name)
    return outcomes


def replay(args):
    dossier = args.frozen / "dossier"
    manifest = object_record(dossier / "manifest.json", args.manifest)
    subject = object_record(dossier / "subject.json", args.subject)
    require(manifest["subject"] == args.subject and manifest["receipts"] == [] and subject["profile"] == H2_PROFILE,
            "wrong or already assessed starting dossier")
    scope = subject["inputs"]["migrationScope"]
    source = object_record(dossier / "objects" / scope, scope)["source"]
    verifier = subprocess.check_output(["git", "-C", str(HERE), "rev-parse", "HEAD"], text=True).strip()
    require(source == args.source and re.fullmatch("[0-9a-f]{40}", source)
            and verifier == args.verifier, "candidate or verifier revision differs")
    delivery, worker = validate_h2_delivery(dossier, subject["inputs"])
    # The reviewed run, completed isolated job, and artifact are captured from authenticated Actions metadata.
    # An external review coordinator supplies the digest independently of the observer ZIP.
    meta = object_record(args.provenance, args.provenance_sha)
    run, job, artifact = (meta[k] for k in ("run", "job", "artifact"))
    require(run["repository"]["full_name"] == "dimkk/sobol5" and run["id"] == job["run_id"] == artifact["workflow_run"]["id"]
            and run["head_sha"] == job["head_sha"] == artifact["workflow_run"]["head_sha"] == source
            and run["path"] == ".github/workflows/candidate.yml" and run["event"] == "push"
            and run["head_branch"] == "qualification/offline-bundle"
            and job["name"] == "installed-office-browser-profile / packaged-office (timestamp)"
            and job["status"] == "completed" and job["conclusion"] == "success"
            and artifact["name"] == "installed-office-browser-timestamp"
            and type(run["run_attempt"]) is int and job["run_attempt"] == run["run_attempt"]
            and artifact["workflow_run"]["repository_id"] == run["repository"]["id"]
            and artifact["workflow_run"]["head_repository_id"] == run["repository"]["id"]
            and artifact["created_at"] >= job["started_at"] and artifact["created_at"] <= job["completed_at"]
            and len([s for s in job["steps"] if s["name"] == "Measure installed Office on a dedicated Linux receiver"
                     and s["conclusion"] == "success"]) == 1, "wrong installed Office observer provenance")
    require(re.fullmatch("sha256:[0-9a-f]{64}", artifact["digest"]) is not None, "undigested timestamp artifact")
    raw = read_pinned(args.archive, artifact["digest"][7:], 32 << 20)
    require(len(raw) == artifact["size_in_bytes"], "timestamp ZIP length differs")
    with tempfile.TemporaryDirectory() as temp:
        primary = Path(temp)
        report, browser = read_primary(raw, primary)
        require(report["runtimeSha256"] == delivery["tarSha256"] and report["generationSha256"] == delivery["generation"],
                "installed Office generation mismatch")
        for name, field in (("installed_office_time.py", "harnessSha256"), ("office_time.mjs", "browserHarnessSha256")):
            require(report[field] == sha(source_file(source, name)), "timestamp observer source differs: " + name)
        require(sha((HERE / "installed_office_time.py").read_bytes()) == report["harnessSha256"],
                "the replayed qualification helper differs from the observed source")
        check_native(report, browser, primary)
        controls = negative_controls(report, browser, primary)
    out = args.output
    out.mkdir()
    contents = {}
    for name, data in (("office-time-primary.zip", raw), ("office-time-provenance.json", read_pinned(args.provenance, args.provenance_sha)),
                       ("office-time-controls.json", canonical(controls))):
        (out / name).write_bytes(data)
        contents[name] = sha(data)
    index = out / (CASE + ".index.json")
    index.write_bytes(canonical({"format": "sobol.h2-execution.v1", "criterion": CASE, "source": source,
        "subject": args.subject, "runtimeSha256": delivery["tarSha256"], "workerSha256": worker["archiveSha256"],
        "installed": True, "counts": {"executed": 1, "assertions": 1 + len(controls), "failed": 0, "skipped": 0},
        "verifier": verifier, "observations": sorted(contents.values())}))
    contents[index.name] = sha(index.read_bytes())
    if not args.private_key:
        return {"unsignedIndex": contents[index.name], "controlsRejected": sorted(controls)}
    # This job cannot grant itself OF-12. Its separate operator supplies the independently anchored trust and key.
    trust = object_record(args.trust, args.trust_sha)
    require(trust["format"] == "sobol.release-trust/v1" and len(trust["reviewers"]) == 1, "unexpected authority")
    signer, authority = next(iter(trust["reviewers"].items()))
    require(authority["criteria"] == [CASE] and signer not in subject["producerKeys"], "wrong OF-12 mandate")
    public = out / "reviewer.pub"
    public.write_text(authority["publicKey"])
    require(key_identity(public) == signer, "reviewer key identity mismatch")
    (out / "trust.json").write_bytes(read_pinned(args.trust, args.trust_sha))
    receipt = out / (CASE + ".receipt.json")
    receipt_sha = sign(dossier, args.subject, H2_PROFILE, args.trust, args.trust_sha, signer, args.private_key, CASE, "pass", [index], receipt)
    package = out / "review.json"
    package.write_bytes(canonical({"format": "sobol.h2-review-package.v1", "profile": H2_PROFILE, "source": source,
        "subject": args.subject, "reviewer": signer, "trust": {"path": "trust.json", "sha256": args.trust_sha},
        "receipts": {receipt.name: receipt_sha}, "evidence": contents}))
    return {"review": sha(package.read_bytes()), "trust": args.trust_sha}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("frozen", "archive", "provenance", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("source", "verifier", "subject", "manifest", "provenance-sha"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--private-key", type=Path)
    parser.add_argument("--trust", type=Path)
    parser.add_argument("--trust-sha")
    args = parser.parse_args()
    if any((args.private_key, args.trust, args.trust_sha)) and not all((args.private_key, args.trust, args.trust_sha)):
        parser.error("signed review requires the external private key, trust and trust digest")
    print(json.dumps(replay(args), sort_keys=True))
