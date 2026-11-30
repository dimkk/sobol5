#!/usr/bin/env python3
"""Check the recorded process, native Office UI, screenshots and browser trace on a separate host."""
import argparse
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import zipfile
import zlib

HERE=Path(__file__).resolve().parent
Q=HERE.parent
sys.path.insert(0,str(HERE.parents[2]/"ops/release"))
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign

MANDATE=("OF-01","OF-04","OF-11")
SOURCES=("OFFICE_ACCEPTANCE.md","installed.py","installed_office.mjs","office_browser_profile.mjs","independent/office_primary.mjs",
         "independent/office_trace.py","independent/installed_office_primary.py")


def png(data):
    require(data.startswith(b"\x89PNG\r\n\x1a\n"),"missing browser screenshot bytes")
    width,height=struct.unpack(">II",data[16:24])
    require((width,height)==(1440,900),"browser viewport differs")
    pos=8
    tags=[]
    while pos<len(data):
        length=int.from_bytes(data[pos:pos+4],"big");tag=data[pos+4:pos+8];end=pos+8+length
        require(end+4<=len(data) and (zlib.crc32(data[pos+4:end])&0xffffffff)==int.from_bytes(data[end:end+4],"big"),
                "damaged screenshot chunk")
        tags.append(tag);pos=end+4
    require(tags[0]==b"IHDR" and tags[-1]==b"IEND" and b"IDAT" in tags,"incomplete real PNG")


def check_trace(data,summary):
    require(sha(data)==summary["sha256"],"trace digest differs")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos=archive.infolist()
        require(len(infos)<4000 and sum(i.file_size for i in infos)<100<<20,"oversized browser trace")
        traces=[i for i in infos if i.filename.endswith(".trace")]
        require(len(traces)==1,"missing Playwright action trace")
        rows=[json.loads(l) for l in archive.read(traces[0]).splitlines()]
        acts=[r for r in rows if r.get("type")=="before"]
        imgs=[i.filename for i in infos if i.filename.startswith("resources/")]
        frames=[r for r in rows if r.get("type")=="screencast-frame"]
        require(acts and len(acts)==summary["actions"] and frames and len(imgs)==summary["screens"] and
                all("resources/"+r["sha1"] in imgs for r in frames),"missing native trace screenshot or actions")
        network=json.loads(archive.read("office-network.json"))
        require(len(network)==summary["network"],"network witness differs")
        return {r["method"] for r in acts},network


def inspect_index(folder,index_sha,runtime,generation):
    index=json.loads(read_pinned(folder/"index.json",index_sha))
    require(index["format"]=="sobol.h2-installed-office-primary.v1","wrong receiver format")
    meta=index["subject"]
    require(meta["runtimeSha256"]==runtime and meta["generation"]==generation and meta["seed"]==4387 and
            re.fullmatch("[a-f0-9]{64}",meta["chromiumSha256"]) and bool(meta["playwright"]),"different installed fixture")
    require(meta["verifierFiles"]=={name:sha((Q/name).read_bytes()) for name in SOURCES},"qualification source differs")
    require(2<len(index["files"])<=30 and all(re.fullmatch(r"(?:OF-(?:01|04|11)-[a-z0-9-]+\.png|browser\.trace\.zip|office\.json)",name)
            for name in index["files"]),"unexpected or missing browser evidence")
    files={n:read_pinned(folder/n,h,25<<20) for n,h in index["files"].items()}
    doc=json.loads(files["office.json"])
    require(doc.get("schema")=="sobol.h2-office-ui-primary.v1" and set(doc["cases"])==set(MANDATE) and
            doc["seed"]==meta["seed"] and meta["browserExit"]==0,"incomplete browser session")
    trace,wire=check_trace(files["browser.trace.zip"],doc["trace"])
    require("goto" in trace and "screenshot" in trace,"Playwright did not navigate and capture the real page")
    shots={s["name"]:s["sha256"] for s in doc["shots"]}
    require(len(shots)==len(doc["shots"]) and shots=={n:sha(b) for n,b in files.items() if n.endswith(".png")},"missing or substituted screenshot")
    for name in shots:png(files[name])
    require(all(v==0 for v in meta["before"].values()) and
            all(meta["after"][name]==0 for name in ("orchestration_v2_projection_runs","orchestration_v2_projection_provider_turns")),
            "browser witness ran an unplanned model job")
    u=urlsplit(doc["origin"]);require(u.scheme=="http" and u.hostname=="127.0.0.1" and u.port,"not a local installed UI")
    require(any(r["path"]=="/office" and r["origin"]==doc["origin"] and r["status"]==200 and r["type"]=="document" for r in doc["http"])
            and any(ws=={"host":u.netloc,"path":"/ws"} for ws in doc["websockets"]),"missing installed Office HTTP/WS evidence")
    require(all(r["origin"]==doc["origin"] for r in doc["http"] if r["type"] in ("document","script","stylesheet")),
            "another service supplied the browser application")
    for r in doc["console"]:
        require(r["type"]!="pageerror" and re.fullmatch("[0-9a-f]{64}",r["sha256"]),"browser page error or missing console evidence")
    return index,meta,doc,files,trace,shots


def examine(case,meta,doc,trace,shots):
    result=doc["cases"][case];d=result["details"]
    if result["status"]=="NOT_RUN":
        require(result.get("stage")=="fixture-or-browser-unavailable" and doc.get("setupErrorType"),"unexplained required skip")
        return "not_run",0
    if result["status"]=="FAIL":
        require(isinstance(result.get("stage"),str) and result["stage"] and result.get("errorType") and trace,
                "missing attempted UI action and failure")
        return "fail",0
    require(result["status"]=="PASS" and all(crash["case"]!=case for crash in doc["crashes"]),
            "unreported primary browser crash or condition")
    if case=="OF-01":
        require(meta["listenerBefore"]==meta["listenerAfter"] and meta["listenerBefore"]["origin"]==doc["origin"],"Office server replaced during the test")
        owners=meta["listenerBefore"]["owners"]
        require(len(owners)==1 and owners[0]["command"]=="serve" and owners[0]["entry"]=="components/t3/apps/server/dist/bin.mjs"
                and all(re.fullmatch(r"[a-f0-9]{64}",owners[0][x]) for x in ("nodeSha256","entrySha256")),"not one native T3 launcher/listener")
        require(d["document"]["path"]=="/office" and d["document"]["status"]==200 and d["document"]["origin"]==doc["origin"]
                and d["heading"]=="Соболь Office" and d["creationControl"] and "OF-01-launch.png" in shots,"missing visible fresh Office landing")
        return "pass",7
    fixture=doc["fixture"];scope=fixture["scope"];member=fixture["member"]
    if case=="OF-04":
        modes=d["modes"];require([m["mode"] for m in modes]==["space","graph","table","space"] and "click" in trace,"missed a native scene transition")
        reference=modes[0]["nodes"]
        require(len(reference)>=2 and len(reference)==len({r["id"] for r in reference}) and
                all(r["title"] and r["state"] for r in reference) and any(r["id"]==member for r in reference),"incomplete scene identities or states")
        for m in modes:
            point=m["entrance"]["point"]
            require(m["nodes"]==reference and m["entrance"]["inspector"]["id"]==member and m["entrance"]==modes[0]["entrance"]
                    and point==m["exit"] and point["branch"]==scope["branchId"] and point["root"]==fixture["nested"]
                    and point["selected"]==member and point["cut"]==str(fixture["cut"]) and m["image"] in shots,
                    "selection, state, identities or historical location changed between views")
        return "pass",16
    frames=d["frames"];move=d["move"]
    matching=[m for m in doc["mutations"] if m["op"]=="structure.change" and m["input"]["args"]==
              {"action":"move","entityId":member,"newParentId":fixture["module"]}]
    require(len(matching)==1 and matching[0]["response"]["value"]==move and move["status"]=="succeeded" and move["commitSeq"]>fixture["cut"],
            "missing genuine native structure move")
    require(len(frames)==4 and [f["point"]["root"] for f in frames]==[fixture["nested"]]*3+[fixture["module"]]
            and [f["point"]["cut"] for f in frames]==[str(x) for x in (fixture["cut"],move["commitSeq"],fixture["cut"],move["commitSeq"])]
            and all(f["point"]["branch"]==scope["branchId"] and f["image"] in shots for f in frames),"missing historical/current views")
    ids=[{n["id"] for n in f["nodes"]} for f in frames]
    require([member in group for group in ids]==[True,False,True,True] and frames[0]["nodes"]==frames[2]["nodes"],"wrong historical membership")
    return "pass",12


def review(args):
    dossier=args.frozen/"dossier";manifest=object_record(dossier/"manifest.json",args.manifest)
    subject=object_record(dossier/"subject.json",args.subject)
    require(manifest["subject"]==args.subject and subject["profile"]==H2_PROFILE,"wrong frozen subject")
    delivery,worker=validate_h2_delivery(dossier,subject["inputs"])
    scope=subject["inputs"]["migrationScope"];source=object_record(dossier/"objects"/scope,scope)["source"]
    require(source==args.source and re.fullmatch("[0-9a-f]{40}",args.verifier) and
            args.verifier==subprocess.check_output(["git","-C",Q,"rev-parse","HEAD"],text=True).strip(),"candidate or independent verifier source differs")
    index,meta,doc,files,trace,shots=inspect_index(args.reports,args.index,delivery["tarSha256"],delivery["generation"])
    require(meta["source"]==source and meta["verifier"]==args.verifier,"receiver checked different source revisions")
    closure=object_record(dossier/"objects"/subject["inputs"]["runtimeClosure"],subject["inputs"]["runtimeClosure"])["closure"]["files"]
    for owner in meta["listenerBefore"]["owners"]:
        require(owner["entrySha256"]==subject["inputs"]["t3Executable"] and closure[owner["entry"]][0]==owner["entrySha256"]
                and closure["bin/node"][0]==owner["nodeSha256"],"listener executable differs from the frozen native toolkit")
    out=args.output;out.mkdir();files["receiver-index.json"]=read_pinned(args.reports/"index.json",args.index)
    contents={};parts={}
    for name,data in files.items():
        # Importers retain bounded content-addressed objects. Preserve complete
        # trace bytes in ordered parts even for a long WebGL recording.
        blocks=[data[i:i+(1<<20)] for i in range(0,len(data),1<<20)]
        parts[name]=[]
        for i,chunk in enumerate(blocks):
            part=name if len(blocks)==1 else name+".part"+str(i)
            (out/part).write_bytes(chunk);contents[part]=sha(chunk);parts[name].append(part)
    with tempfile.TemporaryDirectory() as temporary:
        key=Path(temporary)/"review.key";pub=out/"reviewer.pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",pub],check=True)
        signer=key_identity(pub);require(signer not in subject["producerKeys"],"producer cannot act as UI reviewer")
        trust=out/"trust.json";trust.write_bytes(canonical({"format":"sobol.release-trust/v1","reviewers":{signer:{"criteria":list(MANDATE),"publicKey":pub.read_text()}}}))
        trust_sha=sha(trust.read_bytes());receipts={}
        for case in MANDATE:
            verdict,assertions=examine(case,meta,doc,trace,shots)
            idx=out/(case+".index.json");idx.write_bytes(canonical({"format":"sobol.h2-execution.v1","criterion":case,"subject":args.subject,
                "source":source,"runtimeSha256":delivery["tarSha256"],"workerSha256":worker["archiveSha256"],"installed":True,
                "counts":{"executed":int(verdict!="not_run"),"assertions":assertions,"failed":int(verdict=="fail"),"skipped":int(verdict=="not_run")},
                "observations":sorted({args.index,*[contents[n] for n in contents if not n.endswith(".index.json")]}),"parts":parts}))
            contents[idx.name]=sha(idx.read_bytes());receipt=out/(case+".receipt.json")
            receipts[receipt.name]=sign(dossier,args.subject,H2_PROFILE,trust,trust_sha,signer,key,case,verdict,[idx],receipt)
        package=out/"review.json";package.write_bytes(canonical({"format":"sobol.h2-review-package.v1","profile":H2_PROFILE,
            "source":source,"subject":args.subject,"reviewer":signer,"trust":{"path":"trust.json","sha256":trust_sha},"receipts":receipts,"evidence":contents}))
    return {"review":sha(package.read_bytes()),"trust":trust_sha}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ("frozen","reports","output"):parser.add_argument("--"+arg,type=Path,required=True)
    for arg in ("subject","manifest","index","source","verifier"):parser.add_argument("--"+arg,required=True)
    print(json.dumps(review(parser.parse_args())))
