"""Replay Linux delivery refusals and H2 review refusals, then issue a separate LIFE-06 receipt."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "ops/release"))
sys.path.insert(0, str(HERE.parent))
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign
from installed_delivery_controls import digest, qualify

CRITERION = "LIFE-06"
WITNESS = "MUT-01"


def frozen(path, subject_pin, manifest_pin):
    dossier = path / "dossier"
    index = object_record(dossier / "manifest.json", manifest_pin)
    subject = object_record(dossier / "subject.json", subject_pin)
    require(index["subject"] == subject_pin and not index["receipts"] and subject["profile"] == H2_PROFILE,
            "wrong initial H2 subject or receipts")
    return dossier, subject


def invoke(script, *args, cwd=None):
    return subprocess.run([sys.executable, "-B", script, *args], cwd=cwd, text=True, capture_output=True, timeout=240)


def assess_cli(kit, dossier, manifest, trust, trust_sha, cwd):
    return invoke(kit / "platform/greenfield/ops/release/assess.py", dossier, "--manifest-sha256", manifest,
                  "--expect-profile", H2_PROFILE, "--trust", trust, "--trust-sha256", trust_sha, cwd=cwd)


def release_view(dossier, subject, package, receipt, evidence, destination):
    # Build a separate local manifest, leaving all frozen source files untouched.
    destination.mkdir()
    shutil.copyfile(dossier / "subject.json", destination / "subject.json")
    shutil.copytree(dossier / "objects", destination / "objects", copy_function=os.link)
    slots = destination / "receipts"
    slots.mkdir()
    (slots / sha(receipt)).write_bytes(receipt)
    for name, anchor in evidence.items():
        require(Path(name).name == name, "invalid evidence filename")
        raw = read_pinned(package / name, anchor, 16 << 20)
        target = destination / "objects" / anchor
        if not target.exists():
            target.write_bytes(raw)
    raw = canonical({"format":"sobol.release-dossier/v1", "subject":subject, "receipts":[sha(receipt)]})
    (destination / "manifest.json").write_bytes(raw)
    return sha(raw)


def selection(kit, installation):
    switch = kit / "platform/greenfield/ops/recovery/runtime_switch.py"
    status = invoke(switch, "status", installation)
    status.check_returncode()
    installed = json.loads(status.stdout)
    pointer = os.readlink(installation / "current")
    return {"epoch":installed["epoch"], "anchor":installed["anchor"], "pointer":pointer,
            "slots":sorted(p.name for p in (installation / "epochs").iterdir()),
            "transition":digest(installation / pointer / "transition.json")}


def replay(args):
    dossier, subject = frozen(args.frozen, args.subject, args.manifest)
    previous, historical_subject = frozen(args.history, args.history_subject, args.history_manifest)
    require(args.subject != args.history_subject, "stale verdict control needs two real distinct H2 subjects")
    inputs = subject["inputs"]
    runtime, worker = validate_h2_delivery(dossier, inputs)
    other, _ = validate_h2_delivery(previous, historical_subject["inputs"])
    require(other["tarSha256"] != runtime["tarSha256"], "different runtime delivery required")
    migration = object_record(dossier / "objects" / inputs["migrationScope"], inputs["migrationScope"])
    require(migration["source"] == args.source, "wrong checked-out release source")
    archive = args.runtime / "sobol-engineering-linux-x64.tar.gz"
    extractor = args.runtime / "extract_kit.py"
    require(digest(extractor) == runtime["extractorSha256"] and digest(archive) == runtime["tarSha256"],
            "wrong actual kit or independent extractor")
    acceptance = object_record(args.positive / "review.json", args.review_sha)
    positive_subject = acceptance["subject"]
    require(acceptance["profile"] == H2_PROFILE and positive_subject in {args.subject, args.history_subject},
            "positive control is unrelated to both H2 subjects")
    trust = args.positive / "trust.json"
    require(acceptance["trust"] == {"path":"trust.json", "sha256":args.trust_sha}, "wrong prior reviewer trust")
    object_record(trust, args.trust_sha)
    receipt_name = WITNESS + ".receipt.json"
    receipt = read_pinned(args.positive / receipt_name, acceptance["receipts"][receipt_name])
    body = json.loads(receipt)["body"]
    require(body["subject"] == positive_subject and body["outcome"] == "pass" and body["criterion"] == WITNESS
            and body["signer"] == acceptance["reviewer"], "expected an actual positive independent mutation verdict")
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
        base = Path(temp)
        kit = base / "kit"
        invoke(extractor, "extract", archive, runtime["tarSha256"], kit).check_returncode()
        bootstrap = kit / "platform/greenfield/ops/recovery/verify_toolkit.py"
        invoke(bootstrap, kit / "generation", "--expect", inputs["runtimeClosure"]).check_returncode()
        donor = json.loads(args.donor.read_bytes())
        measured = qualify(extractor, archive, runtime["tarSha256"], kit, inputs["runtimeClosure"])
        require(measured == donor, "first independently installed receiver and replay differ")
        require(digest(kit / "platform/greenfield/ops/release/h2-registry.json") == subject["registry"],
                "installed release registry differs from the frozen subject")

        installation = base / "installation"
        switch = kit / "platform/greenfield/ops/recovery/runtime_switch.py"
        invoke(switch, "init", installation).check_returncode()
        invoke(switch, "select", installation, kit / "generation", "--epoch", "0",
               "--expect", inputs["runtimeClosure"]).check_returncode()
        before = selection(kit, installation)
        require(before["epoch"] == 1 and before["anchor"] == inputs["runtimeClosure"], "test kit not selected")
        unsigned = assess_cli(kit, dossier, args.manifest, trust, args.trust_sha, installation)
        require(unsigned.returncode == 1, "unsigned H2 dossier did not yield a scope HOLD")
        held = json.loads(unsigned.stdout)
        require(held["decision"] == "hold" and held["subject"] == args.subject and not held["verified"]
                and held["activated"] is False and len(held["missing"]) == held["required"] > 0,
                "missing signatures were not held")
        after_unsigned = selection(kit, installation)
        require(before == after_unsigned, "unsigned review changed installed selection")
        outcomes = {}
        for pin, subject_dir in ((args.subject,dossier), (args.history_subject,previous)):
            view = base / pin
            manifest = release_view(subject_dir, pin, args.positive, receipt, acceptance["evidence"], view)
            tested = assess_cli(kit, view, manifest, trust, args.trust_sha, installation)
            if pin == positive_subject:
                require(tested.returncode == 1, "one positive criterion must leave the complete release held")
                result = json.loads(tested.stdout)
                require(result["verified"] == {WITNESS:{"outcome":"pass", "receipt":sha(receipt)}}
                        and result["subject"] == pin and result["activated"] is False, "positive receipt did not verify")
                outcomes["matchingSubject"] = {"subject":pin,"criterion":WITNESS,"outcome":"pass","manifest":manifest}
            else:
                expected = "Release assessment stopped: receipt subject mismatch"
                require(tested.returncode == 2 and tested.stderr.strip() == expected,
                        "different H2 subject was not refused specifically as a receipt mismatch")
                outcomes["differentSubject"] = {"subject":pin,"manifest":manifest,"code":2,"reason":expected}
        after_rebind = selection(kit, installation)
        require(before == after_rebind, "cross-subject review changed installed selection")
        args.out.write_bytes(canonical({"format":"sobol.h2.life06.observations.v1", "source":args.source,
            "subject":args.subject, "historySubject":args.history_subject, "historyRuntime":other["tarSha256"],
            "runtime":runtime["tarSha256"], "worker":worker["archiveSha256"], "transport":measured,
            "donorReport":digest(args.donor), "signedPositiveReceipt":json.loads(receipt),
            "previousReviewSha256":args.review_sha,"previousTrustSha256":args.trust_sha,
            "unsigned":{"decision":"hold", "missing":len(held["missing"]), "required":held["required"],"code":1},
            **outcomes, "selectionBefore":before,"selectionAfterUnsigned":after_unsigned,"selectionAfterRebind":after_rebind}))
    return {"observed":digest(args.out)}


def package(args):
    dossier, subject = frozen(args.frozen, args.subject, args.manifest)
    runtime, worker = validate_h2_delivery(dossier, subject["inputs"])
    raw = read_pinned(args.observed, args.observed_sha)
    observed = json.loads(raw)
    require(observed["format"] == "sobol.h2.life06.observations.v1" and observed["source"] == args.source
            and observed["subject"] == args.subject and observed["historySubject"] == args.history_subject
            and observed["runtime"] == runtime["tarSha256"] != observed["historyRuntime"]
            and observed["worker"] == worker["archiveSha256"], "review does not match this subject")
    require(observed["donorReport"] == digest(args.donor)
            and observed["transport"] == json.loads(args.donor.read_bytes()), "donor observations changed")
    measures = observed["transport"]
    require(measures["runtimeSha256"] == runtime["tarSha256"] and measures["generation"] == runtime["generation"]
            and measures["extractorSha256"] == runtime["extractorSha256"]
            and measures["driverSha256"] == digest(HERE.parent / "installed_delivery_controls.py"),
            "wrong installed transport control")
    cases = measures["observations"]
    require(set(cases) == {"wrongRuntimePin","partialRuntime","corruptRuntime","wrongManifestPin"}
            and all(v["exitCode"] == 1 for v in cases.values()), "missing delivered refusal")
    require(all(cases[k]["published"] is False and cases[k]["reason"] == "archive digest differs from independent receipt"
                for k in ("wrongRuntimePin","partialRuntime","corruptRuntime"))
            and cases["wrongRuntimePin"]["inputSha256"] == runtime["tarSha256"] != cases["wrongRuntimePin"]["suppliedSha256"]
            and all(cases[k]["suppliedSha256"] == runtime["tarSha256"] != cases[k]["inputSha256"]
                    for k in ("partialRuntime","corruptRuntime"))
            and 0 < cases["partialRuntime"]["inputBytes"] < runtime["tarBytes"] == cases["corruptRuntime"]["inputBytes"]
            and cases["wrongManifestPin"]["reason"] == "untrusted runtime manifest"
            and cases["wrongManifestPin"]["inputSha256"] == runtime["generation"] != cases["wrongManifestPin"]["suppliedSha256"],
            "wrong archive or manifest-control semantics")
    held, matching, refused = observed["unsigned"], observed["matchingSubject"], observed["differentSubject"]
    before = observed["selectionBefore"]
    require(before == observed["selectionAfterUnsigned"] == observed["selectionAfterRebind"]
            and before["epoch"] == 1 and before["anchor"] == runtime["generation"]
            and held["decision"] == "hold" and held["code"] == 1 and held["required"] == held["missing"] > 0
            and matching["criterion"] == WITNESS and matching["outcome"] == "pass"
            and {matching["subject"], refused["subject"]} == {args.subject, args.history_subject}
            and refused["code"] == 2 and refused["reason"] == "Release assessment stopped: receipt subject mismatch",
            "invalid assessment refusal or changed installed state")
    body = observed["signedPositiveReceipt"]["body"]
    require(body["subject"] == matching["subject"] and body["criterion"] == WITNESS and body["outcome"] == "pass"
            and observed["previousReviewSha256"] == args.review_sha and observed["previousTrustSha256"] == args.trust_sha,
            "different historical positive control")
    args.out.mkdir()
    (args.out / "delivery-review.json").write_bytes(raw)
    index = args.out / "LIFE-06.index.json"
    index.write_bytes(canonical({"format":"sobol.h2-execution.v1","criterion":CRITERION, "subject":args.subject,
        "installed":True, "source":args.source, "runtimeSha256":runtime["tarSha256"], "workerSha256":worker["archiveSha256"],
        "counts":{"executed":7,"assertions":7,"failed":0,"skipped":0}, "observations":[sha(raw)]}))
    with tempfile.TemporaryDirectory() as tmp:
        private, public = Path(tmp) / "signer.pem", args.out / "reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ed25519","-out",private],check=True)
        subprocess.run(["openssl","pkey","-in",private,"-pubout","-out",public],check=True)
        reviewer = key_identity(public)
        require(reviewer not in subject["producerKeys"] and reviewer != body["signer"], "reviewer identity collision")
        trust = args.out / "trust.json"
        trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{
            reviewer:{"publicKey":public.read_text(),"criteria":[CRITERION]}}}))
        receipt = args.out / "LIFE-06.receipt.json"
        signed = sign(dossier,args.subject,H2_PROFILE,trust,digest(trust),reviewer,private,CRITERION,"pass",[index],receipt)
    review = args.out / "review.json"
    review.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,"source":args.source,
        "subject":args.subject,"reviewer":reviewer,"trust":{"path":trust.name,"sha256":digest(trust)},
        "receipts":{receipt.name:signed},"evidence":{index.name:digest(index),"delivery-review.json":sha(raw)}}))
    return {"review":digest(review), "trust":digest(trust)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="action",required=True)
    for action in ("replay","sign"):
        sub = command.add_parser(action)
        for name in ("subject","manifest","source","history-subject","review-sha","trust-sha"):
            sub.add_argument("--"+name, required=True)
        for name in ("frozen","donor","out"):
            sub.add_argument("--"+name, type=Path, required=True)
        if action == "replay":
            sub.add_argument("--history-manifest", required=True)
            for name in ("runtime","history","positive"):
                sub.add_argument("--"+name, type=Path, required=True)
        else:
            sub.add_argument("--observed",required=True,type=Path)
            sub.add_argument("--observed-sha",required=True)
    opts = parser.parse_args()
    print(json.dumps(replay(opts) if opts.action == "replay" else package(opts)))
