"""Detached checks on the original public bytes produced by installed repair graders."""
import base64
import hashlib
import json
import re
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

HEX = re.compile(r"[a-f0-9]{64}")
GIT = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
NATIVE = {"workOrderId", "threadId", "runId", "attemptId", "nativeSessionId", "generation"}
GOOD_INCREMENT = b"hits[hit[1]] = (hits[hit[1]] ?? 0) + 1;"
BAD_INCREMENT = GOOD_INCREMENT.replace(b"+ 1;", b"+ 2;")


def require(value, reason):
    if not value:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def parse(raw):
    def unique(pairs):
        obj = {}
        for k, v in pairs:
            require(k not in obj, "duplicate JSON field")
            obj[k] = v
        return obj
    return json.loads(raw, object_pairs_hook=unique)


def git_blob(raw, oid):
    require(isinstance(oid, str) and GIT.fullmatch(oid), "invalid Git blob identifier")
    actual = hashlib.new("sha1" if len(oid) == 40 else "sha256",
                         b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    require(actual == oid, "stored bytes differ from their Git blob")


class Originals:
    """Copy only expected public files and record their paths and exact bytes, including partial worlds."""

    def __init__(self, variant, root, cache):
        self.root, self.variant = root, variant
        self.blobs = cache / "blobs"
        self.blobs.mkdir(parents=True, exist_ok=True)
        self.entries = {}

    def read(self, name):
        path = self.root / name
        require(not Path(name).is_absolute() and ".." not in Path(name).parts and
                path.resolve().is_relative_to(self.root.resolve()), "unsafe public evidence path")
        require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 32 << 20,
                "missing or oversized original " + name)
        data = path.read_bytes()
        self.entries[name] = {"sha256": self.cache(data), "bytes": len(data)}
        return data

    def cache(self, data):
        digest = sha(data)
        destination = self.blobs / digest
        if not destination.exists():
            with destination.open("xb") as f:
                f.write(data)
        return digest

    def json(self, name):
        return parse(self.read(name))

    def retained(self, entry):
        name = entry["path"]
        require(re.fullmatch(r"repair-artifacts/[0-9a-f]{64}\.(mjs|py|png|json)", name) and
                Path(name).stem == entry["sha256"], "unexpected retained object name")
        raw = self.read("public/" + name)
        require(sha(raw) == entry["sha256"] and len(raw) == entry["size"], "retained file digest or size differs")
        git_blob(raw, entry["gitOid"])
        return raw


def png(raw, size=None):
    require(raw.startswith(b"\x89PNG\r\n\x1a\n"), "missing PNG signature")
    at, image, header, ended = 8, bytearray(), None, False
    while at < len(raw):
        require(at + 12 <= len(raw), "truncated PNG")
        length, kind = struct.unpack_from(">I4s", raw, at)
        stop = at + 8 + length
        require(stop + 4 <= len(raw) and not ended, "truncated or trailing PNG data")
        chunk = raw[at+8:stop]
        require(zlib.crc32(kind + chunk) == struct.unpack_from(">I", raw, stop)[0], "PNG checksum mismatch")
        if header is None:
            require(kind == b"IHDR" and length == 13, "invalid PNG header")
            header = struct.unpack(">IIBBBBB", chunk)
        elif kind == b"IHDR":
            raise ValueError("repeated PNG header")
        elif kind == b"IDAT":
            image.extend(chunk)
        elif kind == b"IEND":
            require(length == 0, "invalid PNG terminator")
            ended = True
        at = stop + 4
    require(ended and header and image, "incomplete PNG")
    width, height, depth, colour, compression, filtering, interlace = header
    require(0 < width <= 4096 and 0 < height <= 4096 and depth == 8 and colour in (2, 6)
            and (compression, filtering, interlace) == (0, 0, 0) and (not size or (width, height) == size),
            "unexpected browser PNG geometry")
    stride = width * (3 if colour == 2 else 4) + 1
    limit = height * stride
    inflater = zlib.decompressobj()
    pixels = inflater.decompress(image, limit + 1)
    require(inflater.eof and not inflater.unused_data and not inflater.unconsumed_tail and len(pixels) == limit
            and all(pixels[i] <= 4 for i in range(0, limit, stride)), "invalid PNG raster")
    return width, height


def browser_outcome(observed, screenshot, artifact, clean, verdict):
    require(clean.count(GOOD_INCREMENT) == 1 and BAD_INCREMENT not in clean, "unknown frozen increment")
    expected = clean if verdict == "accepted" else clean.replace(GOOD_INCREMENT, BAD_INCREMENT)
    require(artifact == expected, "grader executed different program bytes")
    e = observed["evidence"]
    totals = [1, 2] if verdict == "accepted" else [2, 4]
    png(screenshot, (640, 360))
    require(observed["decision"] == verdict and e["sourceSha256"] == e["artifactSha256"] == sha(artifact)
            and e["viewportSha256"] == sha(screenshot) and HEX.fullmatch(e["pristineViewportSha256"])
            and e["pristineViewportSha256"] != e["viewportSha256"] and e["clickTotals"] == totals
            and e["beforeRestart"] == e["afterRestart"] == [totals[-1]] * 2
            and all(e[k] is True for k in ("identitiesDistinct", "identitiesStable", "viewportChanged"))
            and 0 < int(e["durationNs"]) < 75_000_000_000, "physical two-client or process-restart observation differs")


def verify_ed25519(pem, body, signature):
    with tempfile.TemporaryDirectory() as name:
        path = Path(name)
        (path / "public.pem").write_bytes(pem)
        (path / "body").write_bytes(body)
        (path / "sig").write_bytes(base64.b64decode(signature, validate=True))
        der = subprocess.check_output(["openssl", "pkey", "-pubin", "-in", path / "public.pem", "-outform", "DER"],
                                      stderr=subprocess.DEVNULL)
        require(len(der) == 44 and der[:12] == bytes.fromhex("302a300506032b6570032100"), "different signing algorithm")
        check = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", path / "public.pem",
                                "-rawin", "-in", path / "body", "-sigfile", path / "sig"], capture_output=True)
        require(check.returncode == 0, "invalid independent grader signature")
        return sha(der)


def advisor_bytes(raw, fixture):
    envelope = parse(raw)
    require(set(envelope) == {"body", "signature", "spki"}, "invalid signed advisor definition")
    key = base64.b64decode(envelope["spki"], validate=True)
    expected = {
        "schema":"sobol.advisor-definition.v1", "role":"advisor",
        "authorityProfile":fixture["authorityProfiles"]["advisor"],
        "node":next(n for n in fixture["organization"]["nodes"] if n["alias"] == "advisor"),
        "source":{"fixtureId":fixture["fixtureId"], "schemaVersion":fixture["schemaVersion"],
                  "seed":fixture["seed"]["default"],
                  "fixtureSha256":"0bbcc3818b6ac024926ec29b757cb053c9d4f8b29eaf413bcfa41f2336af9ca2"},
    }
    require(envelope["body"] == expected and sha(key) ==
            "abdc55db4d9f535db1689dfef74dcbc6cb5bda027fcb43fb74804d8e2bd2c967", "untrusted advisor identity or frozen role")
    pem = b"-----BEGIN PUBLIC KEY-----\n" + base64.b64encode(key) + b"\n-----END PUBLIC KEY-----\n"
    signer = verify_ed25519(pem, canonical(expected), envelope["signature"])
    require(sha(raw) == "1c40cb48c02be0dd06f5852d0c1fe390130e07d411afd824be492c5c1b04167b",
            "signed definition bytes differ from seed 4387")
    return signer


def imported_advisor(store, assets, bootstrap, operation, terminal, fixture):
    definition = assets["advisorDefinition"]
    blob = definition["blob"]
    raw = store.retained(blob)
    signer = advisor_bytes(raw, fixture)
    ref = {"id":"sobol.definition.git."+blob["gitOid"], "digest":"sha256:"+sha(raw)}
    tree_body = b"100644 advisor-definition.json\x00" + bytes.fromhex(blob["gitOid"])
    tree = hashlib.new("sha1" if len(blob["gitOid"]) == 40 else "sha256",
                       b"tree " + str(len(tree_body)).encode() + b"\x00" + tree_body).hexdigest()
    advisor = bootstrap["advisor"]
    denied = bootstrap["wrongDigest"]
    receipt = bootstrap["receipt"]
    require(definition["ref"] == advisor["definitionRef"] == operation["request"]["args"]["advisorDefinitionRef"] == ref
            and definition["tree"] == tree and blob == advisor["retainedBlob"] and
            definition["signerSha256"] == advisor["signerSha256"] == signer and
            receipt == operation["response"] and receipt["phase"] == "paused"
            and advisor["actualCreator"] == "installation-owner" and type(advisor["grantsAtBootstrap"]) is int
            and advisor["grantsAtBootstrap"] == 0 and denied["status"] == "rejected" and denied["commitSeq"] == 0
            and denied["error"]["code"] == "EVIDENCE_INVALID" and denied["audit"]["actorRef"] == "installation-owner",
            "signed advisor was substituted, reassigned or granted privileges during bootstrap")
    birth = [entry for entry in terminal["nativeBirths"] if entry["key"] == advisor["advisorKey"]]
    require(len(birth) == 1 and birth[0]["revision"] <= receipt["branchRevision"], "missing original advisor birth")
    value = parse(birth[0]["body"])
    meta = parse(value["text"])["officeV1"]
    require(value["key"] == advisor["advisorKey"] and value["parent"] == receipt["resultRef"]["scope"]["organizationId"]
            and meta["role"] == "advisor" and meta["definitionRef"] == ref and
            {"kind":"advisor-definition","oid":blob["gitOid"]} in value["refs"], "advisor birth differs from signed definition")
    return {"sourceSha256":sha(raw), "signerSha256":signer, "tree":tree}


def normalized_screenshot(evidence, raw):
    png(raw, (640, 360))
    ids = evidence["clientIds"]
    require(len(ids) == len(set(ids)) == 2 and all(re.fullmatch(
        r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}", x) for x in ids),
        "two actual different browser client UUIDs are required")
    suffix = " | Players 2 | Hits " + str(evidence["beforeRestart"][0])
    require(evidence["displayedStatus"] == "Player " + ids[0] + suffix and
            evidence["normalizedStatus"] == "Player 00000000-0000-4000-8000-000000000001" + suffix and
            evidence["normalizedViewportSha256"] == sha(raw), "displayed client identity normalization differs")
    return sha(raw)


def grade(store, slot, award, phase, clean):
    verdict = {"a": "repair", "b": "accepted"}[slot]
    folder = "public/grading-" + slot + "/"
    observed = store.json(folder + "observed.json")
    screenshot = store.read(folder + "tally.png")
    artifact = store.read(folder + "artifact.mjs")
    browser_outcome(observed, screenshot, artifact, clean, verdict)
    visual = normalized_screenshot(observed["evidence"], store.read(folder + "tally-normalized.png"))
    require(artifact == store.retained(award["retainedArtifact"]) and phase["retainedArtifact"] == award["retainedArtifact"],
            "product Git artifact differs from separate grader input")
    spec = store.json(folder + "input.json")
    require(spec == {"encoding": "raw-source", "artifactSha256": sha(artifact), "cleanSourceSha256": sha(clean),
                     "defectSourceSha256": sha(clean.replace(GOOD_INCREMENT, BAD_INCREMENT))}, "external grader input differs")
    signed_bytes = store.read(folder + "verdict.json")
    signed = parse(signed_bytes)
    require(store.read("public/reviewer-" + slot + "-verdict.json") == signed_bytes and canonical(signed) == signed_bytes,
            "published independent verdict differs from original")
    body = signed["body"]
    raw = store.read(folder + "signed-body.json")
    require(canonical(body) == raw and body["format"] == "sobol.verdict.v1" and body["decision"] == verdict,
            "canonical signed grader body differs")
    key = verify_ed25519(store.read("public/reviewer-" + slot + ".pub"), raw, signed["signature"])
    evidence, binding = body["evidence"], body["binding"]
    require(all(evidence[k] == v for k, v in observed["evidence"].items()) and body == phase["frozenDecision"]["body"]
            and phase["frozenDecision"] == signed and phase["signerSha256"] == award["verifierSha256"] == key,
            "separate grader and installed signed verification disagree")
    require(set(binding) == {"workOrderId","generation","input","criteria","plan","artifact"} and binding == award["binding"]
            and all(HEX.fullmatch(binding[k]) for k in ("input", "criteria", "plan", "artifact"))
            and binding["artifact"] == sha(artifact) and award["artifactRef"]["digest"] == "sha256:" + sha(artifact)
            and award["criteriaRef"]["digest"] == "sha256:" + binding["criteria"], "signed tuple and installed result differ")
    for person in ("producer", "reviewer"):
        identity = evidence[person]
        require(set(identity) == NATIVE and identity == award[person] and type(identity["generation"]) is int
                and identity["generation"] > 0 and all(identity[k] for k in NATIVE - {"generation"}),
                "unsigned or missing native " + person)
    require(evidence["producer"]["workOrderId"] == binding["workOrderId"] and
            evidence["producer"]["generation"] == binding["generation"] and
            all(evidence["producer"][k] != evidence["reviewer"][k] for k in NATIVE - {"generation"}),
            "producer shares the reviewer's native execution")
    ref = award["evidenceRef"]
    native = award["reviewed"]
    publication = award["receipt"]
    require(ref["id"] and ref["digest"] == "sha256:" + sha(signed_bytes) and phase["signedEvidenceRef"] == ref
            and native["evidenceRef"] == ref and native["producerWorkOrderId"] == binding["workOrderId"]
            and native["reviewWorkOrderId"] == award["reviewer"]["workOrderId"] and native["criteriaRef"] == award["criteriaRef"]
            and native["artifactRef"] == award["artifactRef"] and native["decision"] == ("rejected" if slot == "a" else "accepted")
            and native["mode"] == "independent" and native["independence"] == "verified" and native["validForReadPoint"] is True
            and native["id"] == publication["resultRef"]["id"] and publication["status"] == "succeeded"
            and publication["resultRef"]["commitSeq"] == publication["commitSeq"]
            and publication["resultRef"]["branchRevision"] == publication["branchRevision"], "signed grade differs from native publication")
    if slot == "a":
        [asset] = evidence["repair"]["assets"]
        git_blob(screenshot, asset["oid"])
        require(asset["digest"] == "sha256:" + sha(screenshot) and asset["mediaType"] == "image/png",
                "repair did not receive the original signed screenshot")
    return {"key":key, "evidence":ref, "artifact":sha(artifact), "png":sha(screenshot),
            "producer":award["producer"], "reviewer":award["reviewer"], "commit":publication["commitSeq"], "normalizedPng":visual}
