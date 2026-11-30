#!/usr/bin/env python3
"""Offline Git transport for native T3 organizational checkpoints."""
import argparse
import base64
import binascii
import contextlib
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import zlib
from urllib.parse import urlsplit


FORMAT = "sobol.org.portable.v1"
SNAPSHOT = "sobol.org.snapshot.v1"
MAX_OBJECTS = 32768
MAX_OBJECT_BYTES = 128 * 1024 * 1024
MAX_SNAPSHOT = 32 * 1024 * 1024
MAX_WIRE = MAX_SNAPSHOT + 2 * MAX_OBJECT_BYTES
KINDS = {"blob", "tree", "commit", "tag"}
OID_RE = {"sha1": re.compile("[0-9a-f]{40}"), "sha256": re.compile("[0-9a-f]{64}")}


def require(value, message):
    if not value:
        raise ValueError(message)


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "duplicate JSON key")
        obj[key] = value
    return obj


def decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def canonical(value):
    # The native checkpoint uses JavaScript's UTF-16 ordering of object keys.
    def order(v):
        if isinstance(v, dict):
            return {k: order(v[k]) for k in sorted(v, key=lambda k: k.encode("utf-16-be"))}
        if isinstance(v, list):
            return [order(x) for x in v]
        if type(v) is int:
            require(abs(v) <= 2**53 - 1, "unsafe checkpoint integer")
        else:
            require(v is None or type(v) in (str, bool), "unsupported checkpoint number")
        return v
    return json.dumps(order(value), ensure_ascii=False, separators=(",", ":")).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def limited(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_size <= limit,
                "input must be a regular file within the byte limit")
        data = file.read(limit + 1)
    require(len(data) <= limit, "input exceeds byte limit")
    return data


def publish(path, data):
    """Install complete bytes once. Compare identical retries without following output links."""
    dest = Path(path)
    parent = dest.parent
    with tempfile.NamedTemporaryFile(dir=parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(temporary, dest)
        except FileExistsError:
            require(not dest.is_symlink() and dest.is_file() and limited(dest, MAX_WIRE) == data,
                    "destination already holds different bytes")
        fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temporary.unlink(missing_ok=True)


class Git:
    def __init__(self, repo):
        self.cmd = ["git", "--no-replace-objects", "-c", "core.hooksPath=/dev/null",
                    "-c", "gc.auto=0", "-C", str(Path(repo).resolve(strict=True))]
        # These are operator-designated stores. Plumbing reads raw objects, never a
        # worktree or smudge/clean conversion. Network and lazy promisor fetches are off.
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="",
                        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.algorithm = self.run("rev-parse", "--show-object-format").strip().decode()
        require(self.algorithm in OID_RE, "unsupported Git object format")

    def run(self, *args, data=None):
        p = subprocess.run(self.cmd + list(args), input=data, capture_output=True, env=self.env)
        if p.returncode:
            raise ValueError("Git operation failed: " + args[0])
        return p.stdout

    @contextlib.contextmanager
    def reader(self):
        p = subprocess.Popen(self.cmd + ["cat-file", "--batch-command"], env=self.env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
        try:
            def read(oid, remaining):
                p.stdin.write(f"info {oid}\n".encode())
                p.stdin.flush()
                fields = p.stdout.readline(240).split()
                require(len(fields) == 3 and fields[0].decode() == oid,
                        "required Git object unavailable")
                kind = fields[1].decode()
                size = int(fields[2])
                require(kind in KINDS and 0 <= size <= remaining, "Git object exceeds budget or unsupported")
                p.stdin.write(f"contents {oid}\n".encode())
                p.stdin.flush()
                require(p.stdout.readline(240).split() == fields, "Git object changed")
                data = p.stdout.read(size)
                require(len(data) == size and p.stdout.read(1) == b"\n", "truncated Git object")
                return kind, data
            yield read
        finally:
            p.stdin.close()
            p.stdout.close()
            p.wait(timeout=30)

    def store(self, objects):
        # Feed one standard Git pack to the stock object importer. Unlike installing
        # a new overlapping pack on each restore, unpack-objects skips existing OIDs.
        types = {"commit": 1, "tree": 2, "blob": 3, "tag": 4}
        checksum = hashlib.new(self.algorithm)
        with tempfile.TemporaryFile() as wire:
            def emit(data):
                wire.write(data)
                checksum.update(data)
            emit(struct.pack(">4sII", b"PACK", 2, len(objects)))
            for kind, data in objects.values():
                size = len(data)
                byte = (types[kind] << 4) | (size & 15)
                size >>= 4
                while size:
                    emit(bytes([byte | 128]))
                    byte, size = size & 127, size >> 7
                emit(bytes([byte]))
                emit(zlib.compress(data))
            wire.write(checksum.digest())
            wire.seek(0)
            p = subprocess.run(self.cmd + ["unpack-objects", "--strict", "-q"], stdin=wire,
                               capture_output=True, env=self.env)
            require(p.returncode == 0, "Git rejected the checked object pack")

    def pin(self, digest, roots):
        prefix = f"refs/sobol/checkpoints/{digest}/"
        def check():
            listing = self.run("for-each-ref", "--format=%(refname) %(objectname)", prefix)
            return {line.split()[0][len(prefix):]: line.split()[1] for line in listing.decode().splitlines()}
        existing = check()
        wanted = {oid: oid for oid in roots}
        require(all(wanted.get(k) == v for k, v in existing.items()), "conflicting checkpoint pins")
        missing = sorted(wanted.keys() - existing.keys())
        if missing:
            commands = "".join(f"create {prefix}{oid} {oid}\n" for oid in missing)
            try:
                self.run("update-ref", "--stdin", data=commands.encode())
            except ValueError:
                if check() != wanted:
                    raise
        require(check() == wanted, "Git checkpoint pins incomplete")


def validate_snapshot(doc):
    require(isinstance(doc, dict) and doc.get("format") == SNAPSHOT and
            isinstance(doc.get("entities"), list), "unsupported native checkpoint")
    digest = doc.get("digest")
    require(isinstance(digest, str) and OID_RE["sha256"].fullmatch(digest), "invalid checkpoint digest")
    body = {k: v for k, v in doc.items() if k != "digest"}
    require(sha(canonical(body)) == digest, "native checkpoint digest mismatch")
    roots = set()
    for entity in doc["entities"]:
        require(isinstance(entity, dict) and isinstance(entity.get("refs"), list),
                "invalid checkpoint entity references")
        for ref in entity["refs"]:
            require(isinstance(ref, dict) and isinstance(ref.get("oid"), str), "invalid Git reference")
            roots.add(ref["oid"])
    return roots


def children(kind, raw, algorithm):
    if kind == "blob":
        require(not raw.startswith(b"version https://git-lfs.github.com/spec/v1"),
                "external Git LFS payload requires a separate supported closure")
        return []
    if kind == "tree":
        size = 20 if algorithm == "sha1" else 32
        at, result, names = 0, [], set()
        types = {b"40000": "tree", b"100644": "blob", b"100755": "blob", b"120000": "blob"}
        while at < len(raw):
            end = raw.find(b"\0", at)
            require(end > at and end + 1 + size <= len(raw), "malformed Git tree")
            mode, sep, name = raw[at:end].partition(b" ")
            require(sep and name and b"/" not in name and name.lower() not in (b".", b"..", b".git")
                    and name not in names, "invalid Git tree entry")
            require(mode in types, "unsupported Git tree mode or external submodule")
            names.add(name)
            at = end + 1 + size
            result.append((raw[end + 1:at].hex(), types[mode]))
        return result
    header, sep, _ = raw.partition(b"\n\n")
    require(sep, "malformed Git object header")
    lines = header.split(b"\n")
    def values(key):
        return [s[len(key)+1:].decode("ascii") for s in lines if s.startswith(key + b" ")]
    if kind == "commit":
        trees = values(b"tree")
        require(len(trees) == 1, "invalid Git commit tree")
        return [(trees[0], "tree")] + [(oid, "commit") for oid in values(b"parent")]
    objects, types = values(b"object"), values(b"type")
    require(kind == "tag" and len(objects) == len(types) == 1 and types[0] in KINDS, "invalid Git tag")
    return [(objects[0], types[0])]


def closure(roots, algorithm, reader):
    require(algorithm in OID_RE, "unknown Git hash algorithm")
    found, total = {}, 0
    pending = [(o, None) for o in roots]
    while pending:
        oid, expected = pending.pop()
        require(isinstance(oid, str) and OID_RE[algorithm].fullmatch(oid),
                "wrong Git object format or invalid object ID")
        if oid not in found:
            require(len(found) < MAX_OBJECTS, "too many Git objects")
            kind, data = reader(oid, MAX_OBJECT_BYTES - total)
            require(kind in KINDS, "unsupported Git object")
            total += len(data)
            require(total <= MAX_OBJECT_BYTES, "Git object payload too large")
            identity = hashlib.new(algorithm, f"{kind} {len(data)}\0".encode() + data).hexdigest()
            require(identity == oid, "Git object digest mismatch")
            found[oid] = kind, data
            pending.extend(children(kind, data, algorithm))
        require(expected is None or found[oid][0] == expected, "Git object type mismatch")
    return found


def validate_origin(origin, snapshot):
    keys = {"authority", "organizationId", "branchId", "namespace", "commitSeq", "branchRevision",
            "checkpointId", "checkpointDigest", "nativeDigest"}
    require(isinstance(origin, dict) and origin.keys() == keys, "invalid Office source provenance")
    for key in ("authority", "namespace"):
        require(isinstance(origin[key], str) and re.fullmatch(r"[a-f0-9]{32}", origin[key]), "invalid source identity")
    for key in ("organizationId", "branchId", "checkpointId"):
        require(isinstance(origin[key], str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}", origin[key]),
                "invalid source identifier")
    for key in ("branchRevision", "commitSeq"):
        require(type(origin[key]) is int and 0 <= origin[key] <= 2**53 - 1, "invalid source position")
    require(isinstance(origin["checkpointDigest"], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", origin["checkpointDigest"]),
            "invalid public checkpoint digest")
    require(origin["nativeDigest"] == snapshot["digest"] and origin["branchId"] == snapshot["source"] and
            origin["namespace"] == snapshot["sourceId"] and origin["branchRevision"] == snapshot["at"],
            "source provenance differs from retained checkpoint")


def pack(checkpoint, repository, destination, office_origin=None):
    snapshot = decode(limited(checkpoint, MAX_SNAPSHOT))
    roots = validate_snapshot(snapshot)
    repo = Git(repository)
    with repo.reader() as read:
        objects = closure(roots, repo.algorithm, read)
    records = [{"oid": oid, "type": kind, "base64": base64.b64encode(data).decode("ascii")}
               for oid, (kind, data) in sorted(objects.items())]
    doc = {"format": FORMAT, "gitObjectFormat": repo.algorithm, "snapshot": snapshot, "objects": records}
    if office_origin is not None:
        validate_origin(office_origin, snapshot)
        doc.update(format="sobol.portable.v1", officeOrigin=office_origin)
    raw = canonical(doc)
    require(len(raw) <= MAX_WIRE, "bundle exceeds byte limit")
    # Protect source versions against ordinary Git GC as soon as the portable
    # checkpoint is issued. The pins are in a dedicated namespace outside heads.
    repo.pin(snapshot["digest"], roots)
    publish(destination, raw)
    return {"bundleSha256": sha(raw), "checkpointDigest": snapshot["digest"],
            "objectCount": len(objects), "bytes": len(raw)}


def unpack(bundle, expected, repository, destination, require_office=False):
    require(isinstance(expected, str) and OID_RE["sha256"].fullmatch(expected), "expected trusted bundle SHA-256")
    raw = limited(bundle, MAX_WIRE)
    require(sha(raw) == expected, "wrong bundle digest")
    doc = decode(raw)
    require(isinstance(doc, dict), "unsupported bundle format")
    base = {"format", "gitObjectFormat", "snapshot", "objects"}
    office = doc.get("format") == "sobol.portable.v1"
    require((office and set(doc) == base | {"officeOrigin"}) or
            (not require_office and set(doc) == base and doc.get("format") == FORMAT), "unsupported bundle format")
    snapshot = doc["snapshot"]
    roots = validate_snapshot(snapshot)
    if office:
        validate_origin(doc["officeOrigin"], snapshot)
    snapshot_bytes = canonical(snapshot)
    require(len(snapshot_bytes) <= MAX_SNAPSHOT, "checkpoint exceeds byte limit")
    repo = Git(repository)
    require(doc["gitObjectFormat"] == repo.algorithm, "target Git object format mismatch")
    records = doc["objects"]
    require(isinstance(records, list) and len(records) <= MAX_OBJECTS, "invalid object list")
    encoded = {}
    for entry in records:
        require(isinstance(entry, dict) and set(entry) == {"oid", "type", "base64"} and
                isinstance(entry["oid"], str) and entry["oid"] not in encoded, "ambiguous object entry")
        encoded[entry["oid"]] = entry
    def read(oid, remaining):
        entry = encoded.get(oid)
        require(entry and entry["type"] in KINDS and isinstance(entry["base64"], str),
                "bundle is missing a required Git object")
        require(len(entry["base64"]) <= ((remaining + 2) // 3) * 4, "object exceeds byte limit")
        return entry["type"], base64.b64decode(entry["base64"], validate=True)
    objects = closure(roots, repo.algorithm, read)
    require(objects.keys() == encoded.keys(), "bundle includes unreferenced objects")
    dest = Path(destination)
    require(not dest.is_symlink() and (not dest.exists() or limited(dest, MAX_SNAPSHOT) == snapshot_bytes),
            "destination already holds different bytes")
    # Validate the entire closure before the first write. Imported objects are
    # immutable. On interruption before refs/publication they can be safely retried.
    repo.store(objects)
    repo.pin(snapshot["digest"], roots)
    publish(destination, snapshot_bytes)
    return {"bundleSha256": expected, "checkpointDigest": snapshot["digest"], "objectCount": len(objects),
            **({"officeOrigin": doc["officeOrigin"]} if office else {})}


def read_token(fd):
    require(fd is not None, "missing T3 bearer descriptor")
    with os.fdopen(os.dup(fd), "rb") as source:
        data = source.read(8193)
    token = data.rstrip(b"\r\n")
    require(len(data) <= 8192 and token and all(33 <= b <= 126 for b in token), "invalid T3 bearer token")
    return token


def native(args, command, *, bearer=None):
    if args.server is not None:
        require(args.token_fd is not None and args.database is None,
                "live T3 requires --token-fd and no database path")
        origin = urlsplit(args.server)
        require(origin.scheme in ("http", "https") and origin.hostname is not None and
                ipaddress.ip_address(origin.hostname).is_loopback and origin.username is None and
                origin.password is None and origin.path in ("", "/") and not origin.query and not origin.fragment,
                "T3 origin must use a numeric loopback address")
        token = read_token(args.token_fd) if bearer is None else bearer
        protocol = http.client.HTTPSConnection if origin.scheme == "https" else http.client.HTTPConnection
        # http.client connects directly to the selected server. It neither reads
        # proxy environment variables nor follows redirects carrying Authorization.
        connection = protocol(origin.hostname, origin.port, timeout=90)
        try:
            connection.request("POST", "/api/sobol/v1/organization", body=canonical(command),
                               headers={"Content-Type": "application/json",
                                        "Authorization": "Bearer " + token.decode("ascii")})
            response = connection.getresponse()
            require(response.status == 200, "native T3 route rejected operation (HTTP " + str(response.status) + ")")
            body = response.read(MAX_SNAPSHOT + 1)
            require(len(body) <= MAX_SNAPSHOT, "oversized T3 reply")
            return decode(body)
        finally:
            connection.close()
    require(args.database is not None and args.token_fd is None,
            "offline fixture requires --database and no token descriptor")
    entry = Path(args.t3).resolve(strict=True) / "apps/server/src/sobol/orgCli.ts"
    require(entry.is_file(), "locked native organization command missing")
    p = subprocess.run([args.node, str(entry), str(Path(args.database).absolute())],
                       input=canonical(command), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    require(p.returncode == 0, "native T3 command rejected " + command["op"] + ": " +
            p.stderr.decode(errors="replace")[-500:].strip())
    return decode(p.stdout)

def save_native(args):
    snapshot = native(args, {"op": "export", "checkpoint": args.point})
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "checkpoint.json"
        file.write_bytes(canonical(snapshot))
        return pack(file, args.git_repo, args.bundle)


def restore_native(args):
    # The portable proof and durable Git pins precede the single native transaction.
    # The same branch/request may be retried after losing the native response.
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "checkpoint.json"
        receipt = unpack(args.bundle, args.expected_sha256, args.git_repo, file)
        receipt["native"] = native(args, {
            "op": "restore", "branch": args.branch, "request": args.request,
            "snapshot": decode(limited(file, MAX_SNAPSHOT)),
        })
    return receipt



def office_store(directory):
    store = Path(directory)
    require(store.is_absolute(), "absolute Office manifest store required")
    info = store.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "Office manifest store must be private and owned")
    return store


def manifest_name(expected):
    require(isinstance(expected, str) and OID_RE["sha256"].fullmatch(expected), "expected manifest SHA-256")
    return "manifest-" + expected


def receiver_ticket(store, expected, scope_json):
    scope = decode(scope_json.encode())
    require(isinstance(scope, dict) and set(scope) == {"organizationId", "branchId", "rootId", "extent"},
            "invalid receiver scope")
    ident = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}")
    for key in ("organizationId", "branchId", "rootId"):
        require((key == "rootId" and scope[key] is None) or
                (isinstance(scope[key], str) and ident.fullmatch(scope[key])), "invalid scope ID")
    require(scope["extent"] in ("self", "subtree"), "invalid scope extent")
    ticket = canonical({"format": "sobol.office.receiver.v1", "bundleSha256": expected, "scope": scope})
    return store / ("received-" + sha(ticket) + ".json"), ticket


def store_export(args):
    store = office_store(args.store)
    with tempfile.TemporaryDirectory(dir=store) as tmp:
        stage = Path(tmp) / "export.json"
        receipt = pack(args.checkpoint, args.git_repo, stage, decode(args.origin.encode()))
        publish(store / (manifest_name(receipt["bundleSha256"]) + ".json"), limited(stage, MAX_WIRE))
        return receipt


def store_receive(args):
    store = office_store(args.store)
    name = manifest_name(args.expected_sha256)
    ticket, content = receiver_ticket(store, args.expected_sha256, args.scope)
    with tempfile.TemporaryDirectory(dir=store) as tmp:
        # Stage immutable bytes before issuing the recipient's scoped receipt.
        raw = limited(args.bundle, MAX_WIRE)
        require(sha(raw) == args.expected_sha256, "wrong received bundle digest")
        stage = Path(tmp) / "received.json"
        publish(stage, raw)
        receipt = unpack(stage, args.expected_sha256, args.git_repo, Path(tmp) / "verified.json", require_office=True)
        publish(store / (name + ".json"), raw)
        publish(ticket, content)
        return {"manifestRef": {"id": name, "digest": "sha256:" + args.expected_sha256}, **receipt}


def store_open(args):
    store = office_store(args.store)
    name = manifest_name(args.expected_sha256)
    if args.received_scope is not None:
        ticket, content = receiver_ticket(store, args.expected_sha256, args.received_scope)
        require(limited(ticket, 4096) == content, "no matching recipient authorization")
    return unpack(store / (name + ".json"), args.expected_sha256, args.git_repo, args.checkpoint, require_office=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    build = subs.add_parser("pack", help="export a native scoped checkpoint and its closed Git object set")
    build.add_argument("checkpoint")
    build.add_argument("git_repo")
    build.add_argument("bundle")
    restore = subs.add_parser("unpack", help="verify a trusted bundle before native restore")
    restore.add_argument("bundle")
    restore.add_argument("expected_sha256")
    restore.add_argument("git_repo")
    restore.add_argument("checkpoint")
    save = subs.add_parser("save", help="export a supported point from T3")
    save.add_argument("point", help="native checkpoint ID")
    save.add_argument("git_repo")
    save.add_argument("bundle")
    load = subs.add_parser("restore", help="verify assets and request a fresh T3 branch")
    load.add_argument("bundle")
    load.add_argument("expected_sha256")
    load.add_argument("git_repo")
    load.add_argument("branch")
    load.add_argument("request", help="stable idempotent restore request ID")
    for action in (save, load):
        mode = action.add_mutually_exclusive_group(required=True)
        mode.add_argument("--server", help="owner-authenticated T3 numeric loopback origin")
        mode.add_argument("--t3", help="locked T3 checkout for offline qualification only")
        action.add_argument("--token-fd", type=int, help="descriptor carrying native T3 owner bearer")
        action.add_argument("--database", help="dedicated offline T3 fixture database")
        action.add_argument("--node", default="node", help="locked Node executable")
    export = subs.add_parser("store-export", help="stage a checked Office export in the private manifest store")
    export.add_argument("checkpoint")
    export.add_argument("git_repo")
    export.add_argument("store")
    export.add_argument("origin", help="native immutable Office source provenance as JSON")
    receive = subs.add_parser("receive", help="verify an incoming bundle and approve it for the exact recipient scope")
    receive.add_argument("bundle")
    receive.add_argument("expected_sha256")
    receive.add_argument("git_repo")
    receive.add_argument("store")
    receive.add_argument("scope", help="exact target scope as JSON")
    verify = subs.add_parser("store-open", help="verify stored immutable bytes and their Git asset closure")
    verify.add_argument("expected_sha256")
    verify.add_argument("git_repo")
    verify.add_argument("store")
    verify.add_argument("checkpoint")
    verify.add_argument("--received-scope")
    args = parser.parse_args()
    try:
        if args.action == "store-export":
            receipt = store_export(args)
        elif args.action == "receive":
            receipt = store_receive(args)
        elif args.action == "store-open":
            receipt = store_open(args)
        elif args.action == "pack":
            receipt = pack(args.checkpoint, args.git_repo, args.bundle)
        elif args.action == "unpack":
            receipt = unpack(args.bundle, args.expected_sha256, args.git_repo, args.checkpoint)
        elif args.action == "save":
            receipt = save_native(args)
        else:
            receipt = restore_native(args)
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, binascii.Error, subprocess.SubprocessError, http.client.HTTPException) as exc:
        parser.exit(2, f"checkpoint transport failed: {exc}\n")
    print(json.dumps(receipt, separators=(",", ":")))


if __name__ == "__main__":
    main()
