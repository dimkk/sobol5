"""Allowlisted, same-run GitHub artifact transport outside offline qualification namespaces."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile

FILES = {"target": ("target.json",), "source": ("source.json",), "activated": ("activated.json",),
         "late-checked": ("late-checked.json",), "portable": ("manifest.json", "portable.json", "signature.bin", "signer.pem")}
PUBLICATIONS = {
    "target": ("receiver", "Publish native receiver reservation"),
    "portable": ("donor", "Publish donor's authenticated portable bytes"),
    "source": ("donor", "Publish donor's independently pinned seal and manifest"),
    "activated": ("receiver", "Publish witnessed recipient activation and competing-target refusal"),
    "late-checked": ("donor","Publish the retired donor's native terminal tool refusal"),
}
FAILED = {"failure", "cancelled", "timed_out", "action_required", "startup_failure", "stale"}


def gh_api(route):
    return subprocess.check_output(["gh", "api", route], timeout=60)


def assigned_runner(jobs, repository, run, attempt, variant, role, runner_name):
    if role not in ("donor","receiver") or variant not in ("api","mcp","office"):
        raise ValueError("invalid installed E2E-03 runner role or surface")
    expected = f"physical-installation ({role}, {variant})"
    candidates = [job for job in jobs if job["name"].split(" / ")[-1]==expected
                  and job.get("run_id")==run and job.get("run_attempt",attempt)==attempt]
    if len(candidates)>1:
        raise ValueError("more than one job claims the same installed role and surface")
    if not candidates:
        return None
    job = candidates[0]
    if job.get("status")!="in_progress" or not runner_name or job.get("runner_name")!=runner_name:
        return None
    if type(job.get("id")) is not int or job["id"]<1:
        raise ValueError("assigned runner has no numeric Actions job ID")
    runner_id = job.get("runner_id")
    if runner_id is not None and (type(runner_id) is not int or runner_id<0):
        raise ValueError("invalid Actions runner ID")
    return {"schema":"sobol.h2.actions-runner.v1","repository":repository,"runId":run,"attempt":attempt,
            "variant":variant,"role":role,"jobId":job["id"],"jobName":job["name"],"runnerId":runner_id,
            "runnerName":runner_name,"environment":"github-hosted"}


def save_runner(work, role):
    if os.environ.get("RUNNER_ENVIRONMENT")!="github-hosted":
        raise ValueError("physical cutover qualification requires an independently hosted Actions runner")
    repository = os.environ["GITHUB_REPOSITORY"]
    run,attempt = int(os.environ["GITHUB_RUN_ID"]),int(os.environ["GITHUB_RUN_ATTEMPT"])
    prefix = f"repos/{repository}/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100&page="
    until = time.monotonic()+90
    while True:
        page,jobs = 1,[]
        while True:
            response = json.loads(gh_api(prefix+str(page)))
            batch = response["jobs"]
            jobs.extend(batch)
            if len(jobs)>=response["total_count"] or not batch: break
            page+=1
        proof = assigned_runner(jobs,repository,run,attempt,os.environ["CUTOVER_SURFACE"],role,os.environ.get("RUNNER_NAME"))
        if proof:
            (work/"runner-identity.json").write_bytes(canonical(proof)+b"\n")
            (work/"runner-identity.json").chmod(0o444)
            return
        if time.monotonic()>=until:
            raise RuntimeError("Actions did not verify the assigned runner for this surface and attempt")
        time.sleep(3)


def wait_local(work, phase):
    marker = work / "exchange/out" / (phase + ".json") if phase != "end" else work / "end"
    expires = time.monotonic() + 960
    while not marker.is_file():
        if (work / "end").exists() or time.monotonic() >= expires:
            raise RuntimeError("offline runtime ended or timed out before " + phase)
        time.sleep(1)
    if phase == "end":
        if marker.read_text().strip() != "0" or not (work / "receipt.json").is_file():
            raise RuntimeError("installed verifier returned HOLD")


def publish_donor(work):
    folder = work / "staged"
    folder.mkdir(mode=0o700)
    for name in FILES["portable"]:
        with (folder / name).open("xb") as target:
            subprocess.run(["sudo", "-u", "sobol-cutover", "--", "cat", work / "home/export" / name],
                           check=True, stdout=target)


def artifact_name(label, attempt, variant):
    if variant not in ("", "api", "mcp", "office"):
        raise ValueError("unknown installed E2E-03 surface")
    prefix = f"{variant}-" if variant else ""
    return f"h2-cutover-{prefix}{label}-{attempt}"


def terminal_publication_failure(jobs, label, run, attempt, variant=""):
    role, upload = PUBLICATIONS[label]
    peer = f"physical-installation ({role}, {variant})" if variant else f"physical-installation ({role})"
    peers = [job for job in jobs if job["name"].split(" / ")[-1] == peer
             and job.get("run_id") == int(run) and job.get("run_attempt") == int(attempt)]
    if len(peers) != 1:
        return None
    job = peers[0]
    if job["status"] != "completed" or job["conclusion"] not in FAILED:
        return None
    steps = job.get("steps", [])
    publications = [step for step in steps if step["name"] == upload]
    if len(publications) != 1:
        return None
    publication = publications[0]
    if publication["status"] != "completed" or publication["conclusion"] not in FAILED | {"skipped"}:
        return None
    first_failed = next((step["name"] for step in steps if step["conclusion"] in FAILED), None)
    return {"schema": "sobol.cutover.peer-failure.v1", "runId": int(run), "attempt": int(attempt),
            "expectedArtifact": artifact_name(label, attempt, variant), "peer": role, "jobId": job["id"],
            "jobName": job["name"], "jobConclusion": job["conclusion"], "firstFailedStep": first_failed,
            "publicationStep": upload, "publicationConclusion": publication["conclusion"]}


def download_peer_artifact(repo, meta, packed):
    artifact_id, size = meta["id"], meta["size_in_bytes"]
    if type(artifact_id) is not int or artifact_id < 1 or type(size) is not int or size < 1:
        raise ValueError("invalid Actions transport coordinates")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", meta["digest"]):
        raise ValueError("missing immutable Actions digest")
    route = f"repos/{repo}/actions/artifacts/{artifact_id}/zip"
    deadline = time.monotonic() + 180
    for wait in (1, 2, 4, 8, 15, 20, None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Actions artifact {artifact_id} download deadline exceeded")
        try:
            # Drop bytes from an interrupted transfer before reopening this same ID.
            with packed.open("wb") as target:
                result = subprocess.run(["gh", "api", route], stdout=target, stderr=subprocess.PIPE,
                                        timeout=min(120, remaining))
        except subprocess.TimeoutExpired:
            reason, retry = "network timeout", True
        else:
            if result.returncode == 0:
                if packed.stat().st_size != size:
                    raise ValueError("Actions transport size mismatch")
                with packed.open("rb") as fp:
                    digest = hashlib.file_digest(fp, "sha256").hexdigest()
                if "sha256:" + digest != meta["digest"]:
                    raise ValueError("Actions transport digest mismatch")
                return
            status = re.search(rb"\bHTTP ([1-5][0-9]{2})\b", result.stderr)
            if status:
                code = int(status[1])
                reason, retry = f"HTTP {code}", code in (404, 429) or 500 <= code < 600
            else:
                retry = bool(re.search(rb"connection (?:reset|refused)|network is unreachable|i/o timeout|"
                                       rb"tls handshake timeout|context deadline exceeded|temporary failure in name "
                                       rb"resolution|unexpected eof|\bEOF\b", result.stderr, re.IGNORECASE))
                reason = "network error" if retry else f"gh exit {result.returncode}"
        if not retry or wait is None or time.monotonic() + wait >= deadline:
            raise RuntimeError(f"Actions artifact {artifact_id} download failed ({reason})")
        print(f"Retrying Actions artifact {artifact_id} in {wait}s ({reason})", flush=True)
        time.sleep(wait)


def receive_artifact(work, label):
    repo = os.environ["GITHUB_REPOSITORY"]
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    variant = os.environ.get("CUTOVER_SURFACE", "")
    name = artifact_name(label, attempt, variant)
    route = f"repos/{repo}/actions/runs/{run}/artifacts?per_page=100&name={name}"
    jobs_route = f"repos/{repo}/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100"
    until = time.monotonic() + 960
    next_peer_check = 0
    while True:
        artifacts = json.loads(gh_api(route))["artifacts"]
        candidates = [a for a in artifacts if a["name"] == name and not a["expired"] and a["workflow_run"]["id"] == int(run)]
        if candidates:
            break
        if time.monotonic() >= next_peer_check:
            next_peer_check = time.monotonic() + 30
            try:
                jobs = json.loads(gh_api(jobs_route))["jobs"]
            except (subprocess.SubprocessError, ValueError, KeyError):
                jobs = []
            failure = terminal_publication_failure(jobs, label, run, attempt, variant)
            if failure:
                public = work / "public"
                public.mkdir(exist_ok=True)
                partial = public / "peer-failure.partial"
                partial.write_bytes(canonical(failure) + b"\n")
                os.replace(partial, public / "peer-failure.json")
                raise RuntimeError(f"{name} was not published by {failure['jobName']} "
                                   f"({failure['jobConclusion']}, {failure['firstFailedStep']}); "
                                   f"{failure['publicationStep']}: {failure['publicationConclusion']}")
        if (work / "end").exists() or time.monotonic() >= until:
            raise TimeoutError("missing same-attempt GitHub artifact " + name)
        time.sleep(3)
    if len(candidates) != 1:
        raise ValueError("ambiguous same-run artifact")
    meta = candidates[0]
    with tempfile.TemporaryDirectory(dir=work) as scratch:
        packed = Path(scratch) / "payload.zip"
        download_peer_artifact(repo, meta, packed)
        destination = work / "handoff" if label == "portable" else work / "exchange/in"
        with zipfile.ZipFile(packed) as bundle:
            members = bundle.infolist()
            if sorted(m.filename for m in members) != sorted(FILES[label]):
                raise ValueError("unexpected transport member")
            for member in members:
                if member.file_size > 128 * 1024 * 1024 or stat.S_ISLNK(member.external_attr >> 16):
                    raise ValueError("invalid transport member")
                out = destination / member.filename
                tmp = out.with_suffix(".incoming")
                with bundle.open(member) as inp, tmp.open("xb") as fp:
                    shutil.copyfileobj(inp, fp)
                tmp.chmod(0o444)
                if out.exists():
                    raise ValueError("public delivery would replace earlier evidence")
                os.replace(tmp, out)


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()


def verify_producer(work):
    record=json.loads((work/"handoff/manifest.json").read_bytes())
    pins=json.loads((work/"exchange/in/source.json").read_bytes())
    raw_manifest=(work/"handoff/manifest.json").read_bytes()
    key=(work/"handoff/signer.pem").read_bytes()
    if hashlib.sha256(raw_manifest).hexdigest()!=pins["manifestSha256"] or hashlib.sha256(key).hexdigest()!=pins["signerSha256"]:
        raise ValueError("independent donor channel changed before witness signing")
    subprocess.run(["openssl","pkeyutl","-verify","-pubin","-inkey",work/"handoff/signer.pem","-rawin",
                    "-in",work/"handoff/manifest.json","-sigfile",work/"handoff/signature.bin"],check=True,stdout=subprocess.DEVNULL)
    return record,pins


def restored_effect_digest(work, record):
    """Derive the receiver's expected effect version from the authenticated donor graph."""
    raw = (work / "handoff/portable.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != record["bundleSha256"]:
        raise ValueError("portable effect bytes differ from the signed donor manifest")
    source = record["externalEffect"]
    effects = [entity for entity in json.loads(raw)["snapshot"]["entities"]
               if entity.get("kind") == "effect" and entity.get("origin") == source["effectOrigin"]]
    if len(effects) != 1 or effects[0]["state"] != "unknown":
        raise ValueError("the donor snapshot lacks one uncertain effect with the observed origin")
    entity = effects[0]
    event = json.loads(entity["text"])
    physical = source["physical"]
    if (event != source["retainedNativeEvent"] or event["format"] != "sobol.native-tool-effect.v1"
            or event["operationId"] != physical["operationId"] or event["actionDigest"] != physical["actionDigest"]
            or event["workOrderId"] != source["workOrderId"] or event["threadId"] != source["thread"]
            or event["runId"] != source["run"] or event["attemptId"] != source["attempt"]):
        raise ValueError("the donor's uncertain effect differs from its witnessed native invocation")
    # orgTime.inherited keeps the entity and its exact original cause on cold restore.
    return "sha256:" + hashlib.sha256(canonical({**entity, "state": "reconcile"})).hexdigest()


def attest_effect(work):
    wait_local(work,"evidence-request")
    record,pins=verify_producer(work)
    body=json.loads((work/"exchange/out/evidence-request.json").read_bytes())
    target=json.loads((work/"exchange/out/target.json").read_bytes())["target"]
    source=record["externalEffect"]
    effect=source["physical"]
    exact={"schemaVersion":"sobol.external-effect.receipt.v1","receiverAuthority":target["authority"],
           "manifestDigest":"sha256:"+record["bundleSha256"],"effectOrigin":source["effectOrigin"],
           "effectDigest":restored_effect_digest(work,record),"operationId":effect["operationId"],"actionDigest":effect["actionDigest"],
           "outcome":"applied","physicalCalls":1,"uniqueEffects":1,"ledgerDigest":"sha256:"+effect["ledgerSha256"]}
    entry=effect["entry"]
    if (body!=exact or target!=record["nativeCutover"]["target"] or not re.fullmatch(r"sha256:[0-9a-f]{64}",str(body["effectDigest"]))
            or pins["sealDigest"]!=record["nativeCutover"]["sealDigest"] or effect["deliveries"]!=1
            or effect["uniqueEffects"]!=1 or not entry["applied"] or effect["entries"]!=[entry]
            or effect["businessReceipts"]!=[{"businessId":body["operationId"],"actionDigest":body["actionDigest"],"applied":True}]
            or entry["operationId"]!=body["operationId"] or entry["method"]!="POST"
            or entry["path"]!="/effects/"+body["operationId"] or effect["decision"]!="already_applied_do_not_repeat"
            or hashlib.sha256(canonical(entry)+b"\n").hexdigest()!=effect["ledgerSha256"]):
        raise ValueError("receiving signer cannot reproduce the donor's single witnessed external effect")
    raw=work/"reviewer/effect-body.json"
    raw.write_bytes(canonical(body))
    signature=subprocess.check_output(["openssl","pkeyutl","-sign","-inkey",work/"reviewer/key.pem","-rawin","-in",raw])
    answer={"body":body,"signature":base64.b64encode(signature).decode()}
    inbox=work/"exchange/in"
    tmp=inbox/"effect-attestation.partial"
    with tmp.open("xb") as fp:
        fp.write(canonical(answer))
    tmp.chmod(0o444)
    os.replace(tmp,inbox/"effect-attestation.json")


def regrade_received(work):
    from tally_grading import grade
    wait_local(work,"regrade")
    record,_=verify_producer(work)
    archive=record["independentlyAccepted"]
    request=json.loads((work/"exchange/out/regrade.json").read_bytes())
    binding=request["reattest"]
    target=record["nativeCutover"]["target"]
    if (not re.fullmatch(r"[A-Za-z0-9._:/-]{1,192}",str(binding["receiverBranch"]))
            or binding!={"format":"sobol.office.managed-reattest.v1","checkpoint":archive["nativeDigest"],
              "sourceReceiptDigest":archive["proofRef"]["digest"],"sourceSigner":"verifier:"+archive["nativeVerifierSha256"],
              "sourceDecisionOrigin":archive["sourceDecisionOrigin"],"receiverBranch":binding["receiverBranch"],
              "manifestDigest":"sha256:"+record["bundleSha256"]}
            or target!=json.loads((work/"exchange/out/target.json").read_bytes())["target"]):
        raise AssertionError("independent receiver could not reproduce native donor identity and retained cut")
    raw=base64.b64decode(request["artifactBase64"],validate=True)
    if hashlib.sha256(raw).hexdigest()!=archive["binding"]["artifact"]:
        raise ValueError("cold receiver supplied a different product")
    source=work/"reviewer/recovered.mjs"
    source.write_bytes(raw)
    here=work/"independent"
    actual,_=grade(source,here/"shared-canvas.mjs",work/"reviewer/recovered-grading",Path(shutil.which("node")),
                   here/"driver",Path(shutil.which("google-chrome") or shutil.which("chromium")),"raw-source")
    if actual["decision"]!="accepted":
        raise AssertionError("new receiving browser grade did not independently accept the frozen donor bytes")
    body={"format":"sobol.verdict.v1","decision":"accepted","binding":archive["binding"],
          "evidence":{"reattest":binding,"observations":actual["evidence"]}}
    signed_path=work/"reviewer/recovered-body.json"
    signed_path.write_bytes(canonical(body))
    signer=work/"reviewer/b.pem"
    signature=subprocess.check_output(["openssl","pkeyutl","-sign","-rawin","-inkey",signer,"-in",signed_path])
    public=subprocess.check_output(["openssl","pkey","-in",signer,"-pubout","-outform","DER"])
    answer={"receipt":{"body":body,"signature":base64.b64encode(signature).decode()},"verifierSha256":hashlib.sha256(public).hexdigest()}
    (work/"reviewer/recovered-verdict.json").write_bytes(canonical(answer))
    inbox=work/"exchange/in"
    tmp=inbox/"regraded.partial"
    with tmp.open("xb") as fp:
        fp.write(canonical(answer))
    tmp.chmod(0o444)
    os.replace(tmp,inbox/"regraded.json")


def sign_native_reviews(work, decisions):
    from tally_grading import grade, sign
    here = work/"independent"
    for slot,decision in zip(("a","b"), decisions, strict=True):
        phase="grade-"+slot
        wait_local(work,phase)
        raw=(work/"exchange/out"/(phase+".json")).read_bytes()
        if len(raw)>131072:
            raise ValueError("unexpected independent grading request size")
        packet=json.loads(raw)
        subprocess.run(["sudo","-u",f"#{(work / 'home').lstat().st_uid}","--","python3","-I",here/"verify_grading_input.py"],
                       input=raw,check=True,timeout=15)
        received=work/"reviewer"/(slot+".mjs")
        received.write_bytes(base64.b64decode(packet["artifactBase64"],validate=True))
        out=work/"reviewer"/("grading-"+slot)
        actual,png=grade(received,here/"shared-canvas.mjs",out,Path(shutil.which("node")),here/"driver",
                         Path(shutil.which("google-chrome") or shutil.which("chromium")),"raw-source")
        if actual["decision"]!=decision:
            raise AssertionError("independent browser grader observed an unexpected " + slot + " result")
        signed=sign(actual,png,packet["native"],work/"reviewer"/(slot+".pem"),out)
        response={"verdict":json.loads((out/"verdict.json").read_bytes()),"reviewerKeySha256":signed["reviewerKeySha256"],
                  "pngBase64":base64.b64encode(png).decode()}
        directory=work/"exchange/in"
        tmp=directory/("graded-"+slot+".partial")
        with tmp.open("xb") as fp:
            fp.write(canonical(response))
        tmp.chmod(0o444)
        os.replace(tmp,directory/("graded-"+slot+".json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("op", choices=["wait", "pack", "receive", "attest","grade","regrade","runner"])
    parser.add_argument("phase", choices=[*FILES, "end", "effect","reviews","experiment","recovered","donor","receiver"])
    args = parser.parse_args()
    work = Path(os.environ["CUTOVER_WORK"])
    if args.op == "runner" and args.phase in {"donor","receiver"}:
        save_runner(work,args.phase)
    elif args.op == "wait":
        wait_local(work, args.phase)
    elif args.op == "pack" and args.phase == "portable":
        publish_donor(work)
    elif args.op == "regrade" and args.phase == "recovered":
        regrade_received(work)
    elif args.op == "grade" and args.phase in {"reviews", "experiment"}:
        try:
            sign_native_reviews(work, ("repair","accepted") if args.phase == "reviews" else ("accepted","accepted"))
        except Exception:
            # The receiver cannot observe the host process. Wake it on failure so its
            # original partial observations reach its ordinary counterexample receipt.
            inbox = work / "exchange/in"
            if inbox.is_dir():
                marker = inbox / "reviewer-failed.partial"
                with marker.open("xb") as stream:
                    stream.write(b"hold\n")
                marker.chmod(0o444)
                os.replace(marker, inbox / "reviewer-failed")
            raise
    elif args.op == "attest" and args.phase == "effect":
        attest_effect(work)
    elif args.op == "receive" and args.phase in FILES:
        receive_artifact(work, args.phase)
    else:
        raise ValueError("unsupported handoff phase")
