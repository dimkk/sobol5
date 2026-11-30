"""Reproduce the 374af initial dossier and verify its recovery using retained inputs."""
import argparse
import hashlib
import io
import json
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

SELF = Path(__file__).resolve()
sys.path.insert(0, str(SELF.parents[1] / "h2-actions-evidence"))
import importlib.util
spec = importlib.util.spec_from_file_location("asset_io", SELF.parents[1] / "h2-actions-evidence/archive.py")
asset_io = importlib.util.module_from_spec(spec)
spec.loader.exec_module(asset_io)
DRAFT = 463578900
SOURCE = "374af2f992834b6cdedff03de46c6c1b6ccb611b"
SUBJECT = "d5be0002ed29d72507c44322ad3cb929d62751528d6e540f8b6e399cf0d6287c"
MANIFEST = "04ae942c57f1356b82483c1d2cf1559f0aaf38d6eda6a46efeaf500e3adce6ca"
PINS = {
    "source": SOURCE, "runtime": "1c824415f2ad1b62d534b61dd01d6c4e6066b6ce734bbe68bad64bcca8fd5431",
    "generation": "423074f6713ff62f09e5df7f8ee10029275dd77f6b880b1b2728131c91b21d30",
    "extractor": "32408b5a96dcf2dcdb17d75e03d38ea0b843aefb8e671181ffa98f574f5b692c",
    "worker": "b7a1c7b4f0dbecdafe17887b422b4473f0247833fb154958c5893baa67094739",
    "producer": "df6f1d61842b982b8037340a00adfe3275209d279aa22deca8100c49e4a918d5",
}
ASSETS = {
    "runtime.zip": (813315746, "8cffd2de8a3e19a990699bae1b160017332d44402e7e3aa70c0adca0fd3dbdf7"),
    "worker.zip": (813312572, "e669eb291763cbb1a15faa7a8bbe02c75cb7912c70d696aa66e5b33443095520"),
    "producer-receipts.zip": (813318514, "b80c506bcd7a7e0a717e5c70f5b14814363bee79b946cdded9a969e15a560be3"),
}
SIBLING = "36667cdecc609f7c27d52fb08823775f2712eda2ac37fe2284867c634e14b010"
CHECKPOINT = "32e2562e3ebac9904a0db870bae22ef88c9e7263bd680ddce1c31cdeca217d17"


def need(value, msg):
    if not value:
        raise ValueError(msg)


def hashfile(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch_asset(asset_id, expected, path):
    asset_io.download(f"repos/dimkk/sobol5/releases/assets/{asset_id}", path, "application/octet-stream")
    need(hashfile(path) == expected, "retained asset digest " + path.name)


def input_dirs(root, sibling_id):
    inputs = root / "incoming"
    inputs.mkdir()
    archives = dict(ASSETS)
    archives["siblings.zip"] = (sibling_id, SIBLING)
    for name,(asset_id,sha) in archives.items():
        fetch_asset(asset_id, sha, root / name)
    with zipfile.ZipFile(root / "producer-receipts.zip") as z:
        name = next(n for n in z.namelist() if "_15394367418_native-child-checkpoint.zip" in n)
        (root / "checkpoint.zip").write_bytes(z.read(name))
    need(hashfile(root / "checkpoint.zip") == CHECKPOINT, "checkpoint ZIP identity")
    names = {"runtime": ["sobol-engineering-linux-x64.tar.gz","delivery.json","extract_kit.py"],
             "worker": ["worker.oci.tar","oci-delivery.json"], "checkpoint": ["manifest.json","organization.sobol"],
             "siblings":["reviewer-public.pem"]}
    for group,members in names.items():
        dest=inputs/group
        dest.mkdir()
        with zipfile.ZipFile(root/(group+".zip")) as z:
            for name in members:
                with z.open(name) as stream, (dest/name).open("xb") as target:
                    shutil.copyfileobj(stream,target)
    return inputs


def inventory(root):
    return {p.relative_to(root).as_posix(): {"size":p.stat().st_size,"mode":stat.S_IMODE(p.stat().st_mode),
              "sha256":hashfile(p) if p.is_file() else None}
            for p in sorted(root.rglob("*"))}


def source_objects(inputs, sizes, data):
    sources={}
    for p in sorted(inputs.rglob("*")):
        if p.is_file() and p.stat().st_size in sizes:
            sources[hashfile(p)]=["input",p.relative_to(inputs).as_posix()]
    with tarfile.open(inputs/"runtime/sobol-engineering-linux-x64.tar.gz","r|gz") as tar:
        for entry in tar:
            if entry.isfile() and entry.size in sizes:
                with tar.extractfile(entry) as stream:
                    h=hashlib.file_digest(stream,"sha256").hexdigest()
                if h in data:
                    sources[h]=["runtime",entry.name]
    return sources


def recipe(release, inputs, root, sibling_id):
    items=inventory(release)
    by_digest={v["sha256"]:v for v in items.values() if v["sha256"]}
    sources=source_objects(inputs,{v["size"] for v in by_digest.values()},by_digest)
    rec=root/"h2-initial-dossier-d5be0002.zip"
    def write(z,name,data):
        info=zipfile.ZipInfo(name, date_time=(2026,11,30,0,0,0))
        info.compress_type=zipfile.ZIP_DEFLATED
        z.writestr(info,data)
    with zipfile.ZipFile(rec,"w") as z:
        for name,item in items.items():
            if item["sha256"] is None: continue
            item["source"]=sources.get(item["sha256"],["recipe","objects/"+item["sha256"]])
            kind,member=item["source"]
            if kind=="recipe" and member not in z.namelist():
                write(z,member,(release/name).read_bytes())
        write(z,"inventory.json",(json.dumps({"subject":SUBJECT,"manifest":MANIFEST,"source":SOURCE,
              "siblingAssetId":sibling_id,"checksums":items,"extraSourceAssetIds":ASSETS},sort_keys=True,indent=2)+"\n").encode())
    return rec


def restore(rec,inputs,target):
    with zipfile.ZipFile(rec) as z:
        plan=json.loads(z.read("inventory.json"))
        need(plan["subject"]==SUBJECT and plan["manifest"]==MANIFEST, "wrong dossier")
        target.mkdir()
        wanted={}
        for name,item in plan["checksums"].items():
            dest=target/name
            if item["sha256"] is None:
                dest.mkdir(parents=True,exist_ok=True)
                dest.chmod(item["mode"])
                continue
            dest.parent.mkdir(parents=True,exist_ok=True)
            kind,member=item["source"]
            if kind=="runtime": wanted[member]=dest
            elif kind=="input": shutil.copyfile(inputs/member,dest)
            elif kind=="recipe": dest.write_bytes(z.read(member))
            else: raise ValueError("unexpected source")
        with tarfile.open(inputs/"runtime/sobol-engineering-linux-x64.tar.gz","r|gz") as tar:
            for entry in tar:
                dest=wanted.pop(entry.name,None)
                if dest is not None:
                    need(entry.isfile(), "dossier input is not a regular file")
                    with tar.extractfile(entry) as source, dest.open("xb") as output:
                        shutil.copyfileobj(source,output)
        need(not wanted, "missing runtime members")
        for name,item in plan["checksums"].items():
            (target/name).chmod(item["mode"])
        got=inventory(target)
        for item in plan["checksums"].values(): item.pop("source",None)
        for table in (got,plan["checksums"]):
            for item in table.values():
                if item["sha256"] is None: item.pop("size",None)
        need(got==plan["checksums"],"recovery changed file contents, permissions or layout")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["archive","recover"])
    parser.add_argument("root",type=Path)
    parser.add_argument("--builder",type=Path)
    parser.add_argument("--source",type=Path)
    parser.add_argument("--recipe-id",type=int)
    parser.add_argument("--recipe-sha")
    args=parser.parse_args()
    root=args.root.resolve()
    root.mkdir(parents=True)
    if args.mode=="recover":
        rec=root/"h2-initial-dossier-d5be0002.zip"
        fetch_asset(args.recipe_id,args.recipe_sha,rec)
        with zipfile.ZipFile(rec) as z: sibling_id=json.loads(z.read("inventory.json"))["siblingAssetId"]
        restore(rec,input_dirs(root,sibling_id),root/"release")
        return
    siblings=root/"374af2f9_15395115515_synthetic-siblings.zip"
    asset_io.download("repos/dimkk/sobol5/actions/artifacts/15395115515/zip",siblings)
    need(hashfile(siblings)==SIBLING,"unexpected sibling ZIP")
    sibling_id=asset_io.save_asset(DRAFT,siblings,SIBLING)
    inputs=input_dirs(root,sibling_id)
    pins=dict(PINS,checkpoint=hashfile(inputs/"checkpoint/manifest.json"))
    src=args.source.resolve()
    release=root/"frozen"
    args_freeze=[sys.executable,str(args.builder.resolve()/"platform/greenfield/ops/release/freeze_handoff2.py"),
                 str(src),str(inputs),str(release)]
    for k,v in pins.items(): args_freeze.extend(["--"+k,v])
    subprocess.run(args_freeze,check=True)
    need(hashfile(release/"dossier/manifest.json")==MANIFEST,"wrong manifest")
    initial=json.loads((release/"initial-assessment.json").read_bytes())
    need(initial["subject"]==SUBJECT and initial["decision"]=="hold" and len(initial["missing"])==146 and not initial["verified"],"wrong verdict")
    rec=recipe(release,inputs,root,sibling_id)
    digest=hashfile(rec)
    asset=asset_io.save_asset(DRAFT,rec,digest)
    reread=root/"retained.zip"
    fetch_asset(asset,digest,reread)
    restore(reread,inputs,root/"independent-readback")
    print(json.dumps({"status":"verified initial HOLD", "subject":SUBJECT,"manifest":MANIFEST,
          "missing":146,"recipeAsset":asset,"recipeSha256":digest,"siblingAsset":sibling_id,"files":len([p for p in release.rglob("*") if p.is_file()])}))


if __name__=="__main__": main()
