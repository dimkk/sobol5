"""Exercise a disposable operator policy, test reviewer keys and the signed Node transition."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from assemble import assemble
from assess import closure_files, REGISTRY, assess, canonical, key_identity, require, sha
from select_routine import NODES, POLICY, PROFILE, select_routine, switch

HERE = Path(__file__).resolve().parent
from runtime_upgrade_drill import drill


def pair(directory, name):
    key, public = directory / (name + ".pem"), directory / (name + ".pub")
    subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True,capture_output=True)
    subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",public],check=True,capture_output=True)
    return public, key_identity(public)


def observed(raw, old_anchor, target_anchor):
    previous = json.loads(raw)
    before, target, after = previous["upgrade"]["steps"]
    require(previous["verdict"] == "pass" and previous["check"]["health"]["t3Authenticated"] and
            previous["check"]["health"]["newNativeFactRetained"] and previous["check"]["health"]["sourceCheckoutRequired"] is False and
            previous["closure"]["anchor"] == previous["check"]["anchor"] == target_anchor and
            previous["upgrade"]["sameQualifiedNativeTrees"] and previous["upgrade"]["sameDatabaseInode"] and
            previous["upgrade"]["modelCalls"] == 0 and previous["upgrade"]["verdict"] == "pass",
            "engineering installation did not qualify")
    require([s["generation"] for s in (before, target, after)] == [old_anchor,target_anchor,old_anchor] and
            [s["nodeVersion"] for s in (before, target, after)] == ["v26.13.0","v26.13.1","v26.13.0"] and
            [s["nodeSha256"] for s in (before, target, after)] == [NODES["26.13.0"],NODES["26.13.1"],NODES["26.13.0"]] and
            all(s["liveSwitchFenced"] and (s["revisionBefore"],s["revisionAfter"])==(i,i+1)
                for i,s in enumerate((before,target,after))), "source release rehearsal differs from captured versions")


def prepare_fixture(directory, target, old_anchor, target_anchor, rehearsal):
    directory.mkdir(mode=0o700)
    # The producer, reviewer and operator never share signing identities. These ephemeral
    # test keys are private to this exercise. None is an installation trust root.
    producer, author = pair(directory, "fixture-author")
    reviewer, signer = pair(directory, "fixture-reviewer")
    require(signer != author, "author and reviewer coincide")
    evidence = directory / "observation.json"
    captured = rehearsal.read_bytes()
    observed(captured, old_anchor, target_anchor)
    evidence.write_bytes(captured)
    enforced = json.loads(REGISTRY.read_bytes())["profiles"][PROFILE]
    trust = directory / "fixture-trust.json"
    trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{
        signer:{"publicKey":reviewer.read_text(),"criteria":enforced}}}))
    trust_hash = sha(trust.read_bytes())
    scope = directory / "scope.json"
    scope.write_bytes(canonical({"format":"sobol.disposable-routine-rehearsal/v1","production":False,
                                 "operator":"synthetic test", "checkpoint":old_anchor}))
    reducer = directory / "compiled-t3-reducer.json"
    installed = json.loads((target/"runtime.json").read_bytes())
    # The complete compiled T3 is the reducer submitted for this narrow binary update.
    paths = {k:v for k,v in installed["closure"]["files"].items() if k.startswith("components/t3/")}
    require(bool(paths), "candidate has no compiled T3")
    reducer.write_bytes(canonical({"format":"sobol.compiled-t3-files/v1","files":paths}))
    source = target / "components/evidence"
    files = {"config":source/"worker-image.lock.json","modelAndPermissions":source/"native-a1.json",
             "sourceCheckpoint":evidence,"migrationScope":scope,"reducer":reducer, "runtimeClosure":target/"runtime.json"}
    files.update({name:target/component for name,component in closure_files(installed["closure"]["files"]).items()})
    spec = {"format":"sobol.release-inputs/v1","profile":PROFILE,"inputs":{k:str(v) for k,v in files.items()},
            "producerPublicKeys":[str(producer)], "receipts":[], "evidence":[str(evidence)]}
    desc = directory / "inputs.json"
    desc.write_bytes(canonical(spec))
    unsigned = directory / "unsigned"
    frozen = assemble(desc, unsigned)
    before = assess(unsigned, frozen["manifest"], trust, trust_hash, PROFILE)
    require(before["decision"]=="hold" and set(before["missing"])==set(enforced), "unsigned dossier unexpectedly qualified")
    for criterion in enforced:
        receipt = directory / (criterion + ".json")
        subprocess.run([sys.executable, "-B", HERE/"attest.py", unsigned, receipt,
            "--subject", frozen["subject"], "--expect-profile", PROFILE, "--trust", trust, "--trust-sha256", trust_hash,
            "--signer", signer, "--private-key", directory/"fixture-reviewer.pem", "--criterion", criterion,
            "--outcome", "pass", "--evidence", evidence], check=True, capture_output=True)
        spec["receipts"].append(str(receipt))
    shutil.rmtree(unsigned)
    desc.write_bytes(canonical(spec))
    dossier = directory / "signed"
    reviewed = assemble(desc, dossier)
    require(reviewed["subject"] == frozen["subject"], "reviewed fixture subject changed")
    (directory/"fixture-reviewer.pem").unlink()
    (directory/"fixture-author.pem").unlink()
    return {"dossier":dossier,"trust":trust,"manifest":reviewed["manifest"],"trustSha256":trust_hash,
            "subject":reviewed["subject"],"reviewer":signer,"author":author}


def policy_for(root, old_anchor, target_anchor, package):
    return {"format":POLICY,"profile":PROFILE,"installationId":switch.identifier(root),
            "installationPath":str(root.resolve()),"fromEpoch":1,"fromAnchor":old_anchor,"toAnchor":target_anchor,
            "dossierManifest":package["manifest"],"reviewerTrust":package["trustSha256"]}


def qualify(older, old_anchor, target, target_anchor, rehearsal, directory):
    package = prepare_fixture(directory / "roles", target, old_anchor, target_anchor, rehearsal)
    observation = {}
    def apply(root, generation, anchor, expected):
        require(expected==1 and anchor==target_anchor, "unexpected routine-policy application")
        policy = directory/"operator-policy.json"
        policy.write_bytes(canonical(policy_for(root,old_anchor,target_anchor,package)))
        anchor = sha(policy.read_bytes())
        receipt = select_routine(root,generation,package["dossier"],policy,anchor,package["trust"])
        require(receipt == select_routine(root,generation,package["dossier"],policy,anchor,package["trust"]),
                "retry produced another epoch")
        observation.update(receipt["routineSelection"])
        return receipt
    native = drill(older,old_anchor,target,target_anchor, select_target=apply)
    return {"format":"sobol.authorized-engineering-update-drill/v1","verdict":"pass","native":native,
            "evidence":observation,"reportedSubject":package["subject"],"author":package["author"],
            "reviewer":package["reviewer"],"operatorPolicyExternalToDossier":True,"retryReusedEpoch":True,
            "trustScope":"disposable test keys for the engineering Node patch","productionActivation":False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("older",type=Path)
    parser.add_argument("old_anchor")
    parser.add_argument("target",type=Path)
    parser.add_argument("target_anchor")
    parser.add_argument("rehearsal",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.output.parent,prefix=".routine-fixture-") as tmp:
        result = qualify(args.older.resolve(),args.old_anchor,args.target.resolve(),args.target_anchor,
                         args.rehearsal,Path(tmp))
        with args.output.open("xb") as result_file:
            result_file.write(canonical(result))
