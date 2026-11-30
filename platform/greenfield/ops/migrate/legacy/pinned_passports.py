#!/usr/bin/env python3
"""Project technical passports at pinned Git revisions into a private inactive native T3 fixture."""
import argparse
import base64
from collections import Counter, defaultdict
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid
import yaml

sys.dont_write_bytecode = True
from import_capture import Store, canonical, equal, ident, load, native, private_dir, put, read, require, sha

CODEC = "sobol.e1.pinned-passports.v1"
HEX = re.compile(r"[0-9a-f]{40}")
REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
META = {"status", "version", "model", "runtime"}
REL = {"id", "definition_id", "parent", "children"}
LIMIT = 128 << 10


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        require(isinstance(node,yaml.MappingNode), "invalid mapping")
        names = [self.construct_object(k, deep=False) for k,_ in node.value]
        require(all(isinstance(k,str) for k in names) and len(set(names)) == len(names),
                "ambiguous YAML keys")
        return super().construct_mapping(node,deep=deep)


def parse_yaml(raw):
    require(len(raw) <= LIMIT, "oversized passport")
    text = raw.decode("utf8")
    def decode(body):
        tokens, depth = 0, 0
        for token in yaml.scan(body,Loader=Loader):
            tokens += 1
            require(tokens <= 8192 and not isinstance(token,(yaml.AliasToken,yaml.AnchorToken,yaml.TagToken)),
                    "unsupported YAML structure")
            if isinstance(token,(yaml.BlockMappingStartToken,yaml.BlockSequenceStartToken,
                                 yaml.FlowMappingStartToken,yaml.FlowSequenceStartToken)):
                depth += 1
            elif isinstance(token,(yaml.BlockEndToken,yaml.FlowMappingEndToken,yaml.FlowSequenceEndToken)):
                depth -= 1
            require(depth <= 24, "excessive YAML nesting")
        doc = yaml.load(body,Loader=Loader)
        require(isinstance(doc,dict), "expected passport mapping")
        return doc
    try:
        return decode(text), "standardYaml"
    except yaml.scanner.ScannerError as error:
        # Some historical passports contain unquoted ': ' inside a one-line
        # purpose. It is quarantined; individually quote that scalar before
        # safe parsing, without interpreting command text or guessing other fields.
        lines = text.splitlines(keepends=True)
        line = error.problem_mark.line
        if line >= len(lines):
            raise
        match = re.fullmatch(r"purpose:[ ]+([^\[\]{}!&*|>'\"#\s][^\r\n]*)\r?\n?",lines[line])
        if not match or ": " not in match[1] or error.problem_mark.column <= len("purpose:"):
            raise
        lines[line] = "purpose: " + json.dumps(match[1]) + "\n"
        return decode("".join(lines)), "legacyPurpose"


def inventory(raw):
    expected = {}
    for repo in load(raw)["repositories"]:
        name, rev = repo["repository"], repo["source_commit"]
        require(isinstance(name,str) and REPO.fullmatch(name) and HEX.fullmatch(rev), "invalid pinned source")
        for role in repo["roles"]:
            home, oid = role["home"], role["passport_blob_sha"]
            require(isinstance(home,str) and re.fullmatch(r"matryoshkas/[^/\x00-\x1f]{1,128}",home) and
                    home.split("/")[-1] not in {".",".."} and HEX.fullmatch(oid), "invalid passport locator")
            require(role.get("repository",name) == name and role.get("source_commit",rev) == rev,
                    "source pin disagrees")
            key = (name,home)
            require(key not in expected and len(expected) < 4096,"duplicate or excessive pinned homes")
            expected[key] = (rev,oid)
    require(expected,"empty inventory")
    return expected


def verify_blob(raw, oid):
    require(len(raw) <= LIMIT and hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()==oid,
            "passport Git object disagrees with source pin")


def connector_rows(path, expected):
    supplied = {}
    total = 0
    with path.open("rb") as stream:
        while line := stream.readline((LIMIT*2)+1):
            require(len(line) <= LIMIT*2, "oversized transport record")
            row = load(line)
            key = row["repo"],row["home"]
            require(key not in supplied and key in expected and expected[key] == (row["ref"],row["oid"]),
                    "transport record outside pinned inventory")
            raw = base64.b64decode(row["b64"],validate=True)
            total += len(raw)
            require(total <= 64 << 20, "private transport size bound exceeded")
            verify_blob(raw, row["oid"])
            supplied[key] = raw
    require(supplied.keys() == expected.keys(), "pinned passport missing from transport")
    return supplied


def source_git(repo, *args):
    env = {"PATH":os.defpath,"GIT_CONFIG_GLOBAL":os.devnull,"GIT_CONFIG_NOSYSTEM":"1","GIT_NO_LAZY_FETCH":"1",
           "GIT_ALLOW_PROTOCOL":"","GIT_NO_REPLACE_OBJECTS":"1","LC_ALL":"C"}
    return subprocess.check_output(["git","--literal-pathspecs","-C",repo,"-c","core.hooksPath=/dev/null",*args],
                                   env=env,stderr=subprocess.DEVNULL)


def git_coverage(mapping, expected):
    """Walk pinned Git tree metadata independently; never open an unlisted blob."""
    require(set(mapping)=={r for r,_ in expected},"repository mapping differs from inventory")
    counts=Counter()
    discovered={}
    for repo,path in mapping.items():
        revisions={rev for (r,_),(rev,_) in expected.items() if r==repo}
        require(len(revisions)==1,"expected one historical revision per repository")
        rev=revisions.pop()
        entries=source_git(path,"ls-tree","-z",rev+":matryoshkas").split(b"\0")
        require(len(entries)<=16385,"home directory scope limit")
        for entry in entries:
            if not entry:
                continue
            header,name=entry.split(b"\t",1)
            _,kind,tree=header.split()
            if kind!=b"tree":
                continue
            counts["homeDirectories"]+=1
            passport=source_git(path,"ls-tree","-z",tree.decode(),"--","MATRYOSHKA.yaml")
            if not passport:
                continue
            header,filename=passport.rstrip(b"\0").split(b"\t",1)
            mode,kind,oid=header.split()
            if kind!=b"blob" or mode not in (b"100644",b"100755"):
                counts["unsupportedPassportEntries"]+=1
                continue
            require(filename==b"MATRYOSHKA.yaml","unexpected passport tree response")
            discovered[repo,"matryoshkas/"+os.fsdecode(name)]=(rev,oid.decode())
    counts["independentlyEnumeratedPassports"]=len(discovered)
    counts["matchingPins"]=sum(expected.get(k)==v for k,v in discovered.items())
    counts["unlistedOrDifferent"]=len(discovered)-counts["matchingPins"]
    counts["missingOrDifferent"]=len(expected)-counts["matchingPins"]
    return dict(counts)


def git_rows(mapping, expected):
    require(set(mapping)=={r for r,_ in expected}, "repository mapping differs from inventory")
    supplied = {}
    total = 0
    for (repo,home),(rev,oid) in expected.items():
        def git(*args):
            return source_git(mapping[repo],*args)
        path = home + "/MATRYOSHKA.yaml"
        entry = git("ls-tree","-z",rev,"--",path)
        require(entry in [f"{mode} blob {oid}\t{path}\0".encode() for mode in ("100644","100755")],
                "passport path, type or revision differs")
        require(int(git("cat-file","-s",oid)) <= LIMIT, "oversized Git passport")
        raw = git("cat-file","blob",oid)
        total += len(raw)
        require(total <= 64 << 20, "private passport size bound exceeded")
        verify_blob(raw,oid)
        supplied[(repo,home)] = raw
    return supplied


def assertion_coverage(raw, observed):
    historical, source = Counter(), Counter()
    for repo in load(raw)["repositories"]:
        for role in repo["roles"]:
            address = repo["repository"],role["home"]
            if "declared_parent" not in role and "declared_children" not in role:
                continue
            try:
                doc,_ = parse_yaml(observed[address])
            except (yaml.YAMLError, ValueError, TypeError, UnicodeError, RecursionError):
                doc = {}
            for result, parent, children in ((historical,role.get("declared_parent"),role.get("declared_children")),
                                             (source,doc.get("parent"),doc.get("children"))):
                if isinstance(parent,str):
                    result[address,"parent",parent] += 1
                if isinstance(children,list):
                    for child in children:
                        if isinstance(child,str):
                            result[address,"children",child] += 1
    return {"inventoryAssertions":sum(historical.values()),"passportAssertions":sum(source.values()),
            "matchedAssertions":sum((historical & source).values()),
            "inventoryOnlyAssertions":sum((historical - source).values()),
            "passportOnlyAssertions":sum((source - historical).values())}


def build(dataset, expected, observed):
    counts = Counter(repositories=len({r for r,_ in expected}),passports=len(observed))
    models, local, global_ids = {},defaultdict(list),defaultdict(list)
    def token(*parts):
        return ident(CODEC,dataset,*parts)
    for address,raw in sorted(observed.items()):
        repo,home = address
        key = "p."+token("origin",repo,home)[:38]
        require(key not in models,"target key collision")
        obj,codec={}, "unparsed"
        try:
            obj,codec = parse_yaml(raw)
        except (yaml.YAMLError,ValueError,TypeError,UnicodeError,RecursionError):
            pass
        counts[codec]+=1
        record={"key":key,"sourceCommit":expected[address][0],"sourceBlob":expected[address][1],
                "locator":token("locator",*address),"codec":codec,"metadata":{},"quarantine":[],"relations":[]}
        for field, value in obj.items():
            if field in META and (value is None or type(value) in (str,int)):
                # No imported executable, model name, command, identity label or credential is persisted.
                record["metadata"][field]=token("value",field,str(value))
            elif field not in REL:
                record["quarantine"].append(token("unknown-field",field))
        labels=[obj[k] for k in ("id","definition_id") if isinstance(obj.get(k),str) and obj[k]]
        for label in set(labels):
            local[repo,label].append(key)
            global_ids[label].append(key)
        for name in ("id","definition_id"):
            if name in obj and not isinstance(obj[name],str):
                record["quarantine"].append(token("invalid-field",name))
        for name in ("parent","children"):
            if name not in obj or obj[name] is None:
                continue
            values = [obj[name]] if name=="parent" else obj[name]
            if not isinstance(values,list) or any(not isinstance(x,str) or not x for x in values):
                record["quarantine"].append(token("invalid-field",name))
                continue
            for ordinal,value in enumerate(values):
                record["relations"].append({"kind":name,"ordinal":ordinal,"declared":value})
        models[key]=(repo,record)
    parents={}
    for key,(repo,rec) in models.items():
        for edge in rec["relations"]:
            label=edge.pop("declared")
            targets=local.get((repo,label),[]) or global_ids.get(label,[])
            edge["declaration"]=token("declared-id",label)
            if len(targets)==1 and targets[0]!=key:
                edge.update(resolution="resolved",target=targets[0])
                if edge["kind"]=="parent":
                    parents[key]=targets[0]
            else:
                edge["resolution"]="ambiguous" if targets else "unresolved"
            counts[edge["resolution"]+"Relations"]+=1
        counts["quarantinedFields"]+=len(rec["quarantine"])
    # Structural parentage must form a forest. Preserve cyclic assertions in
    # the ordered evidence, while omitting those edges from executable hierarchy.
    cyclic=set()
    for key in parents:
        path=[]
        node=key
        while node in parents and node not in path:
            path.append(node)
            node=parents[node]
        if node in path:
            cyclic.update(path[path.index(node):])
    counts["cyclicParents"]=len(cyclic)
    for key in cyclic:
        parents.pop(key)
    return {k:record for k,(_,record) in models.items()},parents,dict(counts)


def apply(dataset, expected, observed, root, cli, epoch):
    dataset=str(uuid.UUID(dataset))
    models,parents,counts=build(dataset,expected,observed)
    private_dir(root)
    store=Store(root)
    native_db=root/"passports.sqlite"
    branch="e1-passports-"+ident(CODEC,dataset)[:16]
    marker=sha(canonical({"codec":CODEC,"dataset":dataset,"records":models}))
    def summary(count):
        return {"codec":CODEC,**counts,"nativeEntities":count,"originalsRetainedAtSource":len(models),
                "historicalOnly":True,"productionActivated":False}
    operations=root/"passport-operations"
    private_dir(operations)
    with (operations/".lock").open("a+b") as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        receipt_id=ident(CODEC+"/transition",marker,epoch)
        pending=operations/"pending"
        receipt=operations/receipt_id
        if pending.exists():
            require(read(pending,256)==receipt_id.encode(), "finish the interrupted update first")
        native(cli,native_db,{"op":"init","branch":branch})
        def view(at=None):
            return native(cli,native_db,{"op":"view","branch":branch,**({"at":at} if at is not None else {})})
        if receipt.exists():
            old=load(read(receipt,8192))
            previous=view(old["at"])["entities"]
            require(sha(canonical(previous))==old["target"] and old["summary"]==summary(len(previous)),
                    "historical target or summary changed")
            for entity in previous:
                for ref in entity["refs"]:
                    oid=ref["oid"]
                    require(store.git("cat-file","-t",oid).strip()==b"blob" and
                            store.git("for-each-ref","--format=%(objectname)","refs/sobol/legacy-assets/"+oid).strip().decode()==oid,
                            "historical reference lost its pin")
            if pending.exists():
                pending.unlink()
            return old["summary"]
        current=view()
        if not pending.exists():
            require(current["at"]==epoch,"stale expected revision")
            put(operations,"pending",receipt_id.encode())
        before={e["key"]:e for e in current["entities"]}
        require(all(k.startswith("p.") and e["kind"]=="matryoshka" and e["state"]=="legacy-disabled"
                    for k,e in before.items()),"unexpected active target content")
        at=current["at"]
        pending_nodes=dict(models)
        done=set()
        while pending_nodes:
            ready=sorted(k for k in pending_nodes if k not in parents or parents[k] in done)
            require(ready,"unable to order structural roots")
            for k in ready:
                data=dict(pending_nodes.pop(k))
                quarantine=data.pop("quarantine")
                facts=store.blob(canonical(data))
                quarantine_oid=store.blob(canonical({"original":data["sourceBlob"],"unknownFields":quarantine,
                                                     "wholePassport":data["codec"]=="unparsed"}))
                store.pin([facts,quarantine_oid])
                node={"key":k,"kind":"matryoshka","state":"legacy-disabled","parent":parents.get(k),"links":[],
                      "refs":[{"kind":"passport-facts","oid":facts},{"kind":"quarantined-fields","oid":quarantine_oid}]}
                if not equal(before.get(k),node):
                    response=native(cli,native_db,{"op":"put","branch":branch,"request":ident(CODEC,receipt_id,k,at),
                                                   "expected":at,"entity":node})
                    at=response["at"]
                done.add(k)
        final=view()
        require(at==final["at"] and set(models)<=set(x["key"] for x in final["entities"]),
                "incomplete native target")
        report=summary(len(final["entities"]))
        private={"target":sha(canonical(final["entities"])),"at":at,"summary":report}
        put(operations,receipt_id,canonical(private))
        pending.unlink()
        return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("inventory",type=Path)
    p.add_argument("private_stage",type=Path)
    p.add_argument("fixture_cli",type=Path)
    p.add_argument("--dataset",required=True)
    p.add_argument("--expected-revision",required=True,type=int)
    sources=p.add_mutually_exclusive_group(required=True)
    sources.add_argument("--git-map",type=Path)
    sources.add_argument("--pinned-rows",type=Path)
    args=p.parse_args()
    try:
        raw=read(args.inventory,16<<20)
        expected=inventory(raw)
        tree_counts={}
        if args.git_map:
            mapping=load(read(args.git_map,1<<20))
            require(all(not args.private_stage.resolve().is_relative_to(Path(p).resolve()) for p in mapping.values()),
                    "stage inside a pinned source")
            tree_counts=git_coverage(mapping,expected)
            if any(tree_counts.get(k,0) for k in ("unlistedOrDifferent","missingOrDifferent","unsupportedPassportEntries")):
                print(json.dumps({"codec":CODEC,**tree_counts},sort_keys=True))
                raise ValueError("independent coverage differs")
            observed=git_rows(mapping,expected)
        else:
            observed=connector_rows(args.pinned_rows,expected)
        report=apply(args.dataset,expected,observed,args.private_stage,args.fixture_cli,args.expected_revision)
        print(json.dumps({**report,**tree_counts,**assertion_coverage(raw,observed)},sort_keys=True))
    except (KeyError,TypeError,ValueError,OSError,yaml.YAMLError,subprocess.SubprocessError):
        # Exception values can include source fields or machine-specific paths.
        p.exit(2,"private passport import incomplete; inspect pinned inputs and expected revision locally\n")


if __name__=="__main__":
    main()
