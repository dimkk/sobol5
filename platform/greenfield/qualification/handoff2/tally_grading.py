"""Independent observer of the two-client tally; signing keys belong to the reviewer."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

GOOD = b"hits[hit[1]] = (hits[hit[1]] ?? 0) + 1;"
BAD = GOOD.replace(b"+ 1;", b"+ 2;")
SHA = re.compile(r"[a-f0-9]{64}")
FIELDS = {"workOrderId", "generation", "runId", "attemptId", "threadId", "nativeSessionId"}


def sha(value):
    return hashlib.sha256(value).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def grade(artifact, source, directory, node, dependencies, chromium, encoding):
    good = source.read_bytes()
    if good.count(GOOD) != 1 or BAD in good:
        raise ValueError("the independently frozen source changed its controlled defect position")
    source_spec = {"encoding": encoding, "artifactSha256": sha(artifact.read_bytes()), "cleanSourceSha256": sha(good),
                   "defectSourceSha256": sha(good.replace(GOOD, BAD))}
    directory.mkdir(parents=True, exist_ok=False)
    manifest = directory / "input.json"
    manifest.write_bytes(canonical(source_spec))
    subprocess.run([node, Path(__file__).with_name("tally_grader.mjs"), dependencies, chromium,
                    artifact, manifest, directory], check=True, timeout=75)
    observation = json.loads((directory / "observed.json").read_bytes())
    png = (directory / "tally.png").read_bytes()
    if (sha(png) != observation["evidence"]["viewportSha256"] or not png.startswith(b"\x89PNG\r\n\x1a\n")
            or observation["evidence"]["artifactSha256"] != source_spec["artifactSha256"]):
        raise ValueError("captured grader output differs from the physical artifact or screenshot")
    return observation, png


def sign(observation, png, native, key, destination):
    producer, reviewer, binding = (native[k] for k in ("producer", "reviewer", "binding"))
    for witness in (producer, reviewer):
        if (set(witness) != FIELDS or type(witness["generation"]) is not int or witness["generation"] < 1
                or any(not isinstance(witness[k], str) or not witness[k] for k in FIELDS - {"generation"})):
            raise ValueError("missing native reviewer or producer identity")
    if (any(producer[k] == reviewer[k] for k in FIELDS - {"generation"})
            or set(binding) != {"workOrderId","generation","input","criteria","plan","artifact"}
            or binding["workOrderId"] != producer["workOrderId"] or binding["generation"] != producer["generation"]
            or binding["artifact"] != observation["evidence"]["artifactSha256"]
            or any(not SHA.fullmatch(binding[k]) for k in ("input","criteria","plan","artifact"))):
        raise ValueError("independent native identities or exact physical binding disagree")
    evidence = {**observation["evidence"], "producer": producer, "reviewer": reviewer}
    if observation["decision"] == "repair":
        # git hash-object without -w determines the ordinary uncompressed blob ID. The
        # receiving staging operation must pin those same actual screenshot bytes.
        oid = subprocess.check_output(["git", "hash-object", "--stdin"], input=png).decode().strip()
        evidence["repair"] = {"assets": [{"name":"defect.png", "oid":oid, "digest":"sha256:" + sha(png), "mediaType":"image/png"}]}
    body = {"format":"sobol.verdict.v1","binding":binding,"decision":observation["decision"],"evidence":evidence}
    body_path = destination / "signed-body.json"
    body_path.write_bytes(canonical(body))
    signature = subprocess.check_output(["openssl","pkeyutl","-sign","-inkey",key,"-rawin","-in",body_path])
    signed = {"body":body,"signature":base64.b64encode(signature).decode()}
    with (destination / "verdict.json").open("xb") as out:
        out.write(canonical(signed))
    public = subprocess.check_output(["openssl","pkey","-in",key,"-pubout","-outform","DER"])
    return {"receiptSha256":sha(canonical(signed)),"reviewerKeySha256":sha(public),"decision":body["decision"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--source-oracle", type=Path, required=True)
    parser.add_argument("--node", type=Path, required=True)
    parser.add_argument("--chromium", type=Path, required=True)
    parser.add_argument("--playwright-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--encoding", choices=["raw-source","sobol.snapshot.v1"], default="raw-source")
    parser.add_argument("--native", type=Path)
    parser.add_argument("--private-key", type=Path)
    options = parser.parse_args()
    observed, png = grade(options.artifact, options.source_oracle, options.output, options.node,
                          options.playwright_root, options.chromium, options.encoding)
    if options.native or options.private_key:
        if not options.native or not options.private_key:
            parser.error("--native and --private-key must both be supplied for independent signing")
        print(json.dumps(sign(observed,png,json.loads(options.native.read_bytes()),options.private_key,options.output)))
    else:
        print(json.dumps({"decision":observed["decision"],"scope":"frozen-grader-control","artifact":observed["evidence"]["artifactSha256"]}))
