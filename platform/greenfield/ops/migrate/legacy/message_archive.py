"""Read a first-parent range of private Git snapshots of native sobol.message.v1 views."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from itertools import groupby
import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess
import shutil
import tempfile
import sys
import uuid

from import_capture import Store, canonical, equal, ident, load, native, private_dir, put, read, require, sha

CODEC = "sobol.e1.broker-message-archive.v1"
# The pinned broker's external message reader returns this view of visible data. It has no sender signature.
VIEW_SOURCE_SHA256 = "2b99367efbc0b7dffb929de5a2f797d56055a5a33258e8f3e1c932a812b99b9f"
FIELDS = set("schema_version message_id conversation_id project installation_id sender_principal_id recipient_principal_id kind body content_digest created_at updated_at expires_at status result_summary revision execution_authority source_text_is_untrusted receipts".split())
IMMUTABLE = "schema_version message_id conversation_id project installation_id sender_principal_id recipient_principal_id kind body content_digest created_at expires_at".split()
OID = re.compile(r"[a-f0-9]{40}")
MAX_BYTES = 16 << 20


def git(repo, *args):
    env = {"PATH":os.defpath,"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,
           "GIT_ALLOW_PROTOCOL":"","GIT_NO_REPLACE_OBJECTS":"1","GIT_NO_LAZY_FETCH":"1","LC_ALL":"C"}
    proc = subprocess.run(["git","-C",repo,*args],env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    require(proc.returncode == 0,"local pinned source cannot be read")
    return proc.stdout


def object_bytes(repo, kind, oid, limit):
    require(OID.fullmatch(oid) and git(repo,"cat-file","-t",oid).strip() == kind.encode(),"wrong Git object type")
    require(int(git(repo,"cat-file","-s",oid)) <= limit,"source object exceeds capture limit")
    raw = git(repo,"cat-file",kind,oid)
    require(hashlib.sha1(kind.encode()+b" "+str(len(raw)).encode()+b"\0"+raw).hexdigest() == oid,"source object mismatch")
    return raw


def signed_commit(raw, allowed, signer):
    # Verify a Git SSH signature over the exact original commit with its gpgsig header removed.
    headers, sep, message = raw.partition(b"\n\n")
    require(sep,"malformed Git commit")
    match = re.search(rb"(?m)^gpgsig ([^\n]+(?:\n [^\n]*)*)\n?", headers+b"\n")
    if not match:
        return "unsigned"
    signature = match[1].replace(b"\n ",b"\n")+b"\n"
    if not allowed or not signature.startswith(b"-----BEGIN SSH SIGNATURE-----"):
        return "signature-present-unverified"
    unsigned = (headers+b"\n")[:match.start()] + (headers+b"\n")[match.end():] + b"\n" + message
    with tempfile.NamedTemporaryFile() as sig:
        sig.write(signature)
        sig.flush()
        binary=shutil.which("ssh-keygen",path=os.defpath)
        require(binary,"SSH archive verification needs ssh-keygen")
        check = subprocess.run([binary,"-Y","verify","-f",allowed,"-I",signer,"-n","git","-s",sig.name],
                               input=unsigned,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    return "archive-signature-verified" if check.returncode == 0 else "signature-present-unverified"


def validate(view):
    require(isinstance(view,dict) and set(view)==FIELDS,"unsupported broker message view")
    require(view["schema_version"]=="sobol.message.v1" and view["execution_authority"] is False and
            view["source_text_is_untrusted"] is True and view["kind"] in {"status","question"},"unsupported broker semantics")
    for field in ("message_id","conversation_id"):
        require(str(uuid.UUID(view[field]))==view[field],"invalid broker UUID")
    for field in ("project","installation_id","sender_principal_id","recipient_principal_id","status"):
        require(isinstance(view[field],str) and 0<len(view[field])<=256,"invalid visible identity or state")
    require(isinstance(view["body"],str) and 2<=len(view["body"].strip())<=1800 and "\0" not in view["body"] and
            re.fullmatch(r"[a-f0-9]{64}",view["content_digest"]) and type(view["revision"]) is int and view["revision"]>=1,
            "invalid visible message")
    require(view["result_summary"] is None or isinstance(view["result_summary"],str) and len(view["result_summary"])<=1500,
            "invalid visible reply")
    for field in ("created_at","updated_at","expires_at"):
        require(datetime.fromisoformat(view[field]).tzinfo is not None,"missing time zone")
    r = view["receipts"]
    require(isinstance(r,dict) and set(r)=={"durable","delivery","business","client_read","client_acknowledged"} and
            r["durable"]=="accepted" and r["business"]==view["status"] and isinstance(r["delivery"],str) and
            type(r["client_read"]) is bool and type(r["client_acknowledged"]) is bool,"invalid visible receipts")
    return view


def capture(repo, first, tip, prefix, store, allowed, signer):
    require(OID.fullmatch(first) and OID.fullmatch(tip) and re.fullmatch(r"[a-zA-Z0-9_/-]{1,120}",prefix) and
            all(p not in {"",".",".."} for p in prefix.split("/")),"invalid snapshot bounds")
    require(git(repo,"cat-file","-t",tip).strip()==b"commit" and git(repo,"cat-file","-t",first).strip()==b"commit",
            "snapshot bounds must be direct commit identities")
    commits = git(repo,"rev-list","--first-parent","--max-count=257",tip).decode().splitlines()
    require(first in commits[:256],"initial pin is outside the bounded first-parent range")
    history = list(reversed(commits[:commits.index(first)+1]))
    data, total = [], 0
    statuses = Counter()
    for rev in history:
        raw = object_bytes(repo,"commit",rev,1<<20)
        attestation = signed_commit(raw,allowed,signer)
        statuses[attestation] += 1
        commit_blob = store.blob(raw)
        # Store a direct path proof. Raw tree bytes can later reconstruct the commit's object-to-path linkage.
        tree_cache = {}
        for entry in git(repo,"ls-tree","-rz",rev,"--",prefix).split(b"\0"):
            if not entry:
                continue
            attrs, path = entry.split(b"\t",1)
            mode, kind, oid = attrs.decode().split()
            require(mode=="100644" and kind=="blob" and path.endswith(b".json"),"expected dedicated JSON snapshot directory")
            filename = path.decode()
            parts = filename.split("/")
            proof = []
            for depth in range(len(parts)):
                folder = "/".join(parts[:depth])
                if folder not in tree_cache:
                    tree = git(repo,"rev-parse",rev+":"+folder).decode().strip()
                    tree_cache[folder] = [tree,store.blob(object_bytes(repo,"tree",tree,1<<20))]
                proof.append(tree_cache[folder])
            source = object_bytes(repo,"blob",oid,128<<10)
            total += len(source)
            require(total<=MAX_BYTES and len(data)<2048,"capture scope exceeded")
            view = validate(load(source))
            data.append((view, {"commit":rev,"commitBlob":commit_blob,"path":filename,"treeProof":proof,
                "blob":store.blob(source),"archiveAttestation":attestation,
                "archiveSigner":signer if attestation=="archive-signature-verified" else None}))
    require(data,"no visible message within selected capture")
    return data,statuses


def facts(dataset, observations, store, existing_keys=frozenset()):
    nodes, history, counts = {}, {}, Counter()
    def key(role,*parts):
        suffix=ident("sobol.legacy-message/"+role,dataset,*parts)[:38]
        # Pre-release stages on older T3 versions used the native message namespace.
        # Keep their acknowledged identities, and allocate new archival evidence separately.
        legacy="m."+suffix
        return legacy if legacy in existing_keys else "b."+suffix
    for _, batch in groupby(observations,key=lambda entry:entry[1]["commit"]):
        cut=list(batch)
        # Every message identity in this cut is visible regardless of Git path sort order.
        for v,_ in cut:
            quoted=(v["installation_id"],v["project"],v["message_id"])
            parent=key("identity",*quoted)
            if parent not in nodes:
                identity=store.blob(canonical({"source":"sobol.message.v1","identity":quoted}))
                nodes[parent]={"key":parent,"parent":None,"kind":"message","state":"legacy-archived","links":[],
                               "refs":[{"kind":"message-identity","oid":identity}]}
        # Multiple files may archive earlier and later replies at the same Git cut.
        # A conflicting same-revision business record is evidence of ambiguity on both files.
        def version(v):
            return v["installation_id"],v["project"],v["message_id"],v["revision"]
        competing=defaultdict(set)
        for v,_ in cut:
            stable={k:v[k] for k in [*IMMUTABLE,"status","result_summary","updated_at"]}
            stable["clientAcknowledged"]=v["receipts"]["client_acknowledged"]
            competing[version(v)].add(sha(canonical(stable)))
        for v,s in sorted(cut,key=lambda entry:(version(entry[0]),entry[0]["receipts"]["client_read"],entry[1]["path"])):
            quoted=(v["installation_id"],v["project"],v["message_id"])
            parent=key("identity",*quoted)
            current = key("observation",*quoted,s["commit"],s["path"])
            prior = history.get(parent)
            links, anomalies = [], []
            if prior:
                prev, previous_key = prior
                links.append({"rel":"previous-observation","to":previous_key})
                if any(prev[k]!=v[k] for k in IMMUTABLE) or v["revision"]<prev["revision"]:
                    anomalies.append("conflicting-history")
                elif v["revision"]==prev["revision"]:
                    if (any(prev[k]!=v[k] for k in ("status","result_summary","updated_at")) or
                        any(prev["receipts"][k]!=v["receipts"][k] for k in ("business","client_acknowledged")) or
                        prev["receipts"]["client_read"] and not v["receipts"]["client_read"]):
                        anomalies.append("conflicting-history")
                elif v["revision"]>prev["revision"]+1:
                    anomalies.append("revision-gap")
            elif v["revision"]>1:
                anomalies.append("revision-gap")
            thread = key("identity",v["installation_id"],v["project"],v["conversation_id"])
            if thread!=parent:
                if thread in nodes: links.append({"rel":"observed-conversation","to":thread})
                else: anomalies.append("unresolved-conversation")
            if len(competing[version(v)])>1 and "conflicting-history" not in anomalies:
                anomalies.append("conflicting-history")
            counts.update(anomalies)
            conflicts = "conflicting-history" in anomalies
            if not conflicts: history[parent]=(v,current)
            descriptor = store.blob(canonical({**s,"nativeRevision":v["revision"],"sourceFormatSha256":VIEW_SOURCE_SHA256,
                 "sourceSenderClaim":v["sender_principal_id"],"sourceRecipientClaim":v["recipient_principal_id"],
                 "issuerSignature":"not-exposed-by-format","unresolvedPrincipalBindings":2,"businessAuthority":"historical-only",
                 "claims":anomalies,"sourceDelivery":v["receipts"],"executionAuthority":False}))
            refs = {("source-message",s["blob"]),("source-commit",s["commitBlob"]),("message-provenance",descriptor)}
            refs.update(("source-tree",packing) for _,packing in s["treeProof"])
            nodes[current] = {"kind":"message","key":current,"parent":parent,
                "state":"legacy-conflict" if conflicts else "legacy-observed","links":links,
                "refs":[{"kind":kind,"oid":oid} for kind,oid in sorted(refs)]}
    return nodes,counts


def run(repo,first,tip,prefix,dataset,stage,cli,allowed=None,signer=None):
    require(str(uuid.UUID(dataset))==dataset and bool(allowed)==bool(signer),"invalid source identity or verifier")
    require(not stage.resolve().is_relative_to(repo.resolve()),"private stage must be outside the source checkout")
    private_dir(stage)
    with (stage/"archive.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        trust = None
        if allowed:
            trust_bytes=read(allowed,1<<20)
            trust=sha(trust_bytes)
            put(stage,"archive-signers-"+trust,trust_bytes)
            allowed=stage/("archive-signers-"+trust)
        store = Store(stage)
        observations,statuses = capture(repo,first,tip,prefix,store,allowed,signer)
        put(stage,"source.json",canonical({"dataset":dataset,"first":first,"prefix":prefix,"codec":CODEC,
                                           "trustedArchiveSigner":signer,"trustedFileSha256":trust}))
        db = stage/"message-history.sqlite"
        branch = "broker-archive"
        if not db.exists():
            native(cli,db,{"op":"init","branch":branch})
        view = lambda: native(cli,db,{"op":"view","branch":branch})
        old = view()
        existing = {n["key"]:n for n in old["entities"]}
        nodes,gaps = facts(dataset,observations,store,existing.keys())
        require(all(k in nodes and equal(e,nodes[k]) for k,e in existing.items()),"staging history or source projection differs")
        at = old["at"]
        for k,e in nodes.items():
            store.pin([r["oid"] for r in e["refs"]])
            if k not in existing:
                at=native(cli,db,{"op":"put","branch":branch,"request":ident(CODEC,dataset,k),
                                  "expected":at,"entity":e})["at"]
        final = view()
        require(final["at"]==at and len(final["entities"])==len(nodes) and
                all(equal(e,nodes[e["key"]]) for e in final["entities"]),"native readback differs")
        report = {"schema":CODEC,"captures":sum(statuses.values()),"nativeMessages":len(nodes)-len(observations),
                  "visibleObservations":len(observations),"archiveSignatures":dict(statuses),"historyIssues":dict(gaps),
                  "unresolvedPrincipalBindings":2*len(observations),"verifiedMessageAuthors":0,"activeAuthorities":0}
        put(stage,"receipt-"+tip+".json",canonical(report))
        return report


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("repo","first","tip","prefix","dataset","stage","cli"):
        p.add_argument(arg,type=Path if arg in {"repo","stage","cli"} else str)
    p.add_argument("--allowed-signers",type=Path)
    p.add_argument("--archive-signer")
    args=p.parse_args()
    try:
        print(canonical(run(args.repo,args.first,args.tip,args.prefix,args.dataset,args.stage,args.cli,
                            args.allowed_signers,args.archive_signer)).decode(),end="")
    except (ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError) as error:
        # Exceptions from an invalid private source can quote original field contents and paths.
        sys.exit("Private message import failed ("+type(error).__name__+").")
