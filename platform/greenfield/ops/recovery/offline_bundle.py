#!/usr/bin/env python3
"""Package the qualified Linux runtime, or extract a bundle against its external trust anchor."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

sys.dont_write_bytecode=True
TOOLS=Path(__file__).resolve().parent
NOTICE=re.compile(r"^(?:licen[cs]e|copying|notice|copyright)(?:[._-].*)?$",re.I)
MAX=7<<30


def need(value,message):
    if not value:
        raise ValueError(message)


def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1<<20),b""):
            h.update(chunk)
    return h.hexdigest()


def licenses(demo, out):
    notices=out/"licenses"
    notices.mkdir()
    def copy(path,name):
        need(path.is_file() and not path.is_symlink() and path.stat().st_size<=3<<20,"invalid license notice")
        dest=notices/name
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,dest)
    for sub in ("t3","opencode"):
        copy(demo/"source"/sub/"LICENSE",sub+"/LICENSE")
    copy(demo/"tools/node_modules/node-linux-x64/LICENSE","node/LICENSE")
    bun=TOOLS/"notices/Bun-1.4.4-LICENSE.md"
    lock=json.loads((TOOLS.parents[1]/"candidate.lock.json").read_bytes())
    need(lock["toolchain"]["bun"]=="1.4.4" and sha(bun)=="362fe32c954ec829240bd7429c53d705eef08c6bfa45ffc2d02005f857cba4dd",
         "compiled Bun notice differs from source pin")
    copy(bun,"bun/LICENSE.md")
    for folder in ((demo/"source/t3/third-party-licenses", "t3/upstream"),
                   (demo/"source/opencode/packages/app/src/settings/about/notices","opencode/upstream")):
        for path in sorted(folder[0].rglob("*")):
            if path.is_file() and path.suffix.lower() in {".txt",".md",".html",".json"}:
                copy(path,folder[1]+"/"+path.relative_to(folder[0]).as_posix())
    # Build inputs include packages bundled into both executables. Retain
    # available package-root notices once by content, without source or caches.
    index={}
    for name in ("t3","opencode"):
        modules=demo/"source"/name/"node_modules"
        for parent, dirs, files in os.walk(modules,followlinks=False):
            dirs[:]=[d for d in dirs if d not in (".cache",".git")]
            if "package.json" not in files:
                continue
            manifest=Path(parent)/"package.json"
            if manifest.is_symlink() or manifest.stat().st_size>1<<20:
                continue
            try:
                meta=json.loads(manifest.read_bytes())
            except (ValueError,UnicodeError):
                continue
            if not isinstance(meta,dict):
                continue
            label,version=meta.get("name"),meta.get("version")
            if not isinstance(label,str) or not isinstance(version,str) or not re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+",label) or not re.fullmatch(r"[\w.+-]{1,100}",version):
                continue
            item=index.setdefault(label+"@"+version,{"declarations":set(),"notices":set()})
            if isinstance(meta.get("license"),str) and re.fullmatch(r"[A-Za-z0-9 ()/.,_+-]{1,150}",meta["license"]):
                item["declarations"].add(meta["license"])
            for file in files:
                path=Path(parent)/file
                if NOTICE.fullmatch(file) and not path.is_symlink() and path.stat().st_size<=3<<20:
                    hashed=sha(path)
                    if not (notices/"objects"/hashed).exists():
                        copy(path,"objects/"+hashed)
                    item["notices"].add(hashed)
    data={k:{s:sorted(v) for s,v in a.items()} for k,a in sorted(index.items())}
    (notices/"package-notices.json").write_text(json.dumps(data,sort_keys=True)+"\n")


def pack(demo,gen,receipt,prior_node,output):
    import runtime_generation
    import node_patch
    check=json.loads(receipt.read_bytes())
    anchor=check["closure"]["anchor"]
    need(check["verdict"]=="pass" and check["upgrade"]["verdict"]=="pass" and
         check["upgrade"]["sameDatabaseInode"],"need successful offline A/B/A before publication")
    verified=runtime_generation.check(gen,anchor)
    need(verified==check["closure"],"compiled runtime changed since the offline rehearsal")
    allowed={"components","bin","modules","node_modules","source-inputs","tools","worker","runtime.json"}
    if not (gen/"worker").exists():
        allowed.remove("worker")
    need(set(x.name for x in gen.iterdir())==allowed,"unknown generation content")
    output.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage=Path(tmp)
        package=stage/"platform/greenfield"
        ops=package/"ops/recovery";ops.mkdir(parents=True)
        for name in ("verify_toolkit.py","runtime_generation.py","runtime_health.py","component_stage.py",
                     "recovery.py","runtime_switch.py","runtime_upgrade_drill.py","node_patch.py","worker_image.py","native_inference.py"):
            shutil.copyfile(TOOLS/name,ops/name)
        release=package/"ops/release";release.mkdir()
        for name in ("select_routine.py","assess.py","attest.py","assemble.py","scenario_evidence.py","invariant_evidence.py",
                     "registry.json","h2-registry.json","README.md"):
            shutil.copyfile(TOOLS.parent/"release"/name,release/name)
        coverage_registry=Path("qualification/handoff2/TEST_CASE_REGISTRY.json")
        (package/coverage_registry.parent).mkdir(parents=True)
        shutil.copyfile(TOOLS.parents[1]/coverage_registry,package/coverage_registry)
        acceptance=package/"acceptance";acceptance.mkdir()
        for name in ("freeze.py","verify.py"):
            shutil.copyfile(TOOLS.parents[1]/"acceptance"/name,acceptance/name)
        owner=package/"ops/organization"
        owner.mkdir()
        for name in ("control.py","portable.py","grant.py","controller.py","seal.py","resume.py",
                     "workspace.py","README.md","runtime.md"):
            shutil.copyfile(TOOLS.parent/"organization"/name,owner/name)
        worker=package/"worker";worker.mkdir()
        for name in ("image.lock.json","worker.py","worker_capture.py"):
            shutil.copyfile(TOOLS.parents[1]/"worker"/name,worker/name)
        # The exact older package enables local A/B/A without download on the receiving host.
        patches=stage/"toolchain";patches.mkdir()
        with tempfile.TemporaryDirectory(dir=stage.parent) as scratch:
            node_patch.unpack_node(prior_node,Path(scratch)/"old-node")
        shutil.copyfile(prior_node,patches/node_patch.ARCHIVE)
        shutil.copyfile(TOOLS/"OFFLINE-KIT.md",stage/"README.md")
        shutil.copyfile(receipt,stage/"offline-install.json")
        licenses(demo,stage)
        system={}
        for exe in ("node","opencode"):
            result=subprocess.check_output(["readelf","-d",gen/"bin"/exe],text=True,env={"PATH":os.defpath,"LC_ALL":"C"})
            system[exe]=sorted(set(re.findall(r"\(NEEDED\).*?\[([^]\n]+)\]",result)))
        (stage/"kit.json").write_text(json.dumps({"buildMachine":platform.machine(),"observedGlibc":os.confstr("CS_GNU_LIBC_VERSION"),
            "hostDynamicDependencies":system,"format":"sobol.offline-engineering-kit.v1","generation":anchor,
            "generationBytes":verified["bytes"],"modules":verified["modules"],"officialProductionRelease":False,
            "workerOciSeparate":True,"alternateNode":"26.13.0"},sort_keys=True)+"\n")
        archive=output/"sobol-engineering-linux-x64.tar.gz"
        with tarfile.open(archive,"x:gz",compresslevel=2,dereference=False) as tar:
            for child in sorted(stage.iterdir()):
                tar.add(child,arcname=child.name,recursive=True)
            def reviewed(entry):
                parts=PurePosixPath(entry.name).parts
                need(not set(parts)&{".git",".npmrc",".env"},"private or checkout-only file in generation")
                entry.uname=entry.gname=""
                entry.uid=entry.gid=0
                return entry
            tar.add(gen,arcname="generation",recursive=True,filter=reviewed)
    installer=output/"extract_kit.py"
    shutil.copyfile(Path(__file__).resolve(),installer)
    shutil.copyfile(TOOLS/"OFFLINE-KIT.md",output/"README.md")
    result={"format":"sobol.offline-delivery.v1","tarSha256":sha(archive),"tarBytes":archive.stat().st_size,
            "extractorSha256":sha(installer),
            "generation":anchor,"generationBytes":verified["bytes"],"modules":verified["modules"]}
    (output/"delivery.json").write_text(json.dumps(result,sort_keys=True)+"\n")
    return result


def extract(archive,anchor,dest):
    need(bool(re.fullmatch(r"[a-f0-9]{64}",anchor)),"unexpected archive digest")
    need(not dest.exists() and not dest.is_symlink(),"choose a new destination")
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix=".unpack-kit-") as tmp:
        stage=Path(tmp)/"kit";stage.mkdir(mode=0o700)
        # Authenticate exactly the bytes that may be extracted. A download
        # path can be replaced, or rewritten, between separate file opens.
        frozen=Path(tmp)/"authenticated.tar.gz"
        h=hashlib.sha256(); packed=0
        fd=os.open(archive,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as source,frozen.open("xb") as copy:
            need(stat.S_ISREG(os.fstat(source.fileno()).st_mode),"expected a regular archive")
            for chunk in iter(lambda:source.read(1<<20),b""):
                packed+=len(chunk)
                need(packed<=MAX,"oversized transport archive")
                h.update(chunk);copy.write(chunk)
        need(h.hexdigest()==anchor,"archive digest differs from independent receipt")
        seen=set();links={};total=0
        with tarfile.open(frozen,mode="r|gz") as tar:
            for entry in tar:
                key=PurePosixPath(entry.name)
                need(str(key)==entry.name and not key.is_absolute() and key.parts and ".." not in key.parts and
                     entry.name not in seen and len(seen)<155000 and not set(key.parts)&{".git",".npmrc",".env"},
                     "unsupported archive member")
                seen.add(entry.name)
                path=stage/entry.name
                if entry.issym():
                    target=posixpath.normpath(posixpath.join(str(key.parent),entry.linkname))
                    need(key.parts[0]=="generation" and not posixpath.isabs(entry.linkname) and
                         target.startswith("generation/"),"link escapes the qualified generation")
                    links[path]=entry.linkname
                elif entry.isdir():
                    path.mkdir(mode=0o700,parents=True,exist_ok=True)
                else:
                    need(entry.isfile() and not entry.islnk() and 0<=entry.size<=MAX-total,"unsupported archive content")
                    total+=entry.size
                    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                    with path.open("xb") as target,tar.extractfile(entry) as source:
                        shutil.copyfileobj(source,target,1<<20)
                    path.chmod(entry.mode&0o700)
        for path,target in links.items():
            need(not path.exists() and not any(p in links for p in path.parents),"overlapping archive links")
            path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            path.symlink_to(target)
        expected={"generation","README.md","toolchain","licenses","platform","offline-install.json","kit.json"}
        need({p.name for p in stage.iterdir()}==expected and all(p.resolve(strict=True).is_relative_to(stage/"generation") for p in links),
             "incomplete engineering kit or unresolved link")
        record=json.loads((stage/"kit.json").read_bytes())
        need(record["format"]=="sobol.offline-engineering-kit.v1" and sha(stage/"generation/runtime.json")==record["generation"],
             "runtime identity differs from kit")
        # Linux renameat2 RENAME_NOREPLACE prevents races with an existing installation.
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.renameat2(-100,os.fsencode(stage),-100,os.fsencode(dest),1):
            code=ctypes.get_errno();raise OSError(code,os.strerror(code))
    return {"tarSha256":anchor,"uncompressedRegularBytes":total,"entries":len(seen),"generation":record["generation"]}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    commands=p.add_subparsers(dest="op",required=True)
    save=commands.add_parser("pack")
    for name in ("demo","generation","receipt","prior_node","output"):
        save.add_argument(name,type=Path)
    load=commands.add_parser("extract")
    load.add_argument("archive",type=Path);load.add_argument("anchor");load.add_argument("destination",type=Path)
    args=p.parse_args()
    try:
        result=pack(args.demo,args.generation,args.receipt,args.prior_node,args.output) if args.op=="pack" else extract(args.archive,args.anchor,args.destination)
        print(json.dumps(result,sort_keys=True))
    except (ValueError,KeyError,OSError,RuntimeError,tarfile.TarError,EOFError) as exc:
        p.exit(1,f"Offline engineering bundle stopped: {exc}\n")
