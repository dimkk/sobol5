"""Verify an installed recovery lookup which returned a different acknowledged receipt."""
import argparse
import json
import re
import subprocess
import tempfile
from pathlib import Path

from check_transfer_pairs import HERE, PIN, SCENARIO, WORLD, inspect, original, primary_rows
from assess import H2_PROFILE, canonical, key_identity, object_record, require, sha, validate_h2_delivery
from attest import sign
from handoff_host import distinct_runners
from scenario_evidence import assertion_id, sha256


def same(left, right):
    return canonical(left) == canonical(right)


def terminal_runner(jobs, observation, source, run, attempt):
    matches = [j for j in jobs if j['id'] == observation['jobId']]
    require(len(matches) == 1, 'no unique hosted assignment for the terminal transfer')
    job = matches[0]
    require(job.get('status') == 'completed' and job.get('head_sha') == source
            and (job.get('run_id'), job.get('run_attempt')) == (run, attempt)
            and (job.get('name'), job.get('runner_id'), job.get('runner_name')) ==
                (observation['jobName'], observation['runnerId'], observation['runnerName']),
            'terminal hosted assignment differs from the original transfer')
    return {k:job[k] for k in ('id','name','head_sha','run_id','run_attempt','runner_id','runner_name','status','conclusion')}


def mismatched_receipt(variant, restore, lookup, bundle):
    # S15 acknowledged this invocation and the observer read its original writer row.
    original_input = restore['request']
    before = restore['response']
    request_id = original_input['requestId']
    require(isinstance(request_id,str) and re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',request_id)
            and same(before,restore['durableReceipt']) and before['requestId'] == request_id
            and restore['auditChannel'] == before['audit']['channel'] == ('mcp' if variant == 'mcp' else 'office')
            and before['audit']['operation'] == 'state.restore' and before['audit']['causationRequestId'] == request_id
            and before['audit']['actorRef'] == restore['actorRef'] and before['status'] == 'succeeded'
            and type(before['commitSeq']) is int and before['commitSeq'] > 0
            and before['resultRef']['kind'] == 'branch' and sha256(bundle), 'no acknowledged native S15 restore')
    args = original_input['args']
    require(args['expectedManifestDigest'] == args['manifestRef']['digest'] == 'sha256:'+bundle
            and args['manifestRef']['id'] == 'manifest-'+bundle and args['initialState'] == 'paused' and args['name'] == 'Recovered 9001', 'different S15 restore recipe')
    # A query at an older cut, in another branch, or for another request is inconclusive.
    request, after = lookup['request'], lookup['response']
    cut = request['readPoint']
    require(same(request['scope'],original_input['scope']) and request['args'] == {'requestId':request_id}
            and cut['mode'] == 'at' and cut['branchId'] == original_input['scope']['branchId']
            and type(cut['commitSeq']) is int and cut['commitSeq'] >= before['commitSeq']
            and after['readPoint']['branchId'] == cut['branchId']
            and type(after['readPoint']['commitSeq']) is int and after['readPoint']['commitSeq'] == cut['commitSeq']
            and after['coverage']['stateCoverage'] == 'complete', 'different S22 principal scope, input or read cut')
    if variant == 'office':
        physical = lookup['physical']
        require(restore['physical']['confirmed'] is True and restore['physical']['visibleReceipt'] is True
                and restore['physical']['uiRequestId'] == request_id and physical['visibleQueryResult'] is True
                and sha256(physical['visibleResultSha256']), 'missing physical Office restore/retrieval')
    returned = after['data']['receipt']
    require(isinstance(returned,dict) and returned.get('schemaVersion') == before['schemaVersion'] == 'sobol.office-mcp.v1'
            and isinstance(returned.get('requestId'),str) and isinstance(returned.get('operationId'),str),
            'no original structured receipt in the S22 reply')
    if same(returned, before):
        return None
    return {'requestId':request_id,'cut':cut,'acknowledgedReceiptSha256':assertion_id(before),
            'returnedReceiptSha256':assertion_id(returned),'restoreSha256':assertion_id(restore),
            'lookupSha256':assertion_id(lookup)}


def collect(root, signals, definition, subject, runtime, repository, source, run, attempt, load_jobs):
    # This first pass enforces pair/role/world, unique jobs, pins and native request/reply hashes.
    report = inspect(root, signals, subject, runtime, definition, repository, run, attempt)
    steps = {step['id']:step for step in definition['steps']}
    assertion = next(a for a in steps['S22']['assertions'] if a['predicate'] == 'same_receipt')
    cases = []
    jobs = None
    for variant, pair in report['pairs'].items():
        receiver = pair['roles']['receiver']
        if receiver['state'] != 'counterexample' or not pair['primaryRows']['S22']:
            continue
        def read(role, filename):
            return original(root/f'h2-installed-{variant}-{role}-{attempt}'/filename)[0]
        receipt = read('receiver','receipt.json')
        rows = receipt['completed']
        world, = [r for r in rows if r.get('schema') == WORLD and r.get('scenarioId') == SCENARIO]
        observed = primary_rows(rows,world,steps,'receiver')
        if not all(len(observed.get(k,[])) == 1 for k in ('S11','S12','S13','S15','S22')):
            continue
        def evidence(step):
            return observed[step][0]['evidence']
        if not all(pair['signals'].get(k) for k in ('source','target','activated','late-checked')):
            continue
        def signal(k):
            return original(signals/f'h2-cutover-{variant}-{k}-{attempt}'/(k+'.json'))[0]
        public, target, activated, late = (signal(k) for k in ('source','target','activated','late-checked'))
        bundle = public['bundleSha256']
        mismatch = mismatched_receipt(variant,observed['S15'][0],observed['S22'][0],bundle)
        if mismatch is None:
            continue
        runners = {role:read(role,'runner-identity.json') for role in ('donor','receiver')}
        require(pair['assignedDistinctRunners'] and same(evidence('S12')['actions'],
                distinct_runners(runners['donor'],runners['receiver'],variant)), 'different S12 hosted assignments')
        donor_report = read('donor','receipt.json')
        if donor_report is None:
            continue
        donor_rows = donor_report.get('verified',donor_report.get('completed',[]))
        donor_worlds = [r for r in donor_rows if r.get('schema') == WORLD and r.get('scenarioId') == SCENARIO]
        if len(donor_worlds) != 1:
            continue
        donor_world = donor_worlds[0]
        exports = primary_rows(donor_rows,donor_world,steps,'donor').get('S09',[])
        if len(exports) != 1:
            continue
        exported = exports[0]['response']
        require(same(exported,exports[0]['durableReceipt']) and exported['status'] == 'succeeded'
                and exported['resultRef']['digest'] == 'sha256:'+bundle,'different original S09 export')
        local = {k:world[k] for k in ('bootSha256','installationSha256')}
        donor = evidence('S12')['donor']
        require(all(sha256(donor[k]) and donor[k] == donor_world[k] and donor[k] != local[k] for k in local)
                and same(evidence('S12')['receiver'],local) and same(evidence('S13')['receiver'],local)
                and evidence('S13')['firstNativeLaunch']['databaseExistedBeforeLaunch'] is False
                and evidence('S13')['firstNativeLaunch']['databaseCreatedByLaunch'] is True
                and evidence('S13')['firstNativeLaunch']['generation'] == runtime['generation'],
                'S22 has no distinct cold receiver')
        portable = evidence('S11')
        require(public['phase'] == 'source-export-survived-sigkill' and portable['authenticatedFiles']['portable.json'] == bundle
                and portable['separatelyPinnedManifest'] == portable['authenticatedFiles']['manifest.json'] == public['manifestSha256']
                and portable['separatelyPinnedSigner'] == portable['authenticatedFiles']['signer.pem'] == public['signerSha256']
                and activated['activated']['authority'] == target['target']['authority']
                and public['sealDigest'] == activated['activated']['sealDigest'] == late['sealDigest']
                and (late['variant'],late['generation'],late['runtimeSha256']) == (variant,runtime['generation'],runtime['tarSha256'])
                and any(same(r,{'phase':'peer-retired-response-refusal',**late}) for r in rows),
                'different donor publication, receiver reservation or late response')
        if jobs is None:
            jobs = load_jobs()
        assignments = {role:terminal_runner(jobs,r,source,run,attempt) for role,r in runners.items()}
        require(assignments['receiver']['conclusion'] == 'failure','receiver has no original terminal failure')
        cases.append({'variant':variant,'assertion':assertion,'assertionSha256':assertion_id(assertion),'world':world,
                      'terminalJobs':assignments,'publications':pair['signals'],'receiverOriginal':receiver['receiptSha256'],
                      'donorOriginal':pair['roles']['donor']['receiptSha256'],
                      'runners':{k:v['runnerSha256'] for k,v in pair['roles'].items()},**mismatch})
    return cases


def review(args):
    dossier = args.frozen/'dossier'
    manifest = object_record(dossier/'manifest.json',args.manifest)
    subject = object_record(dossier/'subject.json',args.subject)
    require(manifest['subject'] == args.subject and not manifest['receipts'] and subject['profile'] == H2_PROFILE, 'different frozen subject')
    runtime,worker = validate_h2_delivery(dossier,subject['inputs'])
    scope_pin = subject['inputs']['migrationScope']
    source = object_record(dossier/'objects'/scope_pin,scope_pin)['source']
    require(source == subprocess.check_output(['git','-C',HERE,'rev-parse','HEAD'],text=True).strip(), 'different verifier source')
    definition = object_record(next((HERE.parent/'fixtures/scenarios').glob(f'{SCENARIO}-*.json')),PIN)
    cases = collect(args.root,args.signals,definition,args.subject,runtime,args.repository,source,args.run,args.attempt,
                    lambda:json.loads(args.jobs.read_bytes()))
    if not cases:
        return {'disposition':'no_verified_counterexample'}
    args.destination.mkdir()
    original = args.destination/'mismatches.json'
    original.write_bytes(canonical({'format':'sobol.h2.transfer-s22-mismatch.v1','repository':args.repository,
            'run':args.run,'attempt':args.attempt,'scenario':PIN,'cases':cases}))
    index = args.destination/'E2E-03.index.json'
    index.write_bytes(canonical({'format':'sobol.h2-execution.v1','criterion':SCENARIO,'subject':args.subject,
            'source':source,'runtimeSha256':runtime['tarSha256'],'workerSha256':worker['archiveSha256'],'installed':True,
            'scenario':PIN,'selection':'S22.same_receipt counterexamples','counts':{'executed':len(cases),'assertions':len(cases),'failed':len(cases),'skipped':0},
            'observations':[sha(original.read_bytes())]}))
    with tempfile.TemporaryDirectory() as work:
        private = Path(work)/'review.key'
        public = args.destination/'reviewer.pub'
        subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',private],check=True)
        subprocess.run(['openssl','pkey','-in',private,'-pubout','-out',public],check=True)
        reviewer = key_identity(public)
        require(reviewer not in subject['producerKeys'],'producer cannot sign E2E-03')
        trust = args.destination/'trust.json'
        trust.write_bytes(canonical({'format':'sobol.release-trust/v1','reviewers':{
                reviewer:{'publicKey':public.read_text(),'criteria':[SCENARIO]}}}))
        trust_sha = sha(trust.read_bytes())
        filename = 'E2E-03.receipt.json'
        receipt = sign(dossier,args.subject,H2_PROFILE,trust,trust_sha,reviewer,private,SCENARIO,'fail',[index],args.destination/filename)
    package = args.destination/'review.json'
    package.write_bytes(canonical({'format':'sobol.h2-review-package.v1','profile':H2_PROFILE,'subject':args.subject,
            'source':source,'reviewer':reviewer,'trust':{'path':'trust.json','sha256':trust_sha},
            'evidence':{p.name:sha(p.read_bytes()) for p in (original,index)},'receipts':{filename:receipt}}))
    return {'disposition':'fail','review':sha(package.read_bytes()),'trust':trust_sha}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('frozen','root','signals','destination'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--jobs',type=Path,required=True)
    for name in ('subject','manifest','repository'):
        parser.add_argument('--'+name,required=True)
    for name in ('run','attempt'):
        parser.add_argument('--'+name,type=int,required=True)
    print(json.dumps(review(parser.parse_args())))
