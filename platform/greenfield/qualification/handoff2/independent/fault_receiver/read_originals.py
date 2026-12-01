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
    return subprocess.check_output(['gh','api','--allow-escape-sequences',*(['--paginate','--slurp'] if pages else []),url])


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

def installed_observations(repo, coordinate, destination):
    """Read the recorded two-provider schedule from its original successful hosted observer."""
    from datetime import datetime, timedelta
    job = json.loads(api('repos/'+repo+'/actions/jobs/'+str(coordinate['job'])))
    require((job['id'],job['run_id'],job['run_attempt'],job['head_sha'],job['name'],job['status'],job['conclusion'])
            == (coordinate['job'],coordinate['run'],coordinate['attempt'],coordinate['source'],'observe','completed','success'),
            'Wrong original installed observer')
    prefix = 'repos/'+repo+'/actions/artifacts/'+str(coordinate['artifact'])
    info = json.loads(api(prefix))
    owner = info['workflow_run']
    name = 'h2-fault-observations-'+str(coordinate['run'])+'-'+str(coordinate['attempt'])
    require((info['name'],info['id'],info['size_in_bytes'],info['digest'],info['expired'])
            == (name,coordinate['artifact'],coordinate['zipBytes'],'sha256:'+coordinate['zipSha256'],False)
            and owner['id']==job['run_id'] and owner['head_sha']==job['head_sha']
            and owner['repository_id']==owner['head_repository_id'], 'Unrelated installed observations ZIP')
    steps = [s for s in job['steps'] if s['name']=='Run actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02'
             and s['conclusion']=='success']
    date = lambda s: datetime.fromisoformat(s.replace('Z','+00:00'))
    require(len(steps)==1 and date(steps[0]['started_at'])<=date(info['created_at'])
            <date(steps[0]['completed_at'])+timedelta(seconds=1),'Wrong observer upload')
    wire=api(prefix+'/zip')
    require(len(wire)==coordinate['zipBytes'] and sha(wire)==coordinate['zipSha256'],'Different observation bytes')
    destination.mkdir(mode=0o700)
    with zipfile.ZipFile(io.BytesIO(wire)) as z:
        require(sorted(z.namelist())==['hang.json','retry.json'] and sorted(coordinate['members'])==sorted(z.namelist()),
                'Changed installed observation shape')
        for member, pin in coordinate['members'].items():
            require(0<z.getinfo(member).file_size<1<<20,'Oversize installed observation')
            body=z.read(member)
            require(sha(body)==pin,'Changed installed observation')
            (destination/member).write_bytes(body)


def issue_bounded(args, plan, origins, measurements, out):
    """Sign the measured counts and a commitment to input bytes after the stock predicates succeed."""
    import shutil
    import tempfile
    from fault_inputs import open_freeze
    import sign_faults
    args.source=plan['source'];args.subject=plan['subject'];args.manifest=plan['manifest'];args.run=plan['producerRun']
    args.originals=origins;args.origins_sha=sha((origins/'origins.json').read_bytes())
    args.raw=measurements
    args.hang_sha=plan['installedObservations']['members']['hang.json']
    args.retry_sha=plan['installedObservations']['members']['retry.json']
    pins=open_freeze(args)
    from assess import H2_PROFILE, assess, canonical, key_identity, object_record
    from attest import sign
    from review_package import collect_review
    dossier=args.freeze/'dossier'
    subject=object_record(dossier/'subject.json',args.subject)
    frozen=object_record(dossier/'manifest.json',args.manifest)
    require(frozen['receipts']==[], 'Expected original empty frozen manifest')
    out.mkdir(mode=0o700)
    scopes={'sqlite':('FAULT-02','FAULT-03'), 'provider':('FAULT-04',)}
    anchors={}
    for mode,cases in scopes.items():
        args.scope=mode
        reports,original_details=sign_faults.evaluate(args,pins)
        require(tuple(reports)==cases,'Observed scope differs from mandate')
        package=out/mode;package.mkdir(mode=0o700)
        def write(name,obj):
            payload=canonical(obj);(package/name).write_bytes(payload)
            return sha(payload)
        with tempfile.TemporaryDirectory() as work:
            key=Path(work)/'review.key';pub=package/'reviewer.pub'
            subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',key],check=True)
            subprocess.run(['openssl','pkey','-in',key,'-pubout','-out',pub],check=True)
            signer=key_identity(pub)
            require(signer not in subject['producerKeys'],'Producer cannot act as independent reviewer')
            trust={'format':'sobol.release-trust/v1','reviewers':{signer:{'publicKey':pub.read_text(),'criteria':list(cases)}}}
            trust_sha=write('trust.json',trust)
            evidence={};receipts={}
            for case in cases:
                report=reports[case]
                counts={'executed':report['executed'],'assertions':report['assertions'],'failed':0,'skipped':0}
                rejected=(sum(s['negativeSubstitutions'] for s in report['schedules'].values()) if mode=='provider'
                          else report['negativeSubstitutions'])
                require(counts['executed']>0 and counts['assertions']>0 and rejected>0,'Missing measured controls')
                commitment=sha(canonical({'record':report,'additional':original_details,'origins':args.origins_sha,
                                           'reviewerProgram':sha(Path(__file__).read_bytes())}))
                observation={'format':'sobol.h2.reliability.observation.v1','criterion':case,'source':args.source,
                    'subject':args.subject,'measurementOrigin':'hosted','reviewOrigin':'hosted-independent',
                    'assertions':counts['assertions'],'executed':counts['executed'],'rejectedSubstitutions':rejected,
                    'auditCommitment':commitment}
                name=case+'.observation.json';evidence[name]=write(name,observation)
                index={'format':'sobol.h2-execution.v1','subject':args.subject,'criterion':case,'source':args.source,
                       'runtimeSha256':pins['runtime'],'workerSha256':pins['worker'],'installed':mode=='provider',
                       'selection':'all','counts':counts,'observations':[evidence[name]]}
                ix=case+'.index.json';evidence[ix]=write(ix,index)
                rc=case+'.receipt.json'
                receipts[rc]=sign(dossier,args.subject,H2_PROFILE,package/'trust.json',trust_sha,signer,key,case,'pass',[package/ix],package/rc)
            review=write('review.json',{'format':'sobol.h2-review-package.v1','profile':H2_PROFILE,'source':args.source,'subject':args.subject,
                'reviewer':signer,'trust':{'path':'trust.json','sha256':trust_sha},'evidence':evidence,'receipts':receipts})
            # Use a separate working dossier, leaving the frozen subject byte-for-byte unchanged.
            checked=Path(work)/'checked';shutil.copytree(dossier,checked)
            collected={'format':'sobol.release-trust/v1','reviewers':{}}
            collect_review(package,review,trust_sha,args.subject,args.source,set(cases),collected,{'receipts':[],'evidence':[]})
            for members,folder in [(evidence,'objects'),(receipts,'receipts')]:
                for member,pin in members.items():
                    data=(package/member).read_bytes();require(sha(data)==pin,'Signed byte mismatch');(checked/folder/pin).write_bytes(data)
            manifest=canonical(dict(frozen,receipts=sorted(receipts.values())));(checked/'manifest.json').write_bytes(manifest)
            verdict=assess(checked,sha(manifest),package/'trust.json',trust_sha,H2_PROFILE)
            require(set(verdict['verified'])==set(cases) and all(verdict['verified'][c]=={'receipt':receipts[c+'.receipt.json'],'outcome':'pass'} for c in cases),
                    'Stock assessor refused the exact scope')
            anchors[mode]={'review':review,'trust':trust_sha,'receipts':receipts}
    print(json.dumps(anchors,sort_keys=True))


def replay():
    parser=argparse.ArgumentParser(description='Review pre-existing, source-bound fault schedules.')
    parser.add_argument('--repo-name',required=True)
    for name in ('repo','freeze','request','originals','observations','output'):
        parser.add_argument('--'+name,required=True,type=Path)
    args=parser.parse_args()
    require(args.repo_name=='dimkk/sobol5','Unexpected originating repository')
    plan=json.loads(args.request.read_bytes())
    installed_observations(args.repo_name,plan['installedObservations'],args.observations)
    issue_bounded(args,plan,args.originals,args.observations,args.output)


if __name__=='__main__':
    import sys
    if sys.argv[1:2]==['review-retained']:
        del sys.argv[1]
        replay()
    else:
        main()
