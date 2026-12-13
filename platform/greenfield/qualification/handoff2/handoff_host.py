"""Independent producer and receiver of the installed product's portable state."""
import contextlib
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import urllib.request

from office_mcp_scenario import administrative_token, assert_denied, change_grant, owner_browser, owner_command, receive, request_id
from native_mcp import NoRedirect
import rendezvous


def file_sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as inp:
        while block := inp.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def native_acceptance_origin(frozen, review):
    """The managed acceptance and its visible Office marker are separate records."""
    from signed_scenario import instance_key
    cmd = review["nativeCommand"]
    marker_key = instance_key(review["acceptanceRef"]["id"])
    by_key = {row["key"]: row for row in frozen}
    native = by_key.get(cmd["key"])
    marker = by_key.get(marker_key)
    if (len(by_key) != len(frozen) or not native or not marker
            or native["kind"] != "acceptance" or native["state"] != "verified-accepted"
            or marker["kind"] != "decision" or marker["state"] != "accepted"
            or marker["parent"] != cmd["order"] or native["parent"] != cmd["order"]
            or not native.get("origin") or native["origin"] == marker.get("origin")):
        raise AssertionError("checkpoint lacks a unique native acceptance and its Office marker")
    def targets(row, relation):
        return [(link["to"], link.get("external")) for link in row["links"] if link["rel"] == relation]
    evidence = {"kind": "evidence", "oid": cmd["receiptOid"]}
    binding = json.loads(native["text"])
    if (targets(marker, "native-review") != [(cmd["key"], None)]
            or targets(native, "result") != [(cmd["result"], None)]
            or targets(native, "criteria") != [(cmd["criteria"], None)]
            or any(evidence not in row["refs"] for row in (native, marker))
            or binding["format"] != "sobol.org.acceptance.v1" or binding["mode"] != "verified"
            or "sha256:" + binding["verifiedReceipt"] != review["proofRef"]["digest"]
            or binding["managed"]["eventId"] != review["proofRef"]["id"]
            or json.loads(marker["text"]) != {"officeV1": {"review": review["proofRef"]}}):
        raise AssertionError("checkpoint changed the native verdict, signed evidence or Office binding")
    return native["origin"]


def verify_inactive_branch(database, scope):
    """Observe the entire fresh branch before its receiver issues any new grants."""
    branch = scope["branchId"]
    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT org FROM sobol_control_branches WHERE branch=?", (branch,)).fetchone() != (scope["organizationId"],):
            raise AssertionError("authority census did not resolve the observed organization and branch")
        queries = {
            "grants": "SELECT count(*) FROM sobol_control_grants WHERE branch=?",
            "activeWorkers": "SELECT count(*) FROM sobol_control_activations WHERE branch=? AND status IN ('preparing','ready','running')",
            "fundingAuthorizations": "SELECT count(*) FROM sobol_control_opening WHERE branch=?",
            "modelCharges": "SELECT count(*) FROM sobol_control_charges WHERE branch=?",
        }
        counts = {name: db.execute(query, (branch,)).fetchone()[0] for name, query in queries.items()}
    if any(counts.values()):
        raise AssertionError("fresh portable branch retained active authority: " + str(counts))
    return counts


def semantic_digest(entities):
    origins = {e["id"]: e["originId"] for e in entities}
    if len(origins) != len(entities) or len(set(origins.values())) != len(entities) or None in origins.values():
        raise AssertionError("missing or duplicated retained semantic origins")
    rows = [{"origin": e["originId"], "parentOrigin": origins[e["parentId"]] if e["parentId"] is not None else None,
             "kind": e["kind"], "role": e["role"], "title": e["title"]} for e in entities]
    return hashlib.sha256(canonical(sorted(rows, key=lambda row: row["origin"]))).hexdigest()



def portable_relations(entities, *, rendered):
    by_key = {entity["key"]: entity for entity in entities}
    origins = {entity["origin"] for entity in entities}
    if len(by_key) != len(entities) or len(origins) != len(entities) or not all(origins):
        raise AssertionError("portable organization contains duplicate keys or semantic identities")
    ids = {entity["id"] for entity in entities} if rendered else set()
    if rendered and (len(ids) != len(entities) or not all(ids)):
        raise AssertionError("a restored organization member has a missing or duplicated local identity")
    result = {}
    for entity in entities:
        parent = by_key[entity["parent"]] if entity["parent"] is not None else None
        if rendered and entity["parentId"] != (parent["id"] if parent else None):
            raise AssertionError("a restored parent link did not resolve to its local identity")
        edges = []
        for link in entity["links"]:
            if link.get("external"):
                source = link["source"] if rendered else link["external"]
                if rendered and link["id"] is not None:
                    raise AssertionError("an external link acquired a live local target")
                edges.append((link["rel"], "external", source, link["to"]))
            else:
                target = by_key[link["to"]]
                if rendered and link["id"] != target["id"]:
                    raise AssertionError("an internal relation did not resolve to a restored member")
                edges.append((link["rel"], "internal", target["origin"]))
        result[entity["origin"]] = {"kind": entity["kind"], "parent": parent["origin"] if parent else None,
                                     "links": sorted(edges), "refs": sorted((ref["kind"], ref["oid"]) for ref in entity["refs"])}
    return result


def machine(origin):
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with http.open(origin + "/.well-known/t3/environment", timeout=15) as response:
        descriptor = json.load(response)
    environment = descriptor.get("environmentId") or descriptor.get("id")
    if not isinstance(environment, str) or not environment:
        raise AssertionError("native environment descriptor lacks an installation identity")
    return {"bootSha256": hashlib.sha256(Path("/proc/sys/kernel/random/boot_id").read_bytes().strip()).hexdigest(),
            "installationSha256": hashlib.sha256(environment.encode()).hexdigest()}


def checked_runner(runner, variant, role):
    if (runner.get("schema")!="sobol.h2.actions-runner.v1" or runner.get("role")!=role or runner.get("variant")!=variant
            or runner.get("environment")!="github-hosted" or not runner.get("runnerName") or not runner.get("repository")
            or runner.get("jobName","").split(" / ")[-1]!=f"physical-installation ({role}, {variant})"
            or any(type(runner.get(key)) is not int or runner[key]<1 for key in ("runId","attempt","jobId"))
            or (runner.get("runnerId") is not None and (type(runner["runnerId"]) is not int or runner["runnerId"]<0))):
        raise AssertionError("runner identity does not match its named hosted job")
    return runner


def distinct_runners(source, target, variant):
    checked_runner(source,variant,"donor")
    checked_runner(target,variant,"receiver")
    if any(source[key]!=target[key] for key in ("repository","runId","attempt")) or source["jobId"]==target["jobId"]:
        raise AssertionError("source and receiver need separate jobs in the same Actions attempt")
    if source.get("runnerId") and target.get("runnerId"):
        same_runner = source["runnerId"]==target["runnerId"]
    else:
        same_runner = source["runnerName"]==target["runnerName"]
    if same_runner:
        raise AssertionError("the two job assignments do not establish different hosted runners")
    return {"donor":source,"receiver":target}


def local_runner(args, variant, role):
    path = args.rendezvous.parent/"runner-identity.json"
    if path.is_symlink() or not path.is_file():
        raise AssertionError("host did not supply its authenticated Actions runner assignment")
    return checked_runner(json.loads(path.read_bytes()),variant,role)


def branch_expected(read, scope):
    snapshot = read("organization.get", scope)
    branch = next(b for b in read("branches.list", scope)["data"]["items"] if b["id"] == scope["branchId"])
    return {"branchRevision": snapshot["readPoint"]["branchRevision"], "policyRevision": branch["policyRevision"],
            "activationGeneration": branch["activationGeneration"]}


def public_snapshot(read, scope, point):
    cursor = None
    seen = set()
    entities = []
    while True:
        snapshot = read("organization.get", scope, point, page={"limit": 32, "cursor": cursor})
        if snapshot["readPoint"]["commitSeq"] != point["commitSeq"]:
            raise AssertionError("a page of the organization escaped its fixed cut")
        entities.extend(snapshot["data"]["entities"])
        page = snapshot["page"]
        if not page["hasMore"]:
            break
        cursor = page["nextCursor"]
        if not cursor or cursor in seen:
            raise AssertionError("complete organization pagination did not advance")
        seen.add(cursor)
    if len({e["id"] for e in entities}) != len(entities):
        raise AssertionError("complete organization pagination repeated an entity")
    return entities


def retired_mcp_denial(mcp, tool, scope):
    from native_mcp import ProtocolFailure
    query = {"scope":scope, "args":{}, "readPoint":{"mode":"live"}}
    try:
        reply = mcp.post("tools/call", {"name":tool, "arguments":query})
    except ProtocolFailure as exc:
        refusal = re.fullmatch(r"MCP (-?\d+): FORBIDDEN", str(exc))
        if refusal is None:
            raise AssertionError("old source MCP received a different protocol refusal") from exc
        result = {"code":int(refusal.group(1)), "message":"FORBIDDEN"}
    else:
        result = reply.get("structuredContent") or {}
        error = result.get("error") if isinstance(result,dict) else None
        if not reply.get("isError") or not isinstance(error,dict) or error.get("code") != "FORBIDDEN":
            raise AssertionError("old source MCP retained read authority after retirement")
    return {"tool":tool, "arguments":query, "response":result}


def retired_resume_denial(args, origin, bootstrap, scope, expected):
    request = {"operation":"scope.resume", "input":{"scope":scope, "requestId":request_id(), "expected":expected,
               "args":{"reason":"Verify exclusive source fence"}}}
    reply = rendezvous.rpc_exit(args, origin, bootstrap, "sobol.officeCommand", request)
    if reply.get("_tag") == "Failure":
        failures = reply.get("cause")
        refused = isinstance(failures,list) and len(failures)==1 and failures[0] == {"_tag":"Fail","error":"BINDING_STALE"}
    else:
        error = (reply.get("value") or {}).get("error")
        refused = reply.get("_tag") == "Success" and isinstance(error,dict) and error.get("code") == "BINDING_STALE"
    if not refused:
        raise AssertionError("retired source resume did not return the native stale-binding refusal")
    return {"request":request, "response":reply}


def create_export(args, origin, mcp, state, scope, name, read, crash_and_restart, bootstrap):
    from native_mcp import Mcp
    from transfer_surface import observe_control, product_command, receipt_query
    surface = getattr(args, "transfer_surface", None)
    destination = args.transport_out
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    # Measure the donor before S08 so no network reply intervenes between
    # the acknowledged S09 export and the requested native crash.
    before_crash = machine(origin)
    # A new owner grant advances the native head. Acquire it before freezing a
    # managed workspace, whose portable checkpoint must refer to its current cut.
    if surface:
        surface.prepare("S08","checkpoint.create",scope)
    cut = read("organization.get", scope)["readPoint"]
    at = {"mode": "at", "branchId": scope["branchId"], "commitSeq": cut["commitSeq"]}
    entities = public_snapshot(read, scope, at)
    ckpt, checkpoint_input = product_command(surface, "S08", "checkpoint.create", scope,
            {"fromReadPoint":at, "continuation":"portable", "closureRequired":True, "label":"Physical host handover 9001"},
            lambda: branch_expected(read,scope), lambda payload: mcp.call(name("checkpoint.create"), payload))
    point = {k: ckpt["resultRef"][k] for k in ("id", "digest")}
    receipt, command = product_command(surface, "S09", "state.export", scope,
            {"checkpointRef":point, "format":"sobol.portable.v1", "includeAssetClosure":True},
            lambda: branch_expected(read,scope), lambda payload: mcp.call(name("state.export"), payload))
    ref = receipt["resultRef"]
    if receipt["status"] != "succeeded" or ref["kind"] != "manifest" or not re.fullmatch(r"manifest-[0-9a-f]{64}", ref["id"]):
        raise AssertionError("state.export did not publish a digest-addressed portable manifest")
    sha = ref["id"].removeprefix("manifest-")
    path = state / "manifests" / (ref["id"] + ".json")
    if path.is_symlink() or ref["digest"] != "sha256:" + sha or file_sha(path) != sha:
        raise AssertionError("owner-visible portable bytes differ from the native MCP receipt")
    restart = crash_and_restart()
    after_crash = machine(origin)
    if before_crash != after_crash:
        raise AssertionError("recovery did not return to the same donor boot and installation")
    crash = {"process":restart, "donorBefore":before_crash, "donorAfter":after_crash,
             "checkpointBefore":ckpt, "exportBefore":receipt, "manifestBeforeSha256":sha}
    if surface:
        args.verified.append({"phase":"native-export-process-restarted", "scenarioId":"E2E-03", "stepId":"S10",
                              "surface":surface.variant, "role":"donor", "worldSha256":surface.world_digest, **crash})
    restored = Mcp(origin, mcp.token)
    restored.initialize()
    lookup = {"scope":scope, "args":{"requestId":command["requestId"]}, "readPoint":{"mode":"live"}}
    retained = receipt_query(surface,lookup,reconnected=restored) if surface else restored.call(name("operation.get"),lookup)
    checkpoint_query = {**lookup,"args":{"requestId":checkpoint_input["requestId"]}}
    checked = (receipt_query(surface,checkpoint_query,reconnected=restored) if surface
               else restored.call(name("operation.get"),checkpoint_query))["data"]["receipt"]
    if checked != ckpt:
        raise AssertionError("physical donor crash lost the acknowledged source checkpoint")
    if retained["data"]["receipt"] != receipt or file_sha(path) != sha:
        raise AssertionError("physical donor crash lost acknowledged export or receipt")
    observe_control(surface,"S10","process.crash",{"signal":restart["signal"],**crash,"checkpoint":checked,
            "export":retained["data"]["receipt"],"manifestSha256":sha})
    def fresh_read(op, scope):
        return restored.call(name(op), {"scope": scope, "args": {}, "readPoint": {"mode": "live"}})
    native = None
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    if args.rendezvous:
        effect=args.external_effect
        frozen=json.loads(path.read_bytes())["snapshot"]["entities"]
        from transfer_surface import admission_snapshot
        fence = admission_snapshot(state, scope["branchId"])
        if fence != effect["admissionFence"]:
            raise AssertionError("a new native admission or reservation appeared behind the whole-source pause")
        args.verified.append({"phase":"whole-source-admission-fence","scenarioId":"E2E-03","stepId":"S07",
                "surface":surface.variant if surface else "mcp","coverage":"operation_and_assertions",
                "fromPauseCommit":effect["pauseSeq"],"throughExportCommit":receipt["commitSeq"],"observed":fence})
        stopped = effect["stoppedWorkspace"]
        workspaces = [item for item in frozen if item["key"]==stopped["workspaceKey"]]
        if len(workspaces)!=1 or [r["oid"] for r in workspaces[0]["refs"] if r["kind"]=="workspace-tree"] != [stopped["observedTree"]]:
            raise AssertionError("exported checkpoint changed the actual stopped worker's Git tree")
        args.verified.append({"phase":"stopped-workspace-in-checkpoint","scenarioId":"E2E-03","stepId":"S08",
                "surface":surface.variant if surface else "mcp","coverage":"operation_and_assertions","checkpoint":point,
                "bundleSha256":sha,"thread":effect["thread"],**stopped})
        archive_review=args.accepted_source
        archive_review["sourceDecisionOrigin"]=native_acceptance_origin(frozen,archive_review)
        archive_review["nativeDigest"]=json.loads(path.read_bytes())["officeOrigin"]["nativeDigest"]
        native_item=next(row for row in frozen if row["kind"]=="effect" and row["origin"]==effect["effectOrigin"])
        body=json.loads(native_item["text"])
        expected={"format":"sobol.native-tool-effect.v1","workOrderId":effect["workOrderId"],
                  "operationId":effect["physical"]["operationId"],"actionDigest":effect["physical"]["actionDigest"],
                  "threadId":effect["thread"],"runId":effect["run"],"attemptId":effect["attempt"]}
        if (native_item["state"]!="unknown" or any(body.get(k)!=v for k,v in expected.items())
                or not body.get("turnItemId") or not body.get("providerThreadId")):
            raise AssertionError("portable native effect differs from its actual execution and independent ledger")
        effect["retainedNativeEvent"]=body
        owner = administrative_token(origin, bootstrap, http)
        native = rendezvous.retire(origin, owner, http, scope, branch_expected(fresh_read, scope), sha, args.rendezvous)
        args.verified.append({"phase": "durably-retired-source", "sealDigest": native["sealDigest"]})
    shutil.copyfile(path, destination / "portable.json")
    manifest = {"schema": "sobol.independent-portable-transfer.v1", "seed": 9001,
                "runtimeSha256": args.runtime_sha256, "generation": args.generation,
                "producer": machine(origin), "bundleSha256": sha, "semanticSha256": semantic_digest(entities),
                "entityCount": len(entities), "checkpoint": point, "cut": cut,
                "exportOperation": receipt["operationId"], "exportCommitSeq": receipt["commitSeq"]}
    if surface:
        manifest["scenarioVariant"] = surface.variant
        if args.rendezvous:
            manifest["producerRunner"] = local_runner(args,surface.variant,"donor")
    if native:
        manifest["nativeCutover"] = native
        manifest["externalEffect"] = args.external_effect
        manifest["independentlyAccepted"] = args.accepted_source
    output = destination / "manifest.json"
    output.write_bytes(canonical(manifest))
    with tempfile.TemporaryDirectory() as private:
        key = Path(private) / "receipt-signing-key"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", key], check=True)
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", destination / "signer.pem"], check=True)
        subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", key, "-rawin", "-in", output,
                        "-out", destination / "signature.bin"], check=True)
    pins = {"phase": "source-export-survived-sigkill", "bundleSha256": sha,
            "manifestSha256": file_sha(output), "signerSha256": file_sha(destination / "signer.pem"),
            "entityCount": len(entities), "semanticSha256": manifest["semanticSha256"]}
    if native:
        pins["sealDigest"] = native["sealDigest"]
        rendezvous.signal(args.rendezvous, "source.json", pins)
        acknowledged = rendezvous.await_signal(args.rendezvous, "activated.json")
        proof = acknowledged["activated"]
        if (proof["phase"] != "receiver-authorized" or proof["sealDigest"] != native["sealDigest"]
                or proof["authority"] != native["target"]["authority"]):
            raise AssertionError("receiving operator did not attest the source's single authorized seal")
        retired_restart = crash_and_restart()
        if machine(origin) != before_crash:
            raise AssertionError("the retired donor restarted under a different native installation or boot")
        restored = Mcp(origin, mcp.token)
        restored.initialize()
        owner = administrative_token(origin, bootstrap, http)
        current = rendezvous.assert_retired(origin, owner, http, scope, native)
        expected = {"branchRevision": current["branchRevision"], "policyRevision": current["policyRevision"],
                    "activationGeneration": current["generation"]}
        old_grant = retired_mcp_denial(restored,name("organization.get"),scope)
        stale_resume = retired_resume_denial(args,origin,bootstrap,scope,expected)
        competing = acknowledged["competingTarget"]
        rendezvous.validate_target(competing)
        if competing["authority"] in {current["authority"], proof["authority"]}:
            raise AssertionError("competing installation did not produce a distinct native authority")
        retarget = rendezvous.reject_owner(origin, owner, http, {"op": "cutover.retire", "scope": scope, "expected": expected,
               "manifestDigest": "sha256:" + sha, "target": competing}, "BINDING_STALE")
        rendezvous.assert_retired(origin, owner, http, scope, native)
        after = args.external_effect_witness()
        if after != effect["physical"]:
            raise AssertionError("cold replay, reconciliation or resume physically repeated the external delivery")
        recovered = acknowledged["resumedWork"]
        if surface:
            observe_control(surface,"S19","host.activation_cutover",{"installationContext":"disposable-qualification","retiredDonorRestart":retired_restart,
                    "sourceFence":native["sealDigest"],"sourceAuthority":current["authority"],"sourceGeneration":current["generation"],
                    "receivingActivation":proof,"sourceSessionFingerprints":recovered["sourceSessionFingerprints"],
                    "receiverSessionFingerprints":recovered["receiverSessionFingerprints"],"refusedSecondTarget":competing,
                    "oldMcpDenied":old_grant,"sourceResumeDenied":stale_resume,"sourceRetargetDenied":retarget,
                    "competingReceiverDenied":acknowledged["competingReceiverRefusal"]})
            replay_window = replay_effect_window(manifest, acknowledged["receiverReplay"], after)
            from late_tool_scenario import submit_to_closed_request
            delayed = submit_to_closed_request(args,origin,bootstrap,state,scope,effect)
            observe_control(surface,"S21","runtime.await",{"sourceStoredDescriptor":effect["pending"],"receiverFreshWorkspace":recovered,
                    "externalLedgerAfterTransfer":after,"lateOldGenerationResponse":delayed})
            rendezvous.signal(args.rendezvous,"late-checked.json",{"schema":"sobol.h2.retired-tool-refusal.v1",
                    "generation":args.generation,"runtimeSha256":args.runtime_sha256,"variant":surface.variant,
                    "sealDigest":native["sealDigest"],"businessId":effect["physical"]["operationId"],
                    "observation":delayed,"replayEffectWindow":replay_window,
                    "observationSha256":hashlib.sha256(canonical(delayed)).hexdigest()})
        pins.update({"retiredAfterSecondRestart": True, "retiredDonorRestart":retired_restart,
                     "resumeRefused": True, "secondTargetRefused": True,
                     "witnessAfterReceiverResume":after})
    return pins


def replay_effect_window(manifest, replay, ledger_after):
    """Bind the receiver's actual replay to two append-only donor witness observations."""
    ledger_before = manifest["externalEffect"]["physical"]
    entry, = ledger_before["entries"]
    business, = ledger_before["businessReceipts"]
    ledger_sha = hashlib.sha256(canonical(entry) + b"\n").hexdigest()
    if (ledger_before != ledger_after or ledger_before["deliveries"] != 1 or ledger_before["uniqueEffects"] != 1
            or ledger_before["ledgerSha256"] != ledger_sha or ledger_before["entry"] != entry
            or entry["applied"] is not True or entry["method"] != "POST" or business["applied"] is not True
            or business["businessId"] != entry["operationId"] or entry["operationId"] != ledger_before["operationId"]
            or business["actionDigest"] != ledger_before["actionDigest"]):
        raise AssertionError("cold replay changed the independent business ledger")
    distinct_runners(manifest["producerRunner"],replay["receiverRunner"],manifest["scenarioVariant"])
    if any(not re.fullmatch(r"[a-f0-9]{64}",replay["receiver"][k]) for k in ("installationSha256","bootSha256")):
        raise AssertionError("replay receiver has no measured native installation or boot")
    if (replay["bundleSha256"] != manifest["bundleSha256"] or replay["verifiedSourceGraphSha256"] != manifest["semanticSha256"]
            or replay["sealDigest"] != manifest["nativeCutover"]["sealDigest"]
            or replay["variant"] != manifest["scenarioVariant"]
            or replay["receiver"]["installationSha256"] == manifest["producer"]["installationSha256"]
            or replay["receiver"]["bootSha256"] == manifest["producer"]["bootSha256"]):
        raise AssertionError("replay was not tied to this donor and distinct receiving installation")
    views = replay["views"]
    if ([v["repeat"] for v in views] != [1, 2] or len({v["tableRowsSha256"] for v in views}) != 1
            or any(v["readPoint"] != replay["restoreCommitSeq"] or v["renderedRows"] != manifest["entityCount"]
                   or v["realWebGl"] is not True for v in views)):
        raise AssertionError("cold replay did not retain both actual views at the restored cut")
    for v in views:
        if any(not re.fullmatch(r"[a-f0-9]{64}",v[key]) for key in ("tableRowsSha256","spacePngSha256","tablePngSha256")):
            raise AssertionError("receiver replay lacks its measured rows or images")
    from effect_scenario import restored_witness_address
    port, _ = restored_witness_address(manifest["externalEffect"])
    destination = {"observation":"receiver-loopback-posts","port":port,"operationId":ledger_before["operationId"],
                   "actionDigest":ledger_before["actionDigest"],"attempts":[]}
    if replay["receiverDeliveriesBefore"] != destination or replay["receiverDeliveriesAfter"] != destination:
        raise AssertionError("the new host attempted to repeat the original external delivery")
    allowance = replay["admissionsBefore"]
    if (allowance != replay["admissionsAfter"] or type(allowance["nativeAttempts"]) is not int
            or allowance["nativeAttempts"] < 0 or not isinstance(allowance["physicalRequestDigests"], list)
            or any(not re.fullmatch(r"[a-f0-9]{64}",d) for d in allowance["physicalRequestDigests"])):
        raise AssertionError("replay changed physical requests or authorized native attempts")
    return {"schema":"sobol.h2.receiver-replay-effect-window.v1","receiverReplaySha256":hashlib.sha256(canonical(replay)).hexdigest(),
            "beforeSignedSourcePublication":ledger_before,"afterReceiverActivationAcknowledgement":ledger_after}


def verify_transport(directory, manifest_sha, signer_sha, args, origin):
    expected = {"portable.json", "manifest.json", "signer.pem", "signature.bin"}
    if {entry.name for entry in directory.iterdir()} != expected or any(
            entry.is_symlink() or not entry.is_file() for entry in directory.iterdir()):
        raise AssertionError("receiving envelope contains unexpected files")
    manifest, public_key = directory / "manifest.json", directory / "signer.pem"
    if file_sha(manifest) != manifest_sha or file_sha(public_key) != signer_sha:
        raise AssertionError("separate authenticated producer pins differ")
    subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", public_key, "-rawin",
                    "-in", manifest, "-sigfile", directory / "signature.bin"], check=True, stdout=subprocess.DEVNULL)
    record = json.loads(manifest.read_bytes())
    if record.get("schema") != "sobol.independent-portable-transfer.v1" or record["seed"] != 9001:
        raise AssertionError("unexpected producer manifest")
    if (record["runtimeSha256"], record["generation"]) != (args.runtime_sha256, args.generation):
        raise AssertionError("receiver installed different distribution bytes")
    here = machine(origin)
    if any(here[key] == record["producer"][key] for key in here):
        raise AssertionError("producer and receiver share a boot or native installation identity")
    if file_sha(directory / "portable.json") != record["bundleSha256"]:
        raise AssertionError("transmitted portable bytes differ from the signed donor manifest")
    return record, here


def accept_export(args, origin, secret, session_id, mcp, state, specs):
    with contextlib.ExitStack() as lifetime:
        return receive_export(args,origin,secret,session_id,mcp,state,specs,lifetime)


def receive_export(args, origin, secret, session_id, mcp, state, specs, lifetime):
    directory = args.transport_in
    if args.rendezvous:
        http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        owner = administrative_token(origin, secret, http)
        target_handle = rendezvous.reserve(origin, owner, http)
        rendezvous.signal(args.rendezvous, "target.json", {"target": target_handle})
        pins = rendezvous.await_signal(args.rendezvous, "source.json")
        args.manifest_sha256, args.signer_sha256 = pins["manifestSha256"], pins["signerSha256"]
    record, here = verify_transport(directory, args.manifest_sha256, args.signer_sha256, args, origin)
    from transfer_surface import connect, observe_control
    surface = connect(args, origin, secret, state, mcp, session_id, specs, role="receiver")
    if record.get("scenarioVariant") != (surface.variant if surface else None):
        raise AssertionError("donor and receiver did not use the same frozen surface")
    args.transfer_surface = surface
    if surface:
        from effect_scenario import receiver_delivery_witness
        observe_deliveries = lifetime.enter_context(receiver_delivery_witness(record["externalEffect"]))
        destination_before = observe_deliveries()
        def checked_deliveries(phase):
            measured = observe_deliveries()
            args.verified.append({"phase":"receiver-loopback-effect-observation","at":phase,"observation":measured})
            if measured["attempts"]:
                raise AssertionError("the restored installation repeated the external delivery at "+phase)
            return measured
        marker = json.loads((state/"clean-first-launch.json").read_bytes())
        if (marker.get("schema")!="sobol.h2.clean-first-launch.v1" or marker.get("generation")!=args.generation
                or marker.get("databaseExistedBeforeLaunch") is not False or marker.get("databaseCreatedByLaunch") is not True
                or type(marker.get("firstNativePid")) is not int or marker["firstNativePid"]<1):
            raise AssertionError("receiving product has no verified clean initial database")
        observe_control(surface,"S13","install.clean",{"firstNativeLaunch":marker,"runtimeSha256":args.runtime_sha256,
                        "receiver":here})
    observe_control(surface,"S11","host.transfer_bundle",{"authenticatedFiles":{f.name:file_sha(f) for f in directory.iterdir()},
            "separatelyPinnedManifest":args.manifest_sha256,"separatelyPinnedSigner":args.signer_sha256})
    if surface:
        assignments = distinct_runners(record["producerRunner"],local_runner(args,surface.variant,"receiver"),surface.variant)
        observe_control(surface,"S12","host.assert_distinct",{"donor":record["producer"],"receiver":here,"actions":assignments})
    args.verified.append({"phase": "separate-machine-trust", **here, "digest": record["bundleSha256"]})
    target, received, entities, owner, http, read, bootstrap_scope = restore(args, origin, secret, session_id, mcp, state, specs, directory, record, surface=surface)
    replay = {"scope": target, "commitSeq": received["commitSeq"],
              "entities": [{"id": e["id"], "title": e["title"]} for e in entities]}
    replay_results = []
    def receiver_admissions():
        with contextlib.closing(sqlite3.connect(args.receiver_database.as_uri()+"?mode=ro",uri=True)) as db:
            attempts = db.execute("SELECT COUNT(*) FROM sobol_model_attempts").fetchone()[0]
        return {"nativeAttempts":attempts,"physicalRequestDigests":list(args.physical_witness.request_digests)}

    if args.rendezvous:
        prior_replay = receiver_admissions()
    for repeat in range(1,3 if args.rendezvous else 2):
        with owner_browser(args, origin, secret, restored={**replay,"repeat":repeat}) as viewer:
            rendered = receive(viewer)
            if viewer.wait(timeout=30) or rendered["readPoint"] != received["commitSeq"]:
                raise AssertionError("restored UI could not retain the authenticated read point")
            replay_results.append(rendered)
    if any(any(item[k]!=replay_results[0][k] for k in ("readPoint","renderedRows","tableRowsSha256","realWebGl"))
           for item in replay_results):
        raise AssertionError("repeated cold replay displayed different rows at the same cut")
    transfer = {}
    if args.rendezvous:
        after_replay = receiver_admissions()
        if (after_replay != prior_replay or after_replay["nativeAttempts"] != args.receiver_initial_attempts
                or len(after_replay["physicalRequestDigests"]) != args.receiver_initial_requests):
            raise AssertionError("cold receiver replay created a physical or native model attempt")
        native = record["nativeCutover"]
        if surface:
            receiver_replay = {"variant":surface.variant,"receiver":here,"receiverRunner":assignments["receiver"],
                               "sealDigest":native["sealDigest"],
                               "bundleSha256":record["bundleSha256"],"restoreCommitSeq":received["commitSeq"],
                               "verifiedSourceGraphSha256":record["semanticSha256"],"views":replay_results,
                               "admissionsBefore":prior_replay,"admissionsAfter":after_replay,
                               "receiverDeliveriesBefore":destination_before,"receiverDeliveriesAfter":checked_deliveries("S16"),
                               "nativeAttemptDelta":0,"physicalRequestDelta":0}
            observe_control(surface,"S16","ui.replay",receiver_replay)
        if target_handle != native["target"]:
            raise AssertionError("native donor seal was addressed to a different reservation")
        from effect_scenario import reconcile_receiver
        from signed_scenario import reattest_receiver
        rechecked=reattest_receiver(args,origin,secret,owner,http,target,state,read,record)
        args.verified.append(rechecked)
        observe_control(surface,"S17","grader.run",rechecked)
        reconciled = reconcile_receiver(args,origin,secret,owner,http,target,read,record,entities)
        args.verified.append(reconciled)
        activated = rendezvous.activate(origin, owner, http, target, branch_expected(read, target), native, pins["sealDigest"])
        args.verified.append({"phase": "receiver-authorized-paused", "sealDigest": activated["sealDigest"]})
        rows = {row["operation"]: row for row in specs}
        denied_read = {"scope": target, "args": {}, "readPoint": {"mode": "live"}}
        assert_denied(mcp, rows["resources.get"]["mcpName"], denied_read, "FORBIDDEN")
        policy = rendezvous.status(origin, owner, http, target)["policyRevision"]
        grants = sorted({rows[k]["neededPermission"] for k in ("resources.get", "organization.get")})
        change_grant(origin, owner, http, session_id, target, policy, "control.grant", grants)
        if mcp.call(rows["resources.get"]["mcpName"], denied_read)["data"]["groups"]:
            raise AssertionError("activation and fresh observer grant unexpectedly authorized spending")
        # Independent disposable installation has a real native identity and a valid
        # restored portable lineage. Its only disqualifying property is wrong receiver.
        from installed import launch
        with launch(args.kit, args.generation, False) as (other_origin, other_secret, other_id, other_mcp, db, *unused):
            other_mcp.initialize()
            import copy
            other_args = copy.copy(args)
            other_args.verified = []
            other_target, _, _, other_owner, other_http, other_read, _ = restore(other_args, other_origin, other_secret,
                    other_id, other_mcp, db.parents[2], specs, directory, record)
            competing = rendezvous.reserve(other_origin, other_owner, other_http)
            before_other = rendezvous.status(other_origin, other_owner, other_http, other_target)
            if before_other["phase"] != "restore-awaiting-cutover" or before_other["authority"] == activated["authority"]:
                raise AssertionError("competing receiver must be separately initialized and fenced")
            wrong_target=rendezvous.reject_owner(other_origin, other_owner, other_http, {"op": "cutover.activate", "scope": other_target,
                  "expected": branch_expected(other_read, other_target), "seal": native["seal"],
                  "expectedSealDigest": pins["sealDigest"]}, "FORBIDDEN")
            if before_other != rendezvous.status(other_origin, other_owner, other_http, other_target):
                raise AssertionError("denied competing handover changed receiver authority")
        transfer = {"activated": activated, "competingTarget": competing, "otherReceiverRefused": True,
                    "competingReceiverRefusal":wrong_target,"effectReconciled":reconciled,"archivedAcceptance":rechecked}
        if receiver_admissions() != after_replay:
            raise AssertionError("receiver replay, reconciliation or activation triggered an unexpected model call")
        transfer["checkedIdleModelAttempts"]=0
        from effect_scenario import resume_receiver
        transfer["resumedWork"]=resume_receiver(args,origin,secret,owner,http,mcp,session_id,target,bootstrap_scope,read,
                                                record,specs,entities)
        args.verified.append(transfer["resumedWork"])
        if surface:
            checked_deliveries("S20")
            transfer["receiverReplay"] = receiver_replay
        rendezvous.signal(args.rendezvous, "activated.json", transfer)
        if surface:
            peer = rendezvous.await_signal(args.rendezvous,"late-checked.json")
            if (peer.get("schema")!="sobol.h2.retired-tool-refusal.v1" or peer.get("generation")!=args.generation
                    or peer.get("runtimeSha256")!=args.runtime_sha256 or peer.get("variant")!=surface.variant
                    or peer.get("sealDigest")!=activated["sealDigest"] or peer.get("businessId")!=record["externalEffect"]["physical"]["operationId"]
                    or peer.get("observationSha256")!=hashlib.sha256(canonical(peer["observation"])).hexdigest()):
                raise AssertionError("S22 lacks the retired donor's observed earlier S21 tool response refusal")
            from late_tool_scenario import verify_retired_result
            verify_retired_result(peer["observation"],record["externalEffect"])
            fence = peer["observation"]["sourceAdmissions"]
            if (fence!=record["externalEffect"]["admissionFence"] or fence["runningThreads"] or fence["openReservations"]):
                raise AssertionError("S22 lacks a matching quiescent source fence for the original delayed response")
            bracket = peer["replayEffectWindow"]
            if bracket != replay_effect_window(record,receiver_replay,bracket["afterReceiverActivationAcknowledgement"]):
                raise AssertionError("donor attestation refers to another receiver replay or pre-transfer ledger")
            args.verified.append({"phase":"cross-host-replay-witness","scenarioId":"E2E-03","stepId":"S16",
                                  "role":"receiver","surface":surface.variant,"worldSha256":surface.world_digest,
                                  "evidence":bracket,"evidenceSha256":hashlib.sha256(canonical(bracket)).hexdigest()})
            args.verified.append({"phase":"peer-retired-response-refusal",**peer})
            surface.prepare("S22","operation.get",bootstrap_scope)
            point = read("organization.get",bootstrap_scope)["readPoint"]
            query = {"scope":bootstrap_scope, "args":{"requestId":received["requestId"]},
                     "readPoint":{"mode":"at", "branchId":bootstrap_scope["branchId"], "commitSeq":point["commitSeq"]}}
            recovered = surface.invoke("S22","operation.get",query)
            # invoke retained the actual response along with its originating surface and cut.
            if recovered["data"]["receipt"]["requestId"] != query["args"]["requestId"]:
                raise AssertionError("restore lookup returned a receipt for a different request")
            with contextlib.closing(sqlite3.connect(args.receiver_database.as_uri()+"?mode=ro",uri=True)) as db:
                branch_ids = {row[0] for row in db.execute("SELECT branch FROM sobol_control_branches")}
            created = branch_ids - args.before_restore_branches
            if recovered["data"]["receipt"] != received or created != {target["branchId"]}:
                raise AssertionError("same original restore request did not retain one single receiver branch")
            checked_deliveries("S22")
            surface.observations[-1].update({"input":query,"response":recovered})
            args.verified.append({"phase":"same-restore-once","scenarioId":"E2E-03","stepId":"S22",
                    "surface":surface.variant,"coverage":"operation_and_assertions","requestId":received["requestId"],
                    "receipt":received,"restoredBranch":target["branchId"],"restoredOrganizationCount":len(created)})
    return {"scope": "installed-distinct-host-paused-restore", "officeReplay": replay_results, "seed": 9001, "producer": record["producer"],
            "receiver": here, "restoreCommitSeq": received["commitSeq"], "bundleSha256": record["bundleSha256"],
            "entityCount": len(entities), "semanticSha256": record["semanticSha256"],
            "tamperRefused": True, "restoredPaused": True, "freshGrantsRequired": True, **transfer}


def restore(args, origin, secret, session_id, mcp, state, specs, directory, record, *, surface=None):
    from transfer_surface import product_command, receipt_query
    database = state / "t3/userdata/statev2.sqlite"
    def native_branches():
        with contextlib.closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
            return {row[0] for row in db.execute("SELECT branch FROM sobol_control_branches")}

    by_op = {row["operation"]: row for row in specs}
    def name(op):
        return by_op[op]["mcpName"]
    def read(op, scope, point=None):
        return mcp.call(name(op), {"scope": scope, "args": {}, "readPoint": point or {"mode": "live"}})
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with owner_browser(args, origin, secret, bootstrap_only=True) as browser:
        destination = receive(browser)["scope"]
        if browser.wait(timeout=30):
            raise RuntimeError("receiver bootstrap browser did not close normally")
    owner = administrative_token(origin, secret, http)
    rights = sorted({by_op[k]["neededPermission"] for k in ("branches.list", "organization.get", "operation.get", "state.restore")})
    policy = change_grant(origin, owner, http, session_id, destination, 1, "control.grant", rights)["policyRevision"]
    portable = args.kit / "generation/tools/portable.py"
    def stage(path, check, expected=record["bundleSha256"]):
        return subprocess.run(["python3", "-I", portable, "receive", path, expected,
                               state / "artifacts.git", state / "manifests", json.dumps(destination)],
                              check=check, capture_output=True, text=True, timeout=75)
    bundle = directory / "portable.json"
    branches_before = {row["id"] for row in read("branches.list", destination)["data"]["items"]}
    manifests_before = {p.name for p in (state / "manifests").iterdir()}
    initial_native = native_branches()
    if surface:
        args.before_restore_branches = initial_native
    denials = []
    def reject_restore(fault, digest, **facts):
        ref = {"id":"manifest-"+digest,"digest":"sha256:"+digest}
        def reject(payload):
            assert_denied(mcp,name("state.restore"),payload,"MANIFEST_INVALID")
        _, invalid = product_command(surface,"S14","state.restore",destination,
                {"manifestRef":ref,"expectedManifestDigest":ref["digest"],"name":"Invalid "+fault,"initialState":"paused"},
                lambda: branch_expected(read,destination),reject,expected_error="MANIFEST_INVALID")
        query = {"scope":destination,"readPoint":{"mode":"live"},"args":{"requestId":invalid["requestId"]}}
        if surface:
            response = receipt_query(surface,query)
        else:
            from native_mcp import Mcp
            observer = Mcp(origin,mcp.token)
            observer.initialize()
            response = observer.call(name("operation.get"),query)
        denied = response["data"]["receipt"]
        if (denied["status"] != "rejected" or denied["error"]["code"] != "MANIFEST_INVALID"
                or denied["resultRef"] is not None or denied["requestId"] != invalid["requestId"]
                or native_branches() != initial_native):
            raise AssertionError("damaged transfer must yield a retained denial and publish no native branch")
        denials.append({"fault":fault,"bundleSha256":digest,"receipt":denied,"publishedInvalidTargets":0,**facts})
    # A one-byte-different archive must be rejected even though the evidence file arrived intact.
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "corrupt.json"
        shutil.copyfile(bundle, bad)
        with bad.open("r+b") as f:
            old = f.read(1)
            f.seek(0)
            f.write(bytes([old[0] ^ 1]))
        rejected = stage(bad, False)
        if rejected.returncode != 2 or "wrong received bundle digest" not in rejected.stderr:
            raise AssertionError("corrupt portable archive did not fail its transport digest check")
        if args.rendezvous:
            reject_restore("flip_byte",file_sha(bad),transportObservation=rejected.stderr.strip())
            # Re-pin the outer digest so the packaged verifier must walk the
            # native Git closure and identify the missing transitive object.
            incomplete = json.loads(bundle.read_bytes())
            roots = {r["oid"] for e in incomplete["snapshot"]["entities"] for r in e["refs"]}
            transitive = next((item for item in incomplete["objects"] if item["oid"] not in roots), None)
            if not transitive:
                raise AssertionError("full cold cut supplied no transitive Git object to challenge")
            incomplete["objects"].remove(transitive)
            damaged = Path(tmp) / "incomplete.json"
            damaged.write_bytes(canonical(incomplete))
            incomplete_digest = file_sha(damaged)
            rejected = stage(damaged, False, incomplete_digest)
            if rejected.returncode != 2 or "bundle is missing a required Git object" not in rejected.stderr:
                raise AssertionError("receiver did not reject the incomplete transitive Git closure")
            reject_restore("remove_transitive_git_object",incomplete_digest,removedGitObject=transitive["oid"],
                           objectType=transitive["type"],transportObservation=rejected.stderr.strip())
    if ({p.name for p in (state/"manifests").iterdir()} != manifests_before or
            {row["id"] for row in read("branches.list", destination)["data"]["items"]} != branches_before):
        raise AssertionError("rejected transfer published a manifest, recipient ticket or target branch")
    if args.rendezvous:
        args.verified.append({"phase":"incomplete-closure-refused","scenarioId":"E2E-03","stepId":"S14",
                              "surface":surface.variant if surface else "mcp", "coverage":"operation_and_assertions",
                              "receipt":denials[-1]["receipt"],"faults":denials,"publishedInvalidTargets":0,
                              "bundleSha256":incomplete_digest,"removedGitObject":transitive["oid"],"objectType":transitive["type"]})
    approved = json.loads(stage(bundle, True).stdout)
    reference = approved["manifestRef"]
    if reference["digest"] != "sha256:" + record["bundleSha256"]:
        raise AssertionError("receiving product staged a different portable manifest")
    received, command = product_command(surface,"S15","state.restore",destination,
            {"manifestRef":reference,"expectedManifestDigest":reference["digest"],"name":"Recovered 9001","initialState":"paused"},
            lambda: branch_expected(read,destination),lambda payload:mcp.call(name("state.restore"),payload))
    # A transport retry reuses the original native input (including Office's
    # generated identifier). It must return the very same persisted receipt.
    if surface and surface.variant != "mcp":
        repeated = surface.owner_call("Command","state.restore",command)
    else:
        repeated = mcp.call(name("state.restore"),command)
    if received["status"] != "succeeded" or repeated != received:
        raise AssertionError("receiving installation did not idempotently restore the verified manifest")
    target = received["resultRef"]["scope"]
    assert_denied(mcp, name("organization.get"), {"scope": target, "args": {}, "readPoint": {"mode": "live"}}, "FORBIDDEN")
    def owner_read(op, scope, point=None, page=None):
        query = {"scope": scope, "args": {}, "readPoint": point or {"mode": "live"}}
        if page:
            query["page"] = page
        return rendezvous.owner_rpc(args, origin, secret, "Query", op, query)
    at = {"mode": "at", "branchId": target["branchId"], "commitSeq": received["commitSeq"]}
    entities = public_snapshot(owner_read, target, at)
    if len(entities) != record["entityCount"] or semantic_digest(entities) != record["semanticSha256"]:
        raise AssertionError("restored organization changed origins, relationships, types or titles")
    # The public map is paged and intentionally projects display fields. The
    # owner-visible native graph also exposes all frozen relations and Git refs.
    archived = json.loads(bundle.read_bytes())["snapshot"]
    restored = owner_command(origin, owner, http, {"op": "view", "branch": target["branchId"],
                             "root": None, "scope": "subtree", "at": received["resultRef"]["branchRevision"]})
    if restored["namespace"] == archived["sourceId"] or restored["branch"] != target["branchId"]:
        raise AssertionError("receiver retained the source namespace or viewed a different branch")
    expected_graph = portable_relations(archived["entities"], rendered=False)
    actual_graph = portable_relations(restored["entities"], rendered=True)
    if actual_graph != expected_graph:
        raise AssertionError("restored organization changed a frozen origin, parent, link or object reference")
    branch = next(x for x in owner_read("branches.list", target)["data"]["items"] if x["id"] == target["branchId"])
    groups = owner_read("resources.get", target)["data"]["groups"]
    if branch["executionState"] != "paused" or groups:
        raise AssertionError("restored branch is executing or has spend authority")
    counts = verify_inactive_branch(database, target)
    args.verified.append({"phase": "restored-native-semantic-graph", "scenarioId":"E2E-03", "stepId":"S15", "surface":surface.variant if surface else "mcp",
                          "coverage":"operation_and_assertions", "receipt":received, "entities": len(actual_graph),
                          "links": sum(len(row["links"]) for row in actual_graph.values()),
                          "objectReferences": sum(len(row["refs"]) for row in actual_graph.values()),
                          "graphSha256": hashlib.sha256(canonical(actual_graph)).hexdigest(),
                          "branchRevision": restored["at"], "authorityCounts":counts,
                          "executionState":branch["executionState"], "resourceGroups": len(groups)})
    return target, received, entities, owner, http, owner_read, destination
