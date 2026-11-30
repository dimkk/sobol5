#!/usr/bin/env python3
"""Preserve one stable private Git worktree, separately recording HEAD, index, files and selected untracked files."""
import argparse
import contextlib
import errno
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tempfile

sys.dont_write_bytecode=True
import discover_git
from native_inventory import git
from stage_inventory import private_dir, canonical, sha, unique_fields

CODEC="sobol.e1.closed-worktree.v1"
OID=re.compile(r"[a-f0-9]{40}")
MODES={"100644","100755"}


class WorktreeProfileError(ValueError):
    """All messages from require are fixed public diagnostics, never source text."""


def require(condition, message):
    if not condition:
        raise WorktreeProfileError(message)


def checked_path(text):
    p=PurePosixPath(text)
    require(isinstance(text,str) and p.parts and str(p)==text and not p.is_absolute() and
            all(x not in (".","..") and x.casefold()!=".git" and not re.search(r"[\x00-\x1f\x7f]",x)
                for x in p.parts) and len(text.encode())<=1024,"unsupported Git path")
    return text


def command(repo,*args,data=None):
    return git(repo,*args,data=data).stdout


def store_obj(repo,kind,raw):
    return command(repo,"hash-object","-w","-t",kind,"--stdin",data=raw).decode().strip()


def build_tree(repo,flat):
    root={}
    for path,(mode,oid) in sorted(flat.items()):
        place=root
        parts=PurePosixPath(checked_path(path)).parts
        for name in parts[:-1]:
            place=place.setdefault(name,{})
            require(isinstance(place,dict),"file/directory collision")
        require(parts[-1] not in place,"conflicting pathname")
        place[parts[-1]]=(mode,oid)
    def make(nodes):
        lines=[]
        for name,v in sorted(nodes.items()):
            mode,kind,obj=("040000","tree",make(v)) if isinstance(v,dict) else (v[0],"blob",v[1])
            lines.append(f"{mode} {kind} {obj}\t{name}\0".encode())
        return command(repo,"mktree","-z",data=b"".join(lines)).decode().strip()
    return make(root)


def flat_entries(raw, *, index=False):
    result={}
    for entry in raw.split(b"\0"):
        if not entry: continue
        meta,name=entry.split(b"\t",1)
        mode,middle,last=meta.decode().split()
        path=checked_path(name.decode())
        require(mode in MODES,"submodule, symlink or unsupported Git entry")
        if index:
            require(last=="0","unmerged index stages require separate reconciliation")
            oid=middle
        else:
            require(middle=="blob","unexpected Git tree entry")
            oid=last
        require(OID.fullmatch(oid) and path not in result,"invalid or duplicate Git entry")
        result[path]=(mode,oid)
    return result


def statuses(raw,selected):
    result=[]
    for row in raw.split(b"\0"):
        if not row:continue
        require(len(row)>=4 and row[2:3]==b" ","unexpected porcelain record")
        state=row[:2].decode()
        path=checked_path(row[3:].decode())
        if state!="??" or path in selected:
            result.append([state,path])
    return sorted(result)


def special(path,data):
    require(not data.startswith(b"version https://git-lfs.github.com/spec/"),"LFS pointers require separate materialization")
    if path.rsplit("/",1)[-1]==".gitattributes":
        require(not re.search(rb"(?:^|\s)[!+-]?(?:filter|working-tree-encoding)(?:[=\s]|$)",data,re.M),
                "custom Git checkout filters require separate qualification")


def read_working(source, name, capacity):
    # Anchor each lookup to an already-open physical directory. A concurrent
    # replacement of an ancestor with a symlink cannot cross the source root.
    with contextlib.ExitStack() as stack:
        directory_flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
        parent=os.open(source,directory_flags)
        stack.callback(os.close,parent)
        parts=PurePosixPath(name).parts
        try:
            for part in parts[:-1]:
                parent=os.open(part,directory_flags,dir_fd=parent)
                stack.callback(os.close,parent)
            fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
        except FileNotFoundError:
            return None
        except OSError as exc:
            if exc.errno in (errno.ELOOP,errno.ENOTDIR):
                raise WorktreeProfileError("linked or non-directory worktree path is unsupported") from exc
            raise
        stream=stack.enter_context(os.fdopen(fd,"rb"))
        before=os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and before.st_size<=capacity,
                "linked, special or oversized worktree file")
        data=stream.read(before.st_size+1)
        def stamp(info):
            return (info.st_dev,info.st_ino,info.st_ctime_ns,info.st_mtime_ns,info.st_size,info.st_mode)
        witness=stamp(before)
        require(len(data)==before.st_size and witness==stamp(os.fstat(fd))==
                stamp(os.stat(parts[-1],dir_fd=parent,follow_symlinks=False)),"working file changed during capture")
        return data,("100755" if before.st_mode&0o100 else "100644"),witness


def observe(source,archive,where,selection,limit):
    scan=discover_git.Scan(source,where,200000,max(limit*3,64<<20),180,None)
    source_git=source/".git"
    require(source_git.is_dir() and not source_git.is_symlink(),"only standalone ordinary worktrees supported")
    transaction_markers=("index.lock","HEAD.lock","packed-refs.lock","shallow.lock","MERGE_HEAD","CHERRY_PICK_HEAD",
                         "REVERT_HEAD","rebase-merge","rebase-apply","BISECT_LOG","sequencer")
    require(not any(os.path.lexists(source_git/n) for n in transaction_markers),
            "source has an active Git operation or lock")
    flags=set()
    obj=scan.object_directory(source_git)
    env=scan.view(source_git,source_git,source,where/"view",flags)|{"GIT_OBJECT_DIRECTORY":str(obj)}
    require(not flags-{"shallow_history"},"custom status config or unsupported source metadata")
    require(not any((where/"view/refs").rglob("*.lock")),"source has an active Git operation or lock")
    attrs=where/"view/info/attributes"
    if attrs.is_file():
        require(not attrs.read_bytes().strip(),"external worktree attributes require separate qualification")
    run=lambda *a:scan.run(list(a),env)
    require(run("rev-parse","--show-object-format").strip()==b"sha1","only SHA-1 Git profile supported")
    head=run("rev-parse","--verify","HEAD^{commit}").decode().strip()
    require(OID.fullmatch(head),"unborn or invalid HEAD")
    head_target=(where/"view/HEAD").read_bytes().strip()
    branch=None
    if head_target.startswith(b"ref: "):
        branch=head_target[5:].decode()
        require(branch.startswith("refs/heads/"),"unsupported symbolic HEAD")
        run("check-ref-format",branch)
    base=flat_entries(run("ls-tree","-r","-z",head))
    idx=flat_entries(run("ls-files","--stage","-z"),index=True)
    debug=run("ls-files","--debug","-z")
    flags=re.findall(rb"\tflags: ([0-9a-fA-F]+)\n",debug)
    require(len(flags)==len(idx) and all(int(f,16)==0 for f in flags),
            "intent-to-add, skip-worktree, assume-unchanged or extended index metadata unsupported")
    untracked={checked_path(x.decode()) for x in run("ls-files","--others","--exclude-standard","-z").split(b"\0") if x}
    require(set(selection)<=untracked,"selection contains an absent, ignored or tracked path")
    require(len(base)+len(idx)+len(selection)<=65536,"file count limit")
    copied=set();used=0
    for path,(_,oid) in list(base.items())+list(idx.items()):
        if oid in copied:
            if path.rsplit("/",1)[-1]==".gitattributes":
                special(path,command(archive,"cat-file","blob",oid))
            continue
        size=int(run("cat-file","-s",oid).strip());used+=size
        require(used<=limit,"snapshot byte limit")
        blob=run("cat-file","blob",oid)
        special(path,blob)
        require(store_obj(archive,"blob",blob)==oid,"source object integrity mismatch")
        copied.add(oid)
    base_tree=build_tree(archive,base)
    require(base_tree==run("rev-parse",head+"^{tree}").decode().strip(),"HEAD tree reconstruction differs")
    commit=run("cat-file","commit",head)
    head_blob=store_obj(archive,"blob",commit)
    live={};other={};stats=[]
    for path in sorted(set(idx)|set(selection)):
        captured=read_working(source,path,limit-used)
        if captured is None:
            require(path in idx,"selected file disappeared")
            stats.append((path,None))
            continue
        data,mode,witness=captured
        used+=len(data)
        stats.append((path,witness))
        special(path,data)
        item=(mode,store_obj(archive,"blob",data))
        (live if path in idx else other)[path]=item
    report=statuses(run("status","--porcelain=v1","-z","--no-renames","--untracked-files=all","--ignore-submodules=all"),set(selection))
    profile={}
    safe_config=(where/"view/config").read_text()
    for field in ("filemode","ignorecase","symlinks"):
        match=re.search(r"^\s*"+field+r"\s*=\s*(true|false)\s*$",safe_config,flags=re.M|re.I)
        if match: profile[field]=match[1].lower()
    digest=sha(canonical(stats))
    data={"format":CODEC,"head":head,"headPayload":head_blob,"branch":branch,"gitConfig":profile,
          "base":base_tree,"index":build_tree(archive,idx),"working":build_tree(archive,live),
          "selected":build_tree(archive,other),"selectedCount":len(other),
          "omittedUntrackedCount":len(untracked-set(selection)),"status":report}
    return data,(digest,sha(canonical(sorted(untracked))))


def capture(source,private_store,selected,limit=256<<20,*,fault=None):
    source=source.resolve(strict=True)
    require(not private_store.resolve().is_relative_to(source) and not source.is_relative_to(private_store.resolve()),
            "keep source and private store separate")
    selection=[checked_path(v) for v in selected]
    require(len(selection)==len(set(selection)) and limit>0,"invalid selection or limit")
    private_dir(private_store)
    repo=private_store/"worktree-assets.git";private_dir(repo)
    command(repo,"init","--bare","--quiet","--template=")
    with tempfile.TemporaryDirectory(dir=private_store,prefix=".observing-") as tmp:
        def capture_once(n):
            place=Path(tmp)/n;place.mkdir(mode=0o700)
            return observe(source,repo,place,selection,limit)
        first,witness=capture_once("first")
        if fault:fault()
        again,next_witness=capture_once("second")
        require(first==again and witness==next_witness,"worktree changed across observation passes")
    manifest=store_obj(repo,"blob",canonical(first))
    entries=[("100644","blob",manifest,"manifest.json"),("100644","blob",first["headPayload"],"head.payload")]
    entries.extend(("040000","tree",first[k],k) for k in ("base","index","working","selected"))
    tree=command(repo,"mktree","-z",data=b"".join(f"{m} {t} {o}\t{n}\0".encode() for m,t,o,n in entries)).decode().strip()
    ref="refs/sobol/worktrees/"+tree
    result=git(repo,"update-ref",ref,tree,"0"*40,check=False)
    if result.returncode:
        require(command(repo,"rev-parse","--verify",ref).decode().strip()==tree,"private snapshot pin conflict")
    return {"format":CODEC,"snapshot":tree,"selectedUntracked":first["selectedCount"],
            "excludedUntracked":first["omittedUntrackedCount"]}


def restore(store,expected,destination):
    require(OID.fullmatch(expected) and not destination.exists() and not destination.is_symlink(),"new private destination required")
    physical_parent=destination.parent.resolve(strict=True)
    store=store.resolve(strict=True)
    require(not physical_parent.is_relative_to(store) and
            not any(os.path.lexists(p/".git") for p in (physical_parent,*physical_parent.parents)),
            "restore outside existing worktrees and the private object store")
    repo=store/"worktree-assets.git"
    require(command(repo,"rev-parse","--verify","refs/sobol/worktrees/"+expected).decode().strip()==expected,
            "unknown private worktree checkpoint")
    rec=json.loads(command(repo,"cat-file","blob",expected+":manifest.json"),object_pairs_hook=unique_fields)
    require(rec["format"]==CODEC and OID.fullmatch(rec["head"]),"unsupported checkpoint format")
    for k in ("base","index","working","selected"):
        require(command(repo,"rev-parse","--verify",expected+":"+k).decode().strip()==rec[k],"checkpoint pin differs")
    with tempfile.TemporaryDirectory(dir=destination.parent,prefix=".restoring-worktree-") as t:
        result=Path(t)/"tree";result.mkdir(mode=0o700)
        target=result/".git";target.mkdir(mode=0o700)
        command(target,"init","--bare","--quiet","--template=")
        command(target,"config","core.bare","false")
        command(target,"config","core.hooksPath","/dev/null")
        for key,v in rec["gitConfig"].items():
            require(key in ("filemode","ignorecase","symlinks") and v in ("true","false"),"invalid status config")
            command(target,"config","core."+key,v)
        # Transfer only this private immutable root and its closure. The exact
        # historical HEAD is stored as a blob so its ancestor history is excluded.
        packed=command(repo,"pack-objects","--stdout","--revs",data=(expected+"\n").encode())
        command(target,"index-pack","--stdin",data=packed)
        commit=command(target,"cat-file","blob",expected+":head.payload")
        require(store_obj(target,"commit",commit)==rec["head"] and
                command(target,"rev-parse","--verify",rec["head"]+"^{tree}").decode().strip()==rec["base"],
                "original HEAD differs")
        if any(line.startswith(b"parent ") for line in commit.split(b"\n\n",1)[0].splitlines()):
            (target/"shallow").write_text(rec["head"]+"\n")
        branch=rec["branch"]
        if branch is not None:
            require(branch.startswith("refs/heads/"),"unsupported restored HEAD")
            command(target,"check-ref-format",branch)
            command(target,"symbolic-ref","HEAD",branch)
            command(target,"update-ref",branch,rec["head"])
        else:
            command(target,"update-ref","--no-deref","HEAD",rec["head"])
        command(target,"read-tree",rec["index"])
        files={}
        for name in ("working","selected"):
            saved=flat_entries(command(target,"ls-tree","-r","-z",rec[name]))
            require(not files.keys() & saved.keys(),"working path collision")
            files.update(saved)
        for name,(mode,oid) in sorted(files.items()):
            path=result/name;path.parent.mkdir(parents=True,exist_ok=True)
            with path.open("xb") as f:f.write(command(target,"cat-file","blob",oid))
            path.chmod(0o700 if mode=="100755" else 0o600)
        status=command(target,"--work-tree="+str(result),"status","--porcelain=v1","-z","--no-renames",
                       "--untracked-files=all","--ignore-submodules=all")
        require(statuses(status,set(flat_entries(command(target,"ls-tree","-r","-z",rec["selected"]))))==rec["status"],
                "restored Git status differs from selected source scope")
        # Do not overwrite existing paths even if two restore commands race.
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.renameat2(-100,os.fsencode(result),-100,os.fsencode(destination),1):
            code=ctypes.get_errno();raise OSError(code,os.strerror(code))
    return {"format":CODEC,"restored":True,"selectedUntracked":rec["selectedCount"],
            "excludedUntracked":rec["omittedUntrackedCount"]}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    subs=p.add_subparsers(dest="operation",required=True)
    save=subs.add_parser("capture");save.add_argument("source",type=Path);save.add_argument("store",type=Path)
    save.add_argument("--untracked-json",required=True,type=Path);save.add_argument("--max-bytes",type=int,default=256<<20)
    load=subs.add_parser("restore");load.add_argument("store",type=Path);load.add_argument("snapshot")
    load.add_argument("destination",type=Path)
    a=p.parse_args()
    try:
        if a.operation=="capture":
            require(a.untracked_json.stat().st_size<1<<20,"selection too large")
            selection=json.loads(a.untracked_json.read_bytes())
            require(isinstance(selection,list),"expected explicit selected paths")
            out=capture(a.source,a.store,selection,a.max_bytes)
        else:
            out=restore(a.store,a.snapshot,a.destination)
        print(json.dumps(out,sort_keys=True))
    except (WorktreeProfileError,discover_git.Gap) as e:
        p.exit(2,"private worktree scope incomplete: "+str(e)+"\n")
    except (ValueError,KeyError,TypeError,OSError,RuntimeError,subprocess.SubprocessError):
        # Git errors and pathnames can contain private source text.
        p.exit(2,"private worktree capture or recovery incomplete; check the supported scope and source stability\n")
