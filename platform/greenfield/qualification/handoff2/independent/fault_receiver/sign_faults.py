"""Sign scoped reliability receipts using candidate-bound originals and independently measured terminal records."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from fault_inputs import digest, open_freeze, require, source_args

SQLITE=('FAULT-02','FAULT-03')
PROVIDER=('FAULT-04',)
HERE=Path(__file__).resolve().parent


def read_pin(path,pin):
    require(bool(re.fullmatch('[a-f0-9]{64}',pin)) and digest(path)==pin,'Different file '+path.name)
    return json.loads(path.read_bytes())


def original(args, manifest, label, name):
    record=manifest['originals'][label]
    require(record['source']==args.source and record['run']==args.run,'Observations belong to another producer run')
    if label!='http':
        require(record['member']==name and isinstance(record['artifactId'],int) and
                bool(re.fullmatch('[a-f0-9]{64}',record['archiveSha256'])),'Missing artifact coordinate')
    return read_pin(args.originals/name,record['memberSha256'])


def evaluate(args,pins):
    manifest=read_pin(args.originals/'origins.json',args.origins_sha)
    require(manifest['format']=='sobol.h2.fault-originals.v1' and manifest['source']==args.source and
            manifest['run']==args.run and manifest['attempt']>0,'Wrong producer manifest')
    if args.scope=='sqlite':
        from fault_sqlite import evaluate_sqlite
        pinned=manifest['originals']['sqlite']
        require(pinned['artifactName']=='h2-native-sqlite-'+str(args.run)+'-'+str(manifest['attempt']),'Wrong SQLite collector')
        reports=evaluate_sqlite(args.repo,pins,original(args,manifest,'sqlite','sqlite-boundaries.json'))
        for report in reports.values():
            report.update(original=pinned)
        return reports,{}
    from fault_provider import inspect, negatives
    from physical_observations import verify_transport
    from fault_inputs import source_file
    require(all(v is not None for v in (args.raw,args.hang_sha,args.retry_sha)),'Both independent observations required')
    source_http=original(args,manifest,'http','source-http.json')
    require(source_http['run']==args.run and source_http['source']==args.source and
            source_http['job']==manifest['originals']['http']['jobId'] and len(source_http['lines'])==3 and
            source_http['lines'][0].endswith('##[group]test/sobol-model-attempt.test.ts:') and
            '(pass) the native no-variant sentinel selects only the exact raw fixture' in source_http['lines'][1] and
            '(pass) terminal sender reserves each physical send, strips headers, rejects redirects and retains missing usage' in source_http['lines'][2],
            'Original source HTTP tests missing')
    fixture_path='platform/greenfield/qualification/handoff2/fixtures/organization.fixture.v1.json'
    fixture_bytes=source_file(args.repo,args.source,fixture_path)
    transport=original(args,manifest,'physical','installed-native-physical.json')
    require(manifest['originals']['physical']['artifactName']=='installed-native-physical','Wrong installed campaign')
    original_cases=verify_transport(transport,pins['elf'],pins['generation'],pins['runtime'],json.loads(fixture_bytes))
    require(len(original_cases)==12,'Incomplete stock admission campaign')
    observer=digest(HERE/'observe_provider_fault.py');records={};counts={};projections={}
    for name,pin in [('hang',args.hang_sha),('retry',args.retry_sha)]:
        actual=read_pin(args.raw/(name+'.json'),pin)
        data=actual
        verified=inspect(name,data,pins,observer)
        rejected=negatives(name,data,pins,observer)
        records[name]=data
        counts[name]={'assertions':verified,'negativeSubstitutions':rejected,'originalSha256':pin}
        projections[name+'.projection.json']=data
    for field in ('work','budget','activation'):
        require(records['hang'][field]!=records['retry'][field],'Reused handwritten test context')
    projections['source-http.json']=source_http
    report={'executed':2,'assertions':sum(r['assertions'] for r in counts.values()),'schedules':counts,
            'sourceTests':manifest['originals']['http'],'installedTransport':manifest['originals']['physical'],
            'installedCases':original_cases,'providerFixture':hashlib.sha256(fixture_bytes).hexdigest(),
            'observerSha256':observer,'verdictSha256':digest(HERE/'fault_provider.py'),
            'isolation':'private Linux network namespace containing only loopback'}
    return {'FAULT-04':report},projections


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    source_args(parser)
    parser.add_argument('scope',choices=('sqlite','provider'))
    parser.add_argument('--run',type=int,required=True)
    parser.add_argument('--originals',type=Path,required=True)
    parser.add_argument('--origins-sha',required=True)
    parser.add_argument('--raw',type=Path)
    parser.add_argument('--hang-sha')
    parser.add_argument('--retry-sha')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    pins=open_freeze(args)
    args.repo=args.repo.resolve()
    reports,extra=evaluate(args,pins)
    from assess import H2_PROFILE, canonical, key_identity, require, sha
    from attest import sign
    cases=SQLITE if args.scope=='sqlite' else PROVIDER
    require(tuple(reports)==cases,'Incomplete mandate')
    out=args.output;out.mkdir(exist_ok=False)
    files={}; receipts={}
    def write(name,obj,evidence=False):
        data=canonical(obj);(out/name).write_bytes(data);secret=sha(data)
        if evidence:files[name]=secret
        return secret
    extras=[write(name,obj,True) for name,obj in extra.items()]
    with tempfile.TemporaryDirectory() as work:
        key=Path(work)/'review.key';pub=out/'reviewer.pub'
        subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',key],check=True)
        subprocess.run(['openssl','pkey','-in',key,'-pubout','-out',pub],check=True)
        signer=key_identity(pub)
        dossier=args.freeze/'dossier'
        require(signer not in read_pin(dossier/'subject.json',args.subject)['producerKeys'],'Producer cannot review')
        trust=write('trust.json',{'format':'sobol.release-trust/v1','reviewers':{signer:{'publicKey':pub.read_text(),'criteria':list(cases)}}})
        for case in cases:
            report=reports[case]
            checked=write(case+'.observation.json',{'format':'sobol.h2.reliability.observation.v1','criterion':case,
                'anchors':pins,'originsSha256':args.origins_sha,'reviewerSha256':digest(HERE/'sign_faults.py'),
                'sourcePinProgramSha256':digest(HERE/'fault_inputs.py'),
                'verdictSha256':digest(HERE/('fault_sqlite.py' if args.scope=='sqlite' else 'fault_provider.py')),
                'requiredPredicate':json.loads((args.repo/'platform/greenfield/ops/release/h2-registry.json').read_bytes())['criteria'][case],
                'measurements':report},True)
            idx=case+'.index.json'
            write(idx,{'format':'sobol.h2-execution.v1','subject':args.subject,'criterion':case,'source':args.source,
                   'runtimeSha256':pins['runtime'],'workerSha256':pins['worker'],'installed':args.scope=='provider',
                   'selection':'all','counts':{'executed':report['executed'],'assertions':report['assertions'],'failed':0,'skipped':0},
                   'observations':[checked,*extras]},True)
            name=case+'.receipt.json'
            receipts[name]=sign(dossier,args.subject,H2_PROFILE,out/'trust.json',trust,signer,key,case,'pass',[out/idx],out/name)
    review=write('review.json',{'format':'sobol.h2-review-package.v1','profile':H2_PROFILE,'subject':args.subject,'source':args.source,
        'reviewer':signer,'trust':{'path':'trust.json','sha256':trust},'evidence':files,'receipts':receipts})
    print(json.dumps({'scope':args.scope,'review':review,'trust':trust,'receipts':receipts}))

if __name__=='__main__':
    main()
