"""Acquire the exact small originals for a single candidate run through the Actions API."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import zipfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def api(url, *, pages=False):
    return subprocess.check_output(['gh','api',*(['--paginate','--slurp'] if pages else []),url])


def read_original(repo, run, source, artifact, name, member):
    prefix='repos/'+repo+'/actions/artifacts/'+str(artifact)
    info=json.loads(api(prefix))
    require(info['workflow_run']['id']==run and info['workflow_run']['head_sha']==source
            and info['name']==name and info['expired'] is False,'Wrong or expired original '+name)
    require(0<info['size_in_bytes']<32<<20,'Oversized original '+name)
    wire=api(prefix+'/zip')
    require(len(wire)==info['size_in_bytes'] and 'sha256:'+sha(wire)==info['digest'],'Original digest differs')
    with zipfile.ZipFile(io.BytesIO(wire)) as archive:
        entries=[i for i in archive.infolist() if i.filename==member]
        require(len(entries)==1 and 0<entries[0].file_size<16<<20,'Missing, duplicate or oversized member')
        data=archive.read(entries[0])
    return data,{'artifactId':artifact,'artifactName':name,'archiveSha256':sha(wire),
                 'member':member,'memberSha256':sha(data),'run':run,'source':source}


def http_results(repo, run, source, job):
    prefix='repos/'+repo+'/actions/jobs/'+str(job)
    item=json.loads(api(prefix))
    require(item['name']=='opencode' and item['run_id']==run and item['head_sha']==source and
            item['status']=='completed' and item['conclusion']=='success','Unrelated source test job')
    data=api(prefix+'/logs')
    if data.startswith(b'PK\x03\x04'):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members=[i for i in archive.infolist() if i.filename.endswith('.txt')]
            require(len(members)==1 and members[0].file_size<64<<20,'Unexpected source job log archive')
            data=archive.read(members[0])
    lines=data.decode('utf-8-sig').splitlines()
    starts=[i for i,line in enumerate(lines) if line.endswith('##[group]test/sobol-model-attempt.test.ts:')]
    require(len(starts)==1,'Required source tests missing or repeated')
    selected=lines[starts[0]:starts[0]+3]
    require(len(selected)==3 and re.search(r'\(pass\) the native no-variant sentinel selects only the exact raw fixture \[[\d.]+ms\]$',selected[1]) and
            re.search(r'\(pass\) terminal sender reserves each physical send, strips headers, rejects redirects and retains missing usage \[[\d.]+ms\]$',selected[2]),
            'Required real HTTP checks did not pass')
    return {'run':run,'source':source,'job':job,'logSha256':sha(data),'lines':selected}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo',required=True)
    parser.add_argument('--source',required=True)
    parser.add_argument('--run',type=int,required=True)
    parser.add_argument('--sqlite',type=int,required=True)
    parser.add_argument('--physical',type=int,required=True)
    parser.add_argument('--http-job',type=int,required=True)
    parser.add_argument('--sqlite-sha',required=True)
    parser.add_argument('--physical-sha',required=True)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    require(bool(re.fullmatch('[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+',args.repo)) and bool(re.fullmatch('[a-f0-9]{40}',args.source)),'Invalid repository or source')
    run=json.loads(api('repos/'+args.repo+'/actions/runs/'+str(args.run)))
    require(run['id']==args.run and run['head_sha']==args.source and run['head_repository']['full_name'].lower()==args.repo.lower(),
            'Producer head does not match')
    out=args.output
    out.mkdir(mode=0o700,parents=True,exist_ok=False)
    coords={}
    for tag,aid,name,member in [
        ('sqlite',args.sqlite,'h2-native-sqlite-'+str(args.run)+'-'+str(run['run_attempt']),'sqlite-boundaries.json'),
        ('physical',args.physical,'installed-native-physical','installed-native-physical.json')]:
        raw,coords[tag]=read_original(args.repo,args.run,args.source,aid,name,member)
        require(coords[tag]['archiveSha256']==getattr(args,tag+'_sha'),'Original ZIP differs from the independent expected pin')
        (out/member).write_bytes(raw)
    http=http_results(args.repo,args.run,args.source,args.http_job)
    buf=json.dumps(http,sort_keys=True,separators=(',',':')).encode()
    (out/'source-http.json').write_bytes(buf)
    coords['http']={'run':args.run,'source':args.source,'jobId':args.http_job,'memberSha256':sha(buf)}
    scope={'format':'sobol.h2.fault-originals.v1','repository':args.repo,'source':args.source,'run':args.run,
           'attempt':run['run_attempt'],'originals':coords}
    payload=json.dumps(scope,sort_keys=True,separators=(',',':')).encode()
    (out/'origins.json').write_bytes(payload)
    print(sha(payload))

if __name__=='__main__':
    main()
