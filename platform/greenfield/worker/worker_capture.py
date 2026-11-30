#!/usr/bin/env python3
"""Observe a sealed native work order through its pinned, rootless worker."""
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import pwd
import re
import select
import subprocess
import sys
import time
from urllib.parse import urlsplit


HERE = Path(__file__).resolve().parent
CLI = [sys.executable, "-I", str(HERE / "worker.py")]
OID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
MAX_PNG = 8 * 1024 * 1024
MAX_TREE = 32 * 1024 * 1024
MIN_ENV = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_ALLOW_PROTOCOL": ""}


def require(value, message):
    if not value:
        raise ValueError(message)


def git(store, args, data=None):
    return subprocess.run(["git", "--git-dir", str(store), "-c", "core.hooksPath=/dev/null", *args],
                          input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=30, check=True, env=MIN_ENV).stdout


def checked_blob(store, oid, size_limit):
    require(OID.fullmatch(oid), "invalid blob identity")
    size = int(git(store, ["cat-file", "-s", oid]))
    require(0 <= size <= size_limit, "worker input exceeds size limit")
    data = git(store, ["cat-file", "blob", oid])
    actual = hashlib.new("sha1" if len(oid) == 40 else "sha256",
                         b"blob " + str(size).encode() + b"\0" + data).hexdigest()
    require(size == len(data) and actual == oid, "worker input object mismatch")
    return data


def safe_path(path):
    return (isinstance(path, str) and 0 < len(path) <= 1024 and
            not any(ord(c) < 32 or c == "\\" for c in path) and
            all(p and p not in (".", "..") and p.lower() != ".git" for p in path.split("/")))


def preview_config(value):
    require(isinstance(value, dict) and set(value) == {"runtime", "entry", "args", "url"}
            and value["runtime"] == "node" and safe_path(value["entry"]), "invalid preview configuration")
    args = value["args"]
    require(isinstance(args, list) and len(args) <= 16 and all(isinstance(a, str) and
            len(a) <= 256 and "\0" not in a for a in args), "invalid preview arguments")
    url = urlsplit(value["url"])
    require(url.scheme == "http" and url.hostname == "127.0.0.1" and url.port
            and 1024 <= url.port <= 65535 and url.netloc == f"127.0.0.1:{url.port}"
            and not url.query and not url.fragment and url.path.startswith("/"), "invalid worker loopback URL")
    return url.port


def snapshot(store, tree, entry):
    require(OID.fullmatch(tree) and git(store, ["cat-file", "-t", tree]) == b"tree\n", "invalid worker input tree")
    listing = git(store, ["ls-tree", "-rlz", tree])
    require(len(listing) <= 2 * 1024 * 1024, "too many worker input paths")
    files, total = {}, 0
    for line in listing.split(b"\0"):
        if not line:
            continue
        metadata, raw_path = line.split(b"\t", 1)
        mode, kind, oid, size = metadata.split()
        path = raw_path.decode("utf-8")
        require(mode in (b"100644", b"100755") and kind == b"blob" and safe_path(path)
                and path not in files and len(files) < 2048, "unsupported sealed worker input")
        total += int(size)
        require(total <= MAX_TREE, "worker input tree exceeds limit")
        data = checked_blob(store, oid.decode(), int(size))
        files[path] = [mode == b"100755", base64.b64encode(data).decode()]
    require(entry in files, "preview entry is missing from sealed producer bytes")
    return files


def run(argv, data=None, timeout=120):
    return subprocess.run(argv, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          timeout=timeout, check=True).stdout


# A new directory separates each preview from previous tool executions. Paths were
# checked against the sealed Git tree. Named worker state is private to this run.
STAGE = r"""
const fs = require('node:fs'), p = require('node:path');
const {files,report} = JSON.parse(fs.readFileSync(0,'utf8'));
const root = fs.mkdtempSync('/tmp/sobol-preview-');
for (const [name,[executable,data]] of Object.entries(files)) {
  const dest = p.join(root,name);
  fs.mkdirSync(p.dirname(dest), {recursive:true});
  fs.writeFileSync(dest, Buffer.from(data,'base64'), {flag:'wx',mode:executable?0o700:0o600});
}
const reportPath='/state/sobol-feedback.json', bytes=Buffer.from(report,'base64');
try {fs.writeFileSync(reportPath,bytes,{flag:'wx',mode:0o400})}
catch (e) {
  if(e.code!=='EEXIST') throw e;
  const fd=fs.openSync(reportPath, fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW);
  try {if(!fs.fstatSync(fd).isFile() || !fs.readFileSync(fd).equals(bytes)) throw Error('Report changed')}
  finally {fs.closeSync(fd)}
}
process.stdout.write(root);
"""

# The supervisor alone owns stdout. A project log line cannot claim readiness.
SERVE = r"""
const {spawn}=require('node:child_process'),net=require('node:net');
const [root,entry,args,port]=process.argv.slice(1);
const probe=()=>new Promise(resolve=>{
  const s=net.connect({host:'127.0.0.1',port:Number(port)});
  s.setTimeout(500); s.once('connect',()=>{s.destroy();resolve(true)});
  s.once('error',()=>resolve(false)); s.once('timeout',()=>{s.destroy();resolve(false)});
});
(async()=>{
  if(await probe()) throw Error('Port already bound');
  const app=spawn(process.execPath,['--',entry,...JSON.parse(args)],{cwd:root,stdio:['pipe','ignore','ignore']});
  const stop=()=>{app.kill('SIGKILL')};
  process.stdin.resume(); process.stdin.on('end',stop); process.on('SIGTERM',stop);
  const timer=setTimeout(stop,75000);
  app.on('exit',code=>{clearTimeout(timer);process.exit(code??1)});
  for(let i=0;i<150;i++){
    if(await probe()){process.stdout.write('ready\n');return}
    await new Promise(r=>setTimeout(r,100));
  }
  stop();
})().catch(()=>process.exit(1));
"""


@contextmanager
def child(argv):
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, bufsize=0)
    try:
        yield p
    finally:
        p.stdin.close()
        try:
            p.wait(timeout=12)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        p.stdout.close()


class Lines:
    def __init__(self, pipe):
        self.pipe = pipe
        self.pending = bytearray()

    def next(self, deadline, limit):
        while b"\n" not in self.pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.pipe], [], [], remaining)[0]:
                raise TimeoutError("worker response timed out")
            chunk = os.read(self.pipe.fileno(), 65536)
            require(chunk and len(self.pending) + len(chunk) <= limit, "unexpected worker response")
            self.pending.extend(chunk)
        n = self.pending.index(b"\n") + 1
        line = bytes(self.pending[:n])
        del self.pending[:n]
        return line


def observe(browser, url):
    lines = Lines(browser.stdout)
    counter = 0

    def send(message):
        browser.stdin.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode())
        browser.stdin.flush()

    def request(method, params):
        nonlocal counter
        counter += 1
        send({"id": counter, "method": method, "params": params})
        deadline = time.monotonic() + 35
        while True:
            msg = json.loads(lines.next(deadline, 12 * 1024 * 1024))
            if msg.get("id") == counter:
                require("error" not in msg and isinstance(msg.get("result"), dict), "worker MCP returned an error")
                return msg["result"]

    def tool(name, args):
        reply = request("tools/call", {"name": name, "arguments": args})
        require(not reply.get("isError"), "worker browser tool failed")
        return reply["content"]

    request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                          "clientInfo": {"name": "sobol-worker", "version": "1"}})
    send({"method": "notifications/initialized"})
    names = {t["name"] for t in request("tools/list", {})["tools"]}
    require({"browser_navigate", "browser_take_screenshot"} <= names, "worker browser tools are missing")
    tool("browser_navigate", {"url": url})
    images = [item for item in tool("browser_take_screenshot", {"type": "png", "scale": "css"})
              if item.get("type") == "image" and item.get("mimeType") == "image/png"]
    require(len(images) == 1, "worker browser did not return exactly one PNG")
    png = base64.b64decode(images[0]["data"], validate=True)
    require(24 <= len(png) <= MAX_PNG and png[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            and all(0 < int.from_bytes(png[i:i+4], "big") <= 32768 for i in (16, 20)),
            "worker returned an invalid PNG")
    return png


def capture(store, req):
    kind, thread, generation = req["kind"], req["thread"], str(req["generation"])
    require(kind in ("report", "screenshot") and re.fullmatch(r"[a-f0-9-]{36}", thread)
            and re.fullmatch(r"[1-9][0-9]{0,15}", generation), "invalid worker binding")
    preview = req["preview"]
    port = preview_config(preview)
    report_oid = req["reportOid"]
    report = checked_blob(store, report_oid, 65536)
    files = snapshot(store, req["sourceTree"], preview["entry"]) if kind == "screenshot" else {}
    order = "office-" + thread
    image = json.loads((HERE / "image.lock.json").read_text())["linux"][platform.machine()]["imageId"]
    worker = run([*CLI, "start", order, generation, image]).decode().strip()
    require(re.fullmatch("[a-f0-9]{64}", worker), "invalid worker identity")
    binding = [worker, order, generation]
    command = [*CLI, "exec", *binding, "--"]
    stage = json.dumps({"files": files, "report": base64.b64encode(report).decode()}).encode()
    root = run([*command, "/usr/local/bin/node", "-e", STAGE], stage).decode()
    require(re.fullmatch("/tmp/sobol-preview-[A-Za-z0-9]+", root), "invalid worker staging directory")
    receipt = {"workerId": worker, "imageId": image, "sourceTree": req["sourceTree"], "reportOid": report_oid,
               "reportSha256": hashlib.sha256(report).hexdigest()}
    if kind == "report":
        observed = run([*command, "/bin/cat", "/state/sobol-feedback.json"])
        require(observed == report, "worker read differs from committed signed report")
        return receipt | {"stdout": observed.decode()}
    with child([*command, "/usr/local/bin/node", "-e", SERVE, root, preview["entry"],
                json.dumps(preview["args"]), str(port)]) as app:
        require(Lines(app.stdout).next(time.monotonic() + 45, 256) == b"ready\n", "preview did not start")
        with child([*CLI, "browser", *binding]) as browser:
            png = observe(browser, preview["url"])
        require(app.poll() is None, "preview stopped during screenshot")
    oid = git(store, ["hash-object", "-w", "--stdin", "--no-filters"], png).decode().strip()
    require(checked_blob(store, oid, MAX_PNG) == png, "retained worker PNG differs")
    git(store, ["update-ref", "refs/sobol/assets/" + oid, oid])
    return receipt | {"previewUrl": preview["url"], "pngOid": oid, "pngSha256": hashlib.sha256(png).hexdigest(),
                      "sizeBytes": len(png), "mediaType": "image/png"}


def controller():
    # Isolated Python does not add the current directory (including the worker
    # project) to sys.path. Import the already verified sibling profile by path.
    spec = importlib.util.spec_from_file_location("sobol_worker_control", HERE / "worker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def finish_worker(req):
    profile = controller()
    profile.local_rootless()
    order, gen = "office-" + req["thread"], str(req["generation"])
    name, labels = profile.binding(order, gen)
    exists = profile.engine("container", "exists", name, check=False).returncode
    if exists == 1:
        return
    require(exists == 0, "cannot inspect the recorded rootless worker")
    worker = profile.inspect("container", name)["Id"]
    require(profile.labels_match(profile.inspect("container", worker)["Config"]["Labels"], labels),
            "terminal worker binding changed")
    run([*CLI, "retire", worker, order, gen])


def operate(store, req):
    thread, gen = req["thread"], str(req["generation"])
    require(re.fullmatch(r"[a-f0-9-]{36}", thread) and re.fullmatch(r"[1-9][0-9]{0,15}", gen),
            "invalid worker binding")
    # Serialize retirement with the last in-flight observation of this exact
    # thread. No host locks span different work orders or model dispatches.
    folder = store / "sobol-worker-state"
    folder.mkdir(mode=0o700, exist_ok=True)
    key = hashlib.sha256((thread + ":" + gen).encode()).hexdigest()
    with (folder / key).open("a+b") as fence:
        fcntl.flock(fence, fcntl.LOCK_EX)
        fence.seek(0)
        if req.get("retire") is True:
            if not fence.read(1):
                finish_worker(req)
                fence.write(b"1")
                fence.flush()
                os.fsync(fence.fileno())
            return {"retired": True}
        fingerprint = req["binding"]
        require(re.fullmatch("[a-f0-9]{64}", fingerprint), "invalid observation binding")
        ref = "refs/sobol/worker-observations/" + fingerprint
        lookup = subprocess.run(["git", "--git-dir", str(store), "show-ref", "--verify", "--hash", ref],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10, env=MIN_ENV)
        if lookup.returncode == 0:
            receipt = json.loads(checked_blob(store, lookup.stdout.decode().strip(), 256 * 1024))
            require(receipt.pop("binding") == fingerprint, "observation binding differs")
            return receipt
        require(not req.get("recover"), "no completed worker observation available")
        try:
            require(not fence.read(1), "native worker has retired")
            receipt = capture(store, req)
        except (KeyError, IndexError, OSError, ValueError, RuntimeError, TypeError, subprocess.SubprocessError):
            receipt = {"failed": True}
        data = json.dumps(receipt | {"binding": fingerprint}, separators=(",", ":")).encode()
        oid = git(store, ["hash-object", "-w", "--stdin", "--no-filters"], data).decode().strip()
        git(store, ["update-ref", ref, oid, "0" * len(oid)])
        return receipt


if __name__ == "__main__":
    try:
        store = Path(sys.argv[1])
        require(store.is_absolute() and store.is_dir(), "missing installation Git store")
        if os.environ.get("SOBOL_WORKER_ACCOUNT_STORE") == "1":
            account_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
            require(account_home.is_absolute() and account_home.is_dir() and account_home.stat().st_uid == os.getuid(),
                    "missing rootless account store")
            os.environ["HOME"] = str(account_home)
        print(json.dumps(operate(store, json.load(sys.stdin)), separators=(",", ":")))
    except (KeyError, IndexError, OSError, ValueError, RuntimeError, TypeError, subprocess.SubprocessError):
        sys.exit("Worker observation failed")
