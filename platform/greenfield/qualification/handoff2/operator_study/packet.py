"""Prepare pinned installed Office evidence and invoke the release's independent grader."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import office_visual_review as official

FIXTURE = HERE.parent / "fixtures/organization.fixture.v1.json"


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read(path):
    return json.loads(path.read_bytes())


def check(ok, text):
    if not ok:
        raise ValueError(text)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def member(root, name):
    return official.resolve_file(root, name)


def git_metadata(path):
    return json.loads(subprocess.check_output(["gh", "api", "repos/dimkk/sobol5/" + path]))


def init(args):
    check(re.fullmatch(r"[a-f0-9]{40}", args.source) and all(re.fullmatch(r"[a-f0-9]{64}", s)
          for s in (args.subject, args.runtime, args.generation)), "Expected full source and frozen SHA values")
    run = git_metadata(f"actions/runs/{args.run}")
    check(run["head_sha"] == args.source and run["path"] == ".github/workflows/candidate.yml", "Wrong candidate run")
    sys.path.insert(0,str(HERE.parents[2] / "ops/release"))
    from assess import H2_PROFILE, object_record, validate_h2_delivery
    dossier=args.frozen/"dossier"
    initial=object_record(dossier/"manifest.json",args.manifest)
    subject=object_record(dossier/"subject.json",args.subject)
    check(initial["receipts"]==[] and initial["subject"]==args.subject and subject["profile"]==H2_PROFILE,
          "Expected the original empty Handoff 2 freeze")
    scope=subject["inputs"]["migrationScope"]
    check(object_record(dossier/"objects"/scope,scope)["source"]==args.source,"Freeze contains a different candidate")
    delivery,_=validate_h2_delivery(dossier,subject["inputs"])
    check((delivery["tarSha256"],delivery["generation"])==(args.runtime,args.generation),"Frozen installation differs")
    work = args.work
    work.mkdir(mode=0o700,parents=True, exist_ok=False)
    (work/"originals").mkdir()
    write(work/"identity.json", {"source":args.source,"subject":args.subject,"runtime":args.runtime,
        "generation":args.generation,"manifest":args.manifest,"run":args.run,"normativeFixture":digest(FIXTURE)})
    blank = {k: {"source":"", "pointers":[], "identityFile":"", "runtimePointer":"", "generationPointer":"","contextFile":"",
        "organizationPointer":"", "readPointPointer":"", "overview":None, "instruction":""} for k in official.TASKS}
    write(work/"plan.json", {"tasks":blank, "visualRoutes":{k:[] for k in official.VISUALS}})
    write(work/"artifacts.json", {})
    print(work/"plan.json")


def attach(args):
    identity = read(args.work/"identity.json")
    meta = git_metadata(f"actions/artifacts/{args.artifact}")
    check(meta["workflow_run"]["id"] == identity["run"] and meta["workflow_run"]["head_sha"] == identity["source"]
          and meta["digest"] == "sha256:"+args.sha256, "Artifact is outside the pinned candidate")
    index = read(args.work/"artifacts.json")
    key = str(args.artifact)
    check(key not in index, "Artifact already registered")
    import tempfile
    with tempfile.TemporaryDirectory(dir=args.work) as temp:
        stage = Path(temp)
        archive = args.archive
        if archive is None:
            archive = stage/"input.zip"
            with archive.open("wb") as stream:
                subprocess.run(["gh","api",f"repos/dimkk/sobol5/actions/artifacts/{key}/zip"],stdout=stream,check=True)
        check(digest(archive) == args.sha256 and archive.stat().st_size == meta["size_in_bytes"], "Wrong source ZIP")
        extracted = stage/"members"
        extracted.mkdir()
        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()
            check(len(entries) == len({e.filename for e in entries}), "Ambiguous ZIP members")
            for entry in entries:
                name=PurePosixPath(entry.filename)
                check(not name.is_absolute() and ".." not in name.parts and "\\" not in entry.filename
                      and not stat.S_ISLNK(entry.external_attr >> 16), "Unsafe original member")
                if entry.is_dir():
                    continue
                target=extracted/name
                target.parent.mkdir(parents=True,exist_ok=True)
                with bundle.open(entry) as src,target.open("xb") as dst:
                    shutil.copyfileobj(src,dst)
        extracted.rename(args.work/"originals"/key)
    index[key]={"name":meta["name"],"sha256":args.sha256,"run":identity["run"],"source":identity["source"]}
    write(args.work/"artifacts.json",index)


def bind(work, visual_roots):
    from urllib.parse import quote, urlencode
    identity = read(work/"identity.json")
    check(digest(FIXTURE) == identity["normativeFixture"], "Normative organization fixture changed")
    known = read(work/"artifacts.json")
    files = work/"originals"
    def source(name):
        check(isinstance(name,str) and PurePosixPath(name).parts and PurePosixPath(name).parts[0] in known,
              "Select a file from a pinned original ZIP")
        return member(files,name)
    official_roots = []
    for name in visual_roots:
        parts=PurePosixPath(name).parts
        check(parts and parts[0] in known, "Unknown visual artifact")
        directory=(files/name).resolve(strict=True)
        check(directory.is_dir() and directory.is_relative_to(files.resolve()), "Wrong visual directory")
        official_roots.append(directory)
    bundle=official.build(official_roots)
    check(all((p["runtimeSha256"],p["generation"]) == (identity["runtime"],identity["generation"])
              for p in bundle["installedGenerations"]), "Visual receiver used another installation")
    shots={}
    for label, item in bundle["screenshots"].items():
        matches=[p for r in official_roots for p in r.rglob(item["file"]) if p.is_file() and digest(p)==item["sha256"]]
        check(matches and item["installedReceiptSha256"],"Missing authenticated installed screenshot "+label)
        shots[label]=str(matches[0].relative_to(work.resolve()))
    write(work/"dossier.json",bundle)
    oracle={"dossierSha256":digest(work/"dossier.json"),"tasks":{}}
    public={}
    plan_document=read(work/"plan.json")
    plan=plan_document["tasks"]
    check(set(plan)==set(official.TASKS),"The study needs the ten canonical tasks")
    for key, task in plan.items():
        src=source(task["source"])
        idf=source(task["identityFile"])
        check(PurePosixPath(task["source"]).parts[0]==PurePosixPath(task["identityFile"]).parts[0],
              "Answer and installed identity must belong to one original ZIP")
        record, proof=read(src),read(idf)
        ptr=official.pointer
        check(ptr(proof,task["runtimePointer"])==identity["runtime"] and ptr(proof,task["generationPointer"])==identity["generation"],
              "Answer belongs to another installation")
        check(isinstance(task["pointers"],list) and task["pointers"] and all(ptr(record,p) is not None for p in task["pointers"]),
              "Missing canonical answer")
        context_name=task.get("contextFile") or task["source"]
        check(PurePosixPath(context_name).parts[0]==PurePosixPath(task["source"]).parts[0],
              "Displayed read point and answer must belong to one original ZIP")
        context=read(source(context_name))
        cut=ptr(context,task["readPointPointer"]); org=ptr(context,task["organizationPointer"])
        check(isinstance(org,str) and org and isinstance(cut,dict) and isinstance(cut.get("branchId"),str)
              and cut["branchId"] and type(cut.get("commitSeq")) is int and cut["commitSeq"]>=0,
              "Expected exact installed organization, branch and commit cut")
        check(type(task["overview"]) is bool and isinstance(task["instruction"],str) and task["instruction"].strip(),
              "Specify task scope and overview classification before collecting responses")
        oracle["tasks"][key]={"file":str(src.relative_to(work.resolve())),"sha256":digest(src),"pointers":task["pointers"],"overview":task["overview"]}
        public[key]={"instruction":task["instruction"],"prompt":official.TASKS[key],"path":"/office/"+quote(org,safe="")+"?"+urlencode({"branch":cut["branchId"],"cut":cut["commitSeq"]})}
    check(any(t["overview"] for t in plan.values()),"No predeclared overview task")
    routes=plan_document["visualRoutes"]
    check(set(routes)==set(official.VISUALS) and all(isinstance(v,list) and v and all(k in public for k in v) for v in routes.values()),
          "Assign actual installed fixture views to each visual group")
    public["visualRoutes"]={key:[public[k]["path"] for k in ids] for key,ids in routes.items()}
    write(work/"oracle.json",oracle); write(work/"pages.json",public); write(work/"shots.json",shots)


def grade(work):
    from sessions import export
    export(work)
    return official.grade(work/"dossier.json",work/"judgments.json",work/"oracle.json",work/"observations.json")


def main():
    p=argparse.ArgumentParser(description=__doc__); commands=p.add_subparsers(dest="command",required=True)
    ini=commands.add_parser("init")
    for n in ("source","subject","runtime","generation","manifest"): ini.add_argument("--"+n,required=True)
    ini.add_argument("--frozen",type=Path,required=True)
    ini.add_argument("--run",type=int,required=True)
    att=commands.add_parser("attach"); att.add_argument("artifact",type=int);att.add_argument("sha256");att.add_argument("--archive",type=Path)
    prepare=commands.add_parser("bind");prepare.add_argument("--visual-root",action="append",default=[])
    commands.add_parser("grade")
    for cmd in commands.choices.values(): cmd.add_argument("--work",type=Path,required=True)
    args=p.parse_args();args.work=args.work.resolve()
    if args.command=="init": init(args)
    elif args.command=="attach": attach(args)
    elif args.command=="bind": bind(args.work,args.visual_root)
    else:
        result=grade(args.work); print(json.dumps(result,ensure_ascii=False,indent=2))
        sys.exit(0 if result["metMeasuredThresholds"] else 1)

if __name__=="__main__":
    main()
