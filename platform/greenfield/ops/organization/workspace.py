"""Materialize one immutable Git tree into a new bound rootless worker; issue a private launch receipt."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile

WORKER = Path(__file__).resolve().parents[2] / "worker" / "worker.py"
LIMIT = 8 * 1024 * 1024
MAX_FILES = 2048
# Only the pinned Node executable and built-in filesystem APIs run. Files from the tree are data.
INSTALL = r"""
const fs = require('node:fs'), path = require('node:path');
const files = JSON.parse(fs.readFileSync(0,'utf8'));
const allowed = new Set(files.map(x=>x.name));
for (const f of files) {
  let d=path.dirname(f.name);
  while(d!=='.') { allowed.add(d); d=path.dirname(d); }
}
function inspect(d) {
  for (const entry of fs.readdirSync(d,{withFileTypes:true})) {
    const p=path.join(d,entry.name);
    if (!allowed.has(p) || (!entry.isFile() && !entry.isDirectory())) throw Error('unexpected workspace entry');
    if(entry.isDirectory()) inspect(p);
  }
}
inspect('.');
for (const f of files) {
  const data=Buffer.from(f.data,'base64'), mode=f.mode==='100755'?0o755:0o644;
  fs.mkdirSync(path.dirname(f.name),{recursive:true});
  if (!fs.existsSync(f.name)) {
    fs.writeFileSync(f.name,data,{flag:'wx',mode});
    fs.chmodSync(f.name,mode);
  }
  const st=fs.lstatSync(f.name);
  if (!st.isFile() || st.nlink!==1 || Boolean(st.mode&0o111)!==Boolean(mode&0o111) ||
      !data.equals(fs.readFileSync(f.name))) throw Error('workspace bytes or mode differ');
}
inspect('.');
process.stdout.write('verified');
"""

def checkout(repo, tree):
    if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', tree):
        raise ValueError("expected exact Git tree ID")
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""}
    def git(*args):
        return subprocess.check_output(["git", "--git-dir", str(repo), *args], env=env, timeout=45)
    if git("cat-file", "-t", tree).strip() != b"tree":
        raise ValueError("workspace must reference a Git tree")
    listing = git("ls-tree", "-r", "-t", "-z", "--full-tree", tree)
    rows = listing.rstrip(b"\x00").split(b"\x00") if listing else []
    if len(rows) > MAX_FILES:
        raise ValueError("workspace entry limit")
    files = []
    total = 0
    dirs = set()
    used = set()
    for row in rows:
        head, raw_path = row.split(b"\t", 1)
        mode, kind, oid = head.decode("ascii").split()
        name = raw_path.decode("utf-8")
        parts = PurePosixPath(name).parts
        if (not parts or len(parts)>32 or name.startswith("/") or any(p in (".","..",".git") for p in name.split("/"))
                or any(ord(ch)<32 for ch in name) or len(raw_path)>1024):
            raise ValueError("unsupported workspace path")
        if kind == "tree" and mode == "040000":
            dirs.add(name)
            continue
        if kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError("only normal tracked files supported")
        size = int(git("cat-file", "-s", oid))
        total += size
        if total > LIMIT:
            raise ValueError("workspace size limit")
        data = git("cat-file", "blob", oid)
        if len(data)!=size or data.startswith(b"version https://git-lfs.github.com/spec/v1\n"):
            raise ValueError("external or incomplete workspace object")
        files.append({"name":name, "mode":mode, "data":base64.b64encode(data).decode("ascii")})
        used.update(str(p) for p in PurePosixPath(name).parents)
    if not dirs <= used:
        raise ValueError("empty tracked directories unsupported")
    return files

def materialize(repo, tree, worker, order, generation, receipt):
    path = Path(receipt)
    files = checkout(repo, tree)
    body = json.dumps(files, separators=(",", ":")).encode()
    # worker.py rechecks container ID, labels, namespace and volumes on each invocation.
    command = [sys.executable,"-I",str(WORKER),"exec",worker,order,str(generation),"--","/usr/local/bin/node","-e",INSTALL]
    r = subprocess.run(command,input=body,capture_output=True,timeout=120)
    if r.returncode or r.stdout!=b"verified":
        raise ValueError("bound worker failed exact workspace verification")
    record = {"schema":"sobol.workspace-materialization.v1","workOrderId":order,"generation":generation,
              "workerId":worker,"tree":tree,"files":len(files),"contentDigest":hashlib.sha256(body).hexdigest()}
    data = json.dumps(record, sort_keys=True).encode()
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        os.fchmod(tmp.fileno(),0o600)
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name,path)
        except FileExistsError:
            if path.is_symlink() or path.read_bytes()!=data:
                raise ValueError("another workspace receipt exists")
    return record

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ("git_dir","tree","worker","order"):
        parser.add_argument(arg)
    parser.add_argument("generation",type=int)
    parser.add_argument("receipt",type=Path)
    a=parser.parse_args()
    print(json.dumps(materialize(a.git_dir,a.tree,a.worker,a.order,a.generation,a.receipt),sort_keys=True))
