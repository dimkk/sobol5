"""Fetch previously accepted engineering tarballs for the isolated two-application rehearsal."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re

from engineering_prerelease import BUNDLE, HEX, MAX_ASSET, REPO, checksum, gh, need, receipt_subject, receiver, source
from offline_bundle import extract


def input_pair(path, event, ref, confirmation):
    need(not path.is_symlink() and path.is_file() and path.stat().st_size<=4096,"expected bounded committed input pair")
    raw=path.read_bytes()
    if event=="workflow_dispatch":
        need(HEX.fullmatch(confirmation) and hashlib.sha256(raw).hexdigest()==confirmation,
             "dispatch digest differs from requested pair")
    else:
        need(event=="push" and ref=="refs/heads/qualification/application-upgrade",
             "unsupported qualification trigger")
    def unique(pairs):
        result={}
        for k,v in pairs:
            need(k not in result,"duplicate request field")
            result[k]=v
        return result
    data=json.loads(raw,object_pairs_hook=unique)
    need(set(data)=={"format","prior","candidate"} and data["format"]=="sobol.application-upgrade-inputs.v1",
         "unsupported input document")
    for label in ("prior","candidate"):
        item=data[label]
        need(isinstance(item,dict) and set(item)=={"run","commit","receiver","runtime"} and
             type(item["run"]) is int and item["run"]>0 and
             isinstance(item["commit"],str) and re.fullmatch(r"[0-9a-f]{40}",item["commit"]) and
             all(isinstance(item[k],str) and HEX.fullmatch(item[k]) for k in ("receiver","runtime")),
             "invalid reviewed workflow, commit, offline receiver or runtime hash")
    need(all(data["prior"][k]!=data["candidate"][k] for k in ("run","commit","runtime")),
         "two separately produced applications are required")
    return data


def prepare(request_path,out):
    out.mkdir(mode=0o700)
    request=input_pair(request_path,os.environ["GITHUB_EVENT_NAME"],os.environ["GITHUB_REF"],
                       os.environ.get("EXPECTED_REQUEST",""))
    verified={}
    for label in ("prior","candidate"):
        item=request[label]
        receipt,_,job=receiver(item["run"],item["commit"],item["receiver"])
        receipt_subject(receipt,item["runtime"],receipt["worker"]["archiveSha256"])
        packed=out/(label+"-download")
        gh("run","download",item["run"],"--repo",REPO,"--name","engineering-runtime-linux-x64",
           "--dir",str(packed))
        tar=packed / BUNDLE
        need(0<tar.stat().st_size==receipt["runtimeTarBytes"]<MAX_ASSET, "runtime delivery has wrong size")
        result=extract(tar,item["runtime"],out/label)
        gen=result["generation"]
        need(gen==receipt["runtime"]["generation"]==receipt["health"]["anchor"],"wrong verified generation")
        # The source tree and distribution digests are rechecked before either executable runs.
        lock=source(item["commit"], "platform/greenfield/candidate.lock.json")
        lock_digest=hashlib.sha256(lock).hexdigest()
        actual=out/label/"generation/components/evidence"
        need(checksum(actual/"candidate.lock.json")==lock_digest,
             "archived candidate lock differs from the producer's exact Git commit")
        expected=json.loads(lock)["sources"]
        observed=json.loads((actual/"source-receipt.json").read_bytes())["sources"]
        need(all(expected[k]["patchedTree"]==observed[k]["patchedTree"] for k in ("t3","opencode")),
             "archived applications differ from the operator's committed candidate trees")
        verified[label]={**item,"generation":gen,"receivingJob":job,"candidateLockSha256":lock_digest}
        tar.unlink()
    (out/"verified-inputs.json").write_text(json.dumps(verified,indent=2,sort_keys=True)+"\n")


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("request",type=Path)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    prepare(args.request,args.output)
