"""Independent producer and receiver of the installed product's portable state."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request

from office_mcp_scenario import administrative_token, assert_denied, change_grant, owner_browser, receive, request_id
from native_mcp import NoRedirect


def file_sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as inp:
        while block := inp.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def semantic_digest(entities):
    origins = {e["id"]: e["originId"] for e in entities}
    if len(origins) != len(entities) or len(set(origins.values())) != len(entities) or None in origins.values():
        raise AssertionError("missing or duplicated retained semantic origins")
    rows = [{"origin": e["originId"], "parentOrigin": origins[e["parentId"]] if e["parentId"] is not None else None,
             "kind": e["kind"], "role": e["role"], "title": e["title"]} for e in entities]
    return hashlib.sha256(canonical(sorted(rows, key=lambda row: row["origin"]))).hexdigest()


def machine(origin):
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with http.open(origin + "/.well-known/t3/environment", timeout=15) as response:
        descriptor = json.load(response)
    environment = descriptor.get("environmentId") or descriptor.get("id")
    if not isinstance(environment, str) or not environment:
        raise AssertionError("native environment descriptor lacks an installation identity")
    return {"bootSha256": hashlib.sha256(Path("/proc/sys/kernel/random/boot_id").read_bytes().strip()).hexdigest(),
            "installationSha256": hashlib.sha256(environment.encode()).hexdigest()}


def branch_expected(read, scope):
    snapshot = read("organization.get", scope)
    branch = next(b for b in read("branches.list", scope)["data"]["items"] if b["id"] == scope["branchId"])
    return {"branchRevision": snapshot["readPoint"]["branchRevision"], "policyRevision": branch["policyRevision"],
            "activationGeneration": branch["activationGeneration"]}


def public_snapshot(read, scope, point):
    snapshot = read("organization.get", scope, point)
    if snapshot["page"]["hasMore"]:
        raise AssertionError("fixture snapshot exceeds the verifier page, refusing an incomplete closure")
    return snapshot["data"]["entities"]


def create_export(args, origin, mcp, state, scope, name, read, crash_and_restart):
    from native_mcp import Mcp
    destination = args.transport_out
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    cut = read("organization.get", scope)["readPoint"]
    at = {"mode": "at", "branchId": scope["branchId"], "commitSeq": cut["commitSeq"]}
    entities = public_snapshot(read, scope, at)
    ckpt = mcp.call(name("checkpoint.create"), {"scope": scope, "expected": branch_expected(read, scope),
          "requestId": request_id(), "args": {"fromReadPoint": at, "continuation": "portable",
          "closureRequired": True, "label": "Physical host handover 9001"}})
    point = {k: ckpt["resultRef"][k] for k in ("id", "digest")}
    command = {"scope": scope, "requestId": request_id(), "expected": branch_expected(read, scope),
               "args": {"checkpointRef": point, "format": "sobol.portable.v1", "includeAssetClosure": True}}
    receipt = mcp.call(name("state.export"), command)
    ref = receipt["resultRef"]
    if receipt["status"] != "succeeded" or ref["kind"] != "manifest" or not re.fullmatch(r"manifest-[0-9a-f]{64}", ref["id"]):
        raise AssertionError("state.export did not publish a digest-addressed portable manifest")
    sha = ref["id"].removeprefix("manifest-")
    path = state / "manifests" / (ref["id"] + ".json")
    if path.is_symlink() or ref["digest"] != "sha256:" + sha or file_sha(path) != sha:
        raise AssertionError("owner-visible portable bytes differ from the native MCP receipt")
    crash_and_restart()
    restored = Mcp(origin, mcp.token)
    restored.initialize()
    retained = restored.call(name("operation.get"), {"scope": scope, "args": {"requestId": command["requestId"]},
                             "readPoint": {"mode": "live"}})
    if retained["data"]["receipt"] != receipt or file_sha(path) != sha:
        raise AssertionError("physical donor crash lost acknowledged export or receipt")
    shutil.copyfile(path, destination / "portable.json")
    manifest = {"schema": "sobol.independent-portable-transfer.v1", "seed": 9001,
                "runtimeSha256": args.runtime_sha256, "generation": args.generation,
                "producer": machine(origin), "bundleSha256": sha, "semanticSha256": semantic_digest(entities),
                "entityCount": len(entities), "checkpoint": point, "cut": cut,
                "exportOperation": receipt["operationId"], "exportCommitSeq": receipt["commitSeq"]}
    output = destination / "manifest.json"
    output.write_bytes(canonical(manifest))
    with tempfile.TemporaryDirectory() as private:
        key = Path(private) / "receipt-signing-key"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", key], check=True)
        subprocess.run(["openssl", "pkey", "-in", key, "-pubout", "-out", destination / "signer.pem"], check=True)
        subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", key, "-rawin", "-in", output,
                        "-out", destination / "signature.bin"], check=True)
    return {"phase": "source-export-survived-sigkill", "bundleSha256": sha,
            "manifestSha256": file_sha(output), "signerSha256": file_sha(destination / "signer.pem"),
            "entityCount": len(entities), "semanticSha256": manifest["semanticSha256"]}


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
    directory = args.transport_in
    record, here = verify_transport(directory, args.manifest_sha256, args.signer_sha256, args, origin)
    args.verified.append({"phase": "separate-machine-trust", **here, "digest": record["bundleSha256"]})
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
    rights = sorted({by_op[k]["neededPermission"] for k in ("branches.list", "organization.get", "state.restore")})
    policy = change_grant(origin, owner, http, session_id, destination, 1, "control.grant", rights)["policyRevision"]
    portable = args.kit / "generation/tools/portable.py"
    def stage(path, check):
        return subprocess.run(["python3", "-I", portable, "receive", path, record["bundleSha256"],
                               state / "artifacts.git", state / "manifests", json.dumps(destination)],
                              check=check, capture_output=True, text=True, timeout=75)
    bundle = directory / "portable.json"
    # A one-byte-different archive must be rejected even though the evidence file arrived intact.
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "corrupt.json"
        shutil.copyfile(bundle, bad)
        with bad.open("r+b") as f:
            old = f.read(1)
            f.seek(0)
            f.write(bytes([old[0] ^ 1]))
        if stage(bad, False).returncode == 0:
            raise AssertionError("corrupt portable archive was admitted")
    approved = json.loads(stage(bundle, True).stdout)
    reference = approved["manifestRef"]
    if reference["digest"] != "sha256:" + record["bundleSha256"]:
        raise AssertionError("receiving product staged a different portable manifest")
    command = {"scope": destination, "requestId": request_id(), "expected": branch_expected(read, destination),
               "args": {"manifestRef": reference, "expectedManifestDigest": reference["digest"],
                        "name": "Recovered 9001", "initialState": "paused"}}
    received = mcp.call(name("state.restore"), command)
    if received["status"] != "succeeded" or mcp.call(name("state.restore"), command) != received:
        raise AssertionError("receiving installation did not idempotently restore the verified manifest")
    target = received["resultRef"]["scope"]
    assert_denied(mcp, name("organization.get"), {"scope": target, "args": {}, "readPoint": {"mode": "live"}}, "FORBIDDEN")
    change_grant(origin, owner, http, session_id, target, policy, "control.grant",
                 sorted({by_op[x]["neededPermission"] for x in ("organization.get", "branches.list", "resources.get")}))
    at = {"mode": "at", "branchId": target["branchId"], "commitSeq": received["commitSeq"]}
    entities = public_snapshot(read, target, at)
    if len(entities) != record["entityCount"] or semantic_digest(entities) != record["semanticSha256"]:
        raise AssertionError("restored organization changed origins, relationships, types or titles")
    branch = next(x for x in read("branches.list", target)["data"]["items"] if x["id"] == target["branchId"])
    if branch["executionState"] != "paused" or read("resources.get", target)["data"]["groups"]:
        raise AssertionError("restored branch is executing or has spend authority")
    replay = {"scope": target, "commitSeq": received["commitSeq"],
              "entities": [{"id": e["id"], "title": e["title"]} for e in entities]}
    with owner_browser(args, origin, secret, restored=replay) as viewer:
        rendered = receive(viewer)
        if viewer.wait(timeout=30) or rendered["readPoint"] != received["commitSeq"]:
            raise AssertionError("restored UI could not retain the authenticated read point")
    return {"scope": "installed-distinct-host-paused-restore", "officeReplay": rendered, "seed": 9001, "producer": record["producer"],
            "receiver": here, "restoreCommitSeq": received["commitSeq"], "bundleSha256": record["bundleSha256"],
            "entityCount": len(entities), "semanticSha256": record["semanticSha256"],
            "tamperRefused": True, "restoredPaused": True, "freshGrantsRequired": True}
