"""Download pinned candidate originals into one ephemeral job directory. Keep public outputs bounded."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import zipfile

from fault_inputs import digest,open_freeze,require


def request(path):
    data=json.loads(path.read_bytes())
    require(data['format']=='sobol.h2.fault-receiver-request.v1' and type(data['producerRun']) is int
            and type(data['httpJob']) is int and bool(re.fullmatch('[a-f0-9]{40}',data['source'])) and
            all(re.fullmatch('[a-f0-9]{64}',data[k]) for k in ('subject','manifest')),'Invalid qualification coordinates')
    for key in ('frozen','runtime','sqlite','physical'):
        require(type(data[key]['id']) is int and data[key]['id']>0 and
                bool(re.fullmatch('[a-f0-9]{64}',data[key]['sha256'])),'Invalid artifact coordinate')
    return data


def download(repo,req,key,name,dest):
    coordinate=req[key]
    api='repos/'+repo+'/actions/artifacts/'+str(coordinate['id'])
    meta=json.loads(subprocess.check_output(['gh','api',api]))
    require(meta['id']==coordinate['id'] and meta['name']==name and meta['expired'] is False
            and meta['workflow_run']['id']==req['producerRun'] and meta['workflow_run']['head_sha']==req['source']
            and meta['digest']=='sha256:'+coordinate['sha256'],'Remote original coordinate mismatch')
    with dest.open('xb') as f:
        subprocess.run(['gh','api',api+'/zip'],stdout=f,check=True)
    require(dest.stat().st_size==meta['size_in_bytes'] and digest(dest)==coordinate['sha256'],'Wrong ZIP bytes')


def unpack_file(archive,name,directory,maximum):
    props=[v for v in archive.infolist() if v.filename==name]
    require(len(props)==1 and 0<props[0].file_size<=maximum,'Unexpected ZIP member '+name)
    dest=directory/name
    with archive.open(props[0]) as source, dest.open('xb') as out:
        shutil.copyfileobj(source,out)
    return dest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo-name',required=True)
    parser.add_argument('--candidate',type=Path,required=True)
    parser.add_argument('--request',type=Path,required=True)
    parser.add_argument('--runtime',action='store_true')
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    require(bool(re.fullmatch('[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',args.repo_name)),'Invalid repository')
    plan=request(args.request);work=args.out.resolve();work.mkdir(mode=0o755)
    frozen=work/'frozen';frozen.mkdir()
    z=work/'frozen.zip';download(args.repo_name,plan,'frozen','h2-release-subject',z)
    with zipfile.ZipFile(z) as archive:
        tar=unpack_file(archive,'h2-release-subject.tar',work,1024**3)
    with tarfile.open(tar) as bundle:
        items=bundle.getmembers()
        require(len(items)<10000 and sum(e.size for e in items)<=1024**3 and all(e.isfile() or e.isdir() for e in items),
                'Unexpected release dossier layout')
        bundle.extractall(frozen,filter='data')
    tar.unlink();z.unlink()
    ns=argparse.Namespace(repo=args.candidate,freeze=frozen,source=plan['source'],subject=plan['subject'],manifest=plan['manifest'])
    pins=open_freeze(ns)
    print(json.dumps(pins,sort_keys=True),flush=True)
    if not args.runtime:
        return
    z=work/'runtime.zip';download(args.repo_name,plan,'runtime','engineering-runtime-linux-x64',z)
    with zipfile.ZipFile(z) as archive:
        delivery=json.loads(archive.read('delivery.json'))
        extractor=unpack_file(archive,'extract_kit.py',work,1<<20)
        runtime=unpack_file(archive,'sobol-engineering-linux-x64.tar.gz',work,3<<30)
    dossier=frozen/'dossier'
    subject=json.loads((dossier/'subject.json').read_bytes())
    dr=subject['inputs']['runtimeDelivery'];original=dossier/'objects'/dr
    require(digest(original)==dr and delivery==json.loads(original.read_bytes()) and digest(extractor)==delivery['extractorSha256']
            and digest(runtime)==pins['runtime'],'Runtime or extractor differs from frozen subject')
    z.unlink()
    subprocess.run(['python3','-I',extractor,'extract',runtime,pins['runtime'],work/'kit'],check=True)

if __name__=='__main__':
    main()
