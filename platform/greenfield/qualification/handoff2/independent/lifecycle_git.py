"""Verify every object reachable from the roots in a native portable checkpoint."""
import base64
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile


def demand(condition, message):
    if not condition:
        raise ValueError(message)


def verify_git(portable):
    snapshot = portable["snapshot"]
    refs = [ref for entity in snapshot["entities"] for ref in entity["refs"]]
    roots = {item["oid"] for item in refs}
    algorithm = portable["gitObjectFormat"]
    demand(algorithm in ("sha1","sha256"), "unsupported Git object format")
    object_width = 40 if algorithm == "sha1" else 64
    types = {}
    demand(roots and len(portable["objects"]) > 0, "missing rooted Git closure")
    with tempfile.TemporaryDirectory() as area:
        env = {"HOME":area, "PATH":os.defpath, "LC_ALL":"C", "GIT_CONFIG_NOSYSTEM":"1", "GIT_CONFIG_GLOBAL":os.devnull, "GIT_NO_REPLACE_OBJECTS":"1"}
        store = str(Path(area)/"isolated.git")
        def git(command, data=None):
            result = subprocess.run(["git","--git-dir="+store,*command], input=data, capture_output=True,env=env)
            if result.returncode:
                raise ValueError("Git rejected the portable graph in " + command[0])
            return result.stdout
        git(["init","--bare","--template=","--object-format="+algorithm])
        for item in portable["objects"]:
            kind, oid = item["type"], item["oid"]
            demand(set(item)=={"base64","type","oid"} and kind in ("tree","blob","commit","tag")
                   and re.fullmatch(r"[a-f0-9]{"+str(object_width)+"}",oid) and oid not in types,"invalid or duplicate Git record")
            raw = base64.b64decode(item["base64"], validate=True)
            demand(kind != "blob" or not raw.startswith(b"version https://git-lfs.github.com/spec/v1"),
                   "external Git LFS content has no included closure")
            expected = hashlib.new(algorithm, (kind+" "+str(len(raw))).encode()+b"\x00"+raw).hexdigest()
            demand(expected == oid and git(["hash-object","-w","-t",kind,"--stdin"], raw).decode().strip()==oid,"wrong Git object ID")
            types[oid]=kind
        demand(roots <= types.keys() and all(types[ref["oid"]]=="tree" for ref in refs if ref["kind"]=="workspace-tree"),"absent or incorrectly typed root")
        # fsck checks object data, topology and referent type. rev-list restricts the comparison to
        # the supplied roots, so a detached but correctly hashed object cannot satisfy the control.
        git(["fsck","--strict","--full","--no-reflogs","--no-dangling",*sorted(roots)])
        ordered = git(["rev-list","--objects","--no-object-names","--stdin"], ("\n".join(sorted(roots))+"\n").encode())
        reached = set(ordered.decode().splitlines())
        demand(reached == types.keys(),"unreachable object or missing member in the transferred Git closure")
        for oid in reached:
            if types[oid] != "tree":
                continue
            for entry in git(["ls-tree","-z",oid]).split(b"\0"):
                if not entry:
                    continue
                metadata, path = entry.split(b"\t",1)
                mode, expected_type, child = metadata.decode().split()
                demand(mode in ("100644","100755","120000","040000") and path and
                       types.get(child)==expected_type,"external submodule or wrong tree referent")
        demand(any(types[oid]=="blob" for oid in reached-roots),"no transitive Git blob to challenge")
    return roots,types
