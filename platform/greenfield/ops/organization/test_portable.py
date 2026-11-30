import concurrent.futures
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import unittest

import portable


HERE = Path(__file__).resolve().parent


def git(repo, *args, data=None):
    return subprocess.check_output(["git", "-C", str(repo), *args], input=data, stderr=subprocess.PIPE)


def init(root, name, fmt="sha1"):
    repo = root / name
    subprocess.run(["git", "init", "-q", "--bare", "--object-format=" + fmt, str(repo)], check=True)
    return repo


def snapshot(roots):
    doc = {"format": "sobol.org.snapshot.v1", "source": "primary", "at": 5,
           "scope": "subtree", "root": "keeper", "nativeCoverage": "unavailable",
           "entities": [{"key": "knowledge", "kind": "knowledge", "parent": "keeper",
                         "links": [], "refs": [{"kind": "asset", "oid": o} for o in roots]}]}
    doc["digest"] = portable.sha(portable.canonical(doc))
    return doc


class PortableTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = init(self.root, "src")
        self.target = init(self.root, "dest")
        self.asset = git(self.source, "hash-object", "-w", "--stdin", data=b"accepted skill v1\n").decode().strip()
        self.tree = git(self.source, "mktree", data=f"100644 blob {self.asset}\tskill.md\n".encode()).decode().strip()
        self.input = self.root / "source.json"
        self.bundle = self.root / "checkpoint.json"
        self.output = self.root / "verified.json"
        self.set_refs(self.tree, self.asset, self.asset)

    def set_refs(self, *oids):
        self.doc = snapshot(oids)
        self.input.write_bytes(portable.canonical(self.doc))

    def pack(self):
        return portable.pack(self.input, self.source, self.bundle)["bundleSha256"]

    def unpack(self, digest):
        return portable.unpack(self.bundle, digest, self.target, self.output)

    def mutate(self, change):
        doc = json.loads(self.bundle.read_bytes())
        change(doc)
        raw = portable.canonical(doc)
        self.bundle.write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    def test_independent_bare_store_no_source_and_git_gc(self):
        # Include a real revision and its parent, a repeated blob, and a tree.
        def commit(parent=None):
            cmd = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                   "commit-tree", self.tree]
            if parent:
                cmd += ["-p", parent]
            return git(self.source, *cmd, data=b"immutable\n").decode().strip()
        first = commit()
        revision = commit(first)
        self.set_refs(revision, self.tree, self.asset)
        digest = self.pack()
        self.assertEqual(self.pack(), digest)
        git(self.source, "gc", "--prune=now")
        self.assertEqual(git(self.source, "show", revision + ":skill.md"), b"accepted skill v1\n")
        self.source.rename(self.root / "source-removed")
        r = self.unpack(digest)
        self.assertEqual(r["objectCount"], 4)
        self.assertEqual(json.loads(self.output.read_bytes()), self.doc)
        git(self.target, "gc", "--prune=now")
        self.assertEqual(git(self.target, "show", revision + ":skill.md"), b"accepted skill v1\n")
        self.assertEqual(git(self.target, "rev-parse", revision + "^").decode().strip(), first)
        self.assertEqual(self.unpack(digest), r)

    def test_false_or_incomplete_archive_never_publishes(self):
        digest = self.pack()
        with self.assertRaisesRegex(ValueError, "wrong bundle digest"):
            self.unpack("e"*64)
        bad = self.mutate(lambda x: x["objects"].__setitem__(slice(None), [
            e for e in x["objects"] if e["oid"] != self.asset]))
        with self.assertRaisesRegex(ValueError, "missing a required Git object"):
            self.unpack(bad)
        self.assertFalse(self.output.exists())
        self.assertFalse(git(self.target, "for-each-ref"))
        self.assertNotEqual(digest, bad)

    def test_forged_object_and_extraneous_object_rejected(self):
        self.pack()
        raw = self.bundle.read_bytes()
        bad = self.mutate(lambda x: next(o for o in x["objects"] if o["type"] == "blob")
                          .update(base64="ZmFrZQ=="))
        with self.assertRaisesRegex(ValueError, "object digest mismatch"):
            self.unpack(bad)
        self.bundle.write_bytes(raw)
        bad = self.mutate(lambda x: x["objects"].append({"oid": "0"*40, "type": "blob", "base64": ""}))
        with self.assertRaisesRegex(ValueError, "unreferenced objects"):
            self.unpack(bad)
        self.assertFalse(self.output.exists())

    def test_native_snapshot_and_source_closure_must_be_intact(self):
        bad = dict(self.doc, source="edited")
        self.input.write_bytes(portable.canonical(bad))
        with self.assertRaisesRegex(ValueError, "checkpoint digest mismatch"):
            self.pack()
        self.set_refs("f"*40)
        with self.assertRaisesRegex(ValueError, "required Git object unavailable"):
            self.pack()
        self.assertFalse(self.bundle.exists())

    def test_unsupported_submodule_and_wrong_target_object_format(self):
        raw = b"160000 sub\0" + bytes.fromhex("aa"*20)
        oid = git(self.source, "hash-object", "-t", "tree", "-w", "--stdin", data=raw).decode().strip()
        self.set_refs(oid)
        with self.assertRaisesRegex(ValueError, "external submodule"):
            self.pack()
        self.set_refs(self.asset)
        digest = self.pack()
        self.target = init(self.root, "dest256", "sha256")
        with self.assertRaisesRegex(ValueError, "object format mismatch"):
            self.unpack(digest)
        self.assertFalse(self.output.exists())

    def test_concurrent_receipts_are_idempotent_and_output_not_overwritten(self):
        digest = self.pack()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            result = list(pool.map(self.unpack, [digest]*4))
        self.assertEqual(len({r["checkpointDigest"] for r in result}), 1)
        self.output.write_bytes(b"unrelated")
        with self.assertRaisesRegex(ValueError, "different bytes"):
            self.unpack(digest)
        self.assertEqual(self.output.read_bytes(), b"unrelated")

    def test_live_restore_validates_bundle_before_owner_call_and_sends_raw_command(self):
        digest = self.pack()
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *unused):
                pass

            def do_POST(self):
                command = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, self.headers.get("Authorization"), command))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"branch":"new","at":0}')
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            def restore(expected):
                with tempfile.TemporaryFile() as secret:
                    secret.write(b"synthetic-token\n")
                    secret.seek(0)
                    return subprocess.run([
                        sys.executable, str(HERE / "portable.py"), "restore", self.bundle, expected,
                        self.target, "new", "req-1", "--server", f"http://127.0.0.1:{server.server_port}",
                        "--token-fd", str(secret.fileno())], capture_output=True, pass_fds=(secret.fileno(),),
                        env={**os.environ, "HTTP_PROXY": "http://127.0.0.1:1", "NO_PROXY": ""})
            self.assertNotEqual(restore("0"*64).returncode, 0)
            self.assertFalse(requests)
            self.assertEqual(restore(digest).returncode, 0)
            self.assertEqual(requests, [("/api/sobol/v1/organization", "Bearer synthetic-token",
                                        {"op": "restore", "request": "req-1", "branch": "new", "snapshot": self.doc})])
            refs = git(self.target, "for-each-ref", "--format=%(refname)").decode().splitlines()
            self.assertEqual(set(refs), {f"refs/sobol/checkpoints/{self.doc['digest']}/{key}"
                                         for key in (self.asset, self.tree)})
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_external_lfs_payload_is_explicitly_unavailable(self):
        pointer = b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"1"*64 + b"\nsize 234\n"
        self.set_refs(git(self.source, "hash-object", "-w", "--stdin", data=pointer).decode().strip())
        with self.assertRaisesRegex(ValueError, "external Git LFS"):
            self.pack()
        self.assertFalse(self.bundle.exists())

    def test_cli_sha256_content_store_and_duplicate_json(self):
        self.source = init(self.root, "src256", "sha256")
        self.target = init(self.root, "dst256", "sha256")
        oid = git(self.source, "hash-object", "-w", "--stdin", data=b"workspace bytes").decode().strip()
        self.set_refs(oid)
        cmd = [sys.executable, str(HERE / "portable.py")]
        r = subprocess.run(cmd + ["pack", self.input, self.source, self.bundle], check=True, capture_output=True)
        digest = json.loads(r.stdout)["bundleSha256"]
        r = subprocess.run(cmd + ["unpack", self.bundle, digest, self.target, self.output],
                           check=True, capture_output=True)
        self.assertEqual(json.loads(r.stdout)["objectCount"], 1)
        self.input.write_bytes(b'{"format":null,"format":null}')
        r = subprocess.run(cmd + ["pack", self.input, self.source, self.bundle], capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(b"duplicate JSON key", r.stderr)


if __name__ == "__main__":
    unittest.main()
