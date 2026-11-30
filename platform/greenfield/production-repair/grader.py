"""Replay frozen shared tally source using two separate Chromium clients in a fresh worker."""
import argparse
import base64
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import re
import subprocess
import sys
import uuid

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent
sys.path[:0] = [str(PACKAGE / "acceptance"), str(PACKAGE / "worker"), str(PACKAGE / "native-smoke")]
import freeze
import verify
import smoke
import worker_probe
from contract import BRIEF, CRITERIA, PLAN_DIGEST, PORT, URL


def snapshot_source(store, digest):
    if not verify.HASH.fullmatch(digest):
        raise ValueError("invalid artifact digest")
    path = Path(store) / (digest + ".json")
    if path.is_symlink() or path.stat().st_size > freeze.MAX_BYTES:
        raise ValueError("invalid frozen tally envelope")
    data = path.read_bytes()
    if freeze.sha(data) != digest:
        raise ValueError("frozen tally digest mismatch")
    artifact = json.loads(data)
    if artifact.get("format") != "sobol.snapshot.v1" or set(artifact["entries"]) != {"app.mjs"}:
        raise ValueError("only one declared application entry is supported")
    entry = artifact["entries"]["app.mjs"]
    if entry["type"] != "file" or entry["executable"] is not False:
        raise ValueError("invalid application entry")
    return base64.b64decode(entry["base64"], validate=True).decode()


def stage(binding, contents, target):
    if target not in ("app.mjs", "/state/sobol-feedback.json"):
        raise ValueError("unsupported fixture destination")
    worker_probe.cli("exec", *binding, "--", "/bin/sh", "-ec", 'cat > "$1"', "stage", target, stdin=contents)


@contextmanager
def server(binding):
    args = [*smoke.CLI, "exec", *binding, "--", "node", "app.mjs", "/state/score.json", str(PORT)]
    with smoke.child(args) as process:
        if int(smoke.line(process)) != PORT:
            raise RuntimeError("tally did not bind the expected port")
        yield


def read(browser, players):
    browser.call("browser_wait_for", text=f"Players {players} | Hits")
    content = browser.call("browser_snapshot")
    value = "\n".join(x["text"] for x in content if x["type"] == "text")
    match = re.search(r"Player ([0-9a-f-]{36}) \| Players (\d+) \| Hits (\d+)", value)
    if not match or int(match[2]) != players:
        raise ValueError("shared tally DOM lacks the expected state")
    return match[1], int(match[3])


def decision(e):
    if (e["clickTotals"] == CRITERIA["clickTotals"] and e["beforeRestart"] == CRITERIA["afterRestart"]
            and e["afterRestart"] == CRITERIA["afterRestart"] and e["identitiesDistinct"]
            and e["identitiesStable"] and e["viewportChanged"]):
        return "accepted"
    return "repair"


def grade(store, digest, work_order, key, plan=PLAN_DIGEST):
    source = snapshot_source(store, digest)
    with worker_probe.isolated("verify-" + uuid.uuid4().hex) as binding, ExitStack() as stack:
        stage(binding, source, "app.mjs")
        clients = [smoke.MCP(stack.enter_context(smoke.child([*smoke.CLI, "browser", *binding]))) for _ in range(2)]
        with server(binding):
            for client in clients:
                client.call("browser_navigate", url=URL)
            identities = [read(client, 0)[0] for client in clients]
            initial = clients[0].screenshot()
            clicks = []
            for players, client in enumerate(clients, 1):
                client.call("browser_mouse_click_xy", x=40, y=40)
                clicks.append(read(client, players)[1])
            before = []
            for client in clients:
                client.call("browser_navigate", url=URL)
                before.append(read(client, 2)[1])
            final = clients[0].screenshot()
        with server(binding):
            after = []
            for client in clients:
                client.call("browser_navigate", url=URL)
                after.append(read(client, 2))
    observations = {"clickTotals": clicks, "beforeRestart": before, "afterRestart": [x[1] for x in after],
                    "identitiesDistinct": identities[0] != identities[1], "identitiesStable": identities == [x[0] for x in after],
                    "viewportChanged": initial["sha256"] != final["sha256"]}
    body = {"format": "sobol.tally-verdict.v1", "binding": {
        "workOrderId": work_order, "generation": 1, "artifact": digest, "input": freeze.sha(BRIEF.encode()),
        "criteria": freeze.sha(freeze.canonical(CRITERIA)), "plan": plan},
        "evidence": observations, "decision": decision(observations)}
    return {"body": body, "signature": base64.b64encode(verify.openssl(freeze.canonical(body), key)).decode()}


def verify_receipt(receipt, key, order, digest, plan=PLAN_DIGEST):
    body = receipt["body"]
    verify.openssl(freeze.canonical(body), key, base64.b64decode(receipt["signature"], validate=True))
    if (body.get("format") != "sobol.tally-verdict.v1" or body["binding"] !=
        {"workOrderId": order, "generation": 1, "artifact": digest, "input": freeze.sha(BRIEF.encode()),
         "criteria": freeze.sha(freeze.canonical(CRITERIA)), "plan": plan}
        or decision(body["evidence"]) != body["decision"]):
        raise ValueError("stale or inconsistent tally receipt")
    return body["decision"]


def keys(path):
    secret, public = path / "grader-key.pem", path / "grader-public.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(secret)], check=True)
    subprocess.run(["openssl", "pkey", "-in", str(secret), "-pubout", "-out", str(public)], check=True)
    return secret, public


def check_native(manifest, native, before, after, lock):
    repair = native.get("repair", {})
    binding = native.get("binding", {})
    if (native.get("status") != "PASS" or native.get("scope") != "native-a2-repair-turn"
        or native.get("sources", {}).get("candidateLockSHA256") != lock
        or native.get("executables", {}).get("t3", {}).get("type") != "node-bundle"
        or native.get("executables", {}).get("opencode", {}).get("type") != "compiled-binary"
        or manifest.get("format") != "sobol.repair-trial.v1" or manifest["before"] == manifest["after"]
        or repair.get("workOrderId") != manifest["workOrderId"] or repair.get("generation") != 1
        or repair.get("signedFailureInNativeRequest") is not True or not native.get("browserImageAtModelBoundary")
        or not native.get("plan", {}).get("receiptAndEvent") or native["plan"].get("digest") != PLAN_DIGEST
        or binding.get("criteria_digest") != freeze.sha(freeze.canonical(CRITERIA))
        or binding.get("artifact_digest") != manifest["before"] or repair.get("acceptedArtifact") != manifest["after"]
        or before != repair.get("before") or after != repair.get("after")
        or before["binding"]["artifact"] != manifest["before"] or after["binding"]["artifact"] != manifest["after"]):
        raise ValueError("bundle differs from the separate compiled-native receipt or checked-out source lock")


def replay(bundle, output, native_path, require_graph=False, expect_open_weight=False, expect_scoped_edit=False, expected_model=None):
    import tempfile
    manifest = json.loads((bundle / "manifest.json").read_bytes())
    before, after = [json.loads((bundle / (name + ".json")).read_bytes())["body"] for name in ("before", "after")]
    native = json.loads(native_path.read_bytes())
    real = native.get("scope") == "native-open-weight-tally"
    if (expect_open_weight or expect_scoped_edit) and not real:
        raise ValueError("the required native open-weight execution receipt is missing")
    if real:
        from open_weight import MODEL, check_native as check_real
        check_real(manifest, native, before, after, freeze.sha((PACKAGE / "candidate.lock.json").read_bytes()), expected_model or MODEL)
        if expect_scoped_edit or native.get("inference",{}).get("editMode")=="scoped-line-cas-v1":
            from open_weight import verify_scoped_source
            verify_scoped_source(bundle,manifest,native)
    else:
        check_native(manifest, native, before, after, freeze.sha((PACKAGE / "candidate.lock.json").read_bytes()))
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    graph = None
    if require_graph and not native.get("repair",{}).get("organizationReceiptDigest"):
        raise ValueError("required native organization receipt missing")
    if native.get("repair",{}).get("organizationReceiptDigest"):
        from graph_product import verify_public
        graph = verify_public(bundle, native)
    with tempfile.TemporaryDirectory() as private:
        secret, public = keys(Path(private))
        for name, expected in (("before", "repair"), ("after", "accepted")):
            digest = manifest[name]
            old = json.loads((bundle / (name + ".json")).read_bytes())
            plan = native["plan"]["digest"] if real and name == "after" else PLAN_DIGEST
            if verify_receipt(old, bundle / "producer-grader-public.pem", manifest["workOrderId"], digest, plan) != expected:
                raise ValueError("previous verdict mismatches the frozen tuple")
            receipt = grade(bundle / "store", digest, manifest["workOrderId"], secret, plan)
            if verify_receipt(receipt, public, manifest["workOrderId"], digest, plan) != expected or receipt["body"] != old["body"]:
                raise ValueError("independent replay disagrees with the frozen observations")
            freeze.publish_once(output / (name + ".json"), freeze.canonical(receipt))
        if graph:
            envelope = {"format":"sobol.independent.graph-product.v1","checkpoint":graph["checkpoint"],
                        "nativeReceipt":freeze.sha(native_path.read_bytes()),"organizationReceipt":native["repair"]["organizationReceiptDigest"],
                        "artifact":graph["artifact"],"frozenArtifact":graph["frozenArtifact"],
                        "planDigest":graph["planDigest"],"decisionMode":graph["transfer"]["decisionMode"]}
            signed = {"body":envelope,"signature":base64.b64encode(verify.openssl(freeze.canonical(envelope),secret)).decode()}
            freeze.publish_once(output / "organization.json",freeze.canonical(signed))
        freeze.publish_once(output / "independent-public.pem", public.read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("new_output", type=Path)
    parser.add_argument("native_receipt", type=Path, help="receipt from the separate native job output")
    parser.add_argument("--inspect-incomplete", action="store_true", help="regrade frozen bytes of a failed real run; emits a diagnostic verdict only")
    parser.add_argument("--expect-scoped-edit", action="store_true", help="also replay the model-authored bounded edit against the exact committed source bytes")
    parser.add_argument("--expect-open-weight", action="store_true", help="accept only pinned real CPU-model physical evidence")
    parser.add_argument("--require-graph", action="store_true", help="require the graph-owned product, fork and verified transfer evidence")
    from open_weight import MODEL, MODELS
    parser.add_argument("--require-model",choices=MODELS,default=MODEL)
    args = parser.parse_args()
    if args.require_model!=MODEL and not (args.expect_scoped_edit and args.expect_open_weight):
        parser.error("the 4B trial requires the scoped editor and the native CPU model")
    if args.inspect_incomplete:
        if not args.expect_open_weight or args.require_graph:
            parser.error("--inspect-incomplete requires --expect-open-weight and a failed product run")
        from open_weight import inspect_incomplete
        inspect_incomplete(args.bundle, args.new_output, args.native_receipt, args.expect_scoped_edit, args.require_model)
    else:
        replay(args.bundle, args.new_output, args.native_receipt, args.require_graph, args.expect_open_weight, args.expect_scoped_edit, args.require_model)
