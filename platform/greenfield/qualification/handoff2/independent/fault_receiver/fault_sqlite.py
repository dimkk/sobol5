"""Check writer interruptions and retry using source-bound SQLite observations."""
import copy
import hashlib
import json

from fault_inputs import require


def rollback(case):
    from review_sqlite_boundaries import TABLES, committed
    before=case['before']
    require(case['schedule']=='transaction' and case['input']['op']=='control.stageInput','Unrelated native writer')
    require(before=={'revision':case['input']['expected']['branchRevision'],
                     **{k:[] for k in ('events','projection','journal','receipts','intents')}},'Bad sqlite pre-state')
    require(case['pre']=={'signal':'SIGKILL','acknowledged':False,'witness':'before-receipt','visible':before}
            and case['snapshot']==case['snapshotAfter']==before,'Writer state leaked across the kill')
    require(case['faults']==[{'refusal':'qualification_abort_'+table,'table':table,'visible':before} for table in TABLES],
            'Incomplete abort-boundary controls')
    committed(case)
    require(case['committed']['revision']==before['revision']+2,'Positive transaction did not commit')
    return 5+len(TABLES)


def retry(case):
    from review_sqlite_boundaries import committed
    committed(case)
    original,again=case['committed'],case['reopened']
    require(case['schedule']=='transaction','Different writer schedule')
    digest=hashlib.sha256(json.dumps(case['reply'],separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
    require(case['post']=={'acknowledged':False,'signal':'SIGKILL','witness':'before-ack '+digest},
            'Lost acknowledgement does not correspond to this committed reply')
    require(case['snapshot']==case['snapshotAfter']==case['before'] and original!=case['before'],'Missing old and new read points')
    require(again==original,'Different result after retry and reopening')
    require(len(original['journal'])==len(original['receipts'])==len(original['intents'])==1,'Duplicated effects')
    req=case['input']['requestId'];reply=case['reply']
    require(original['receipts'][0]['response']==reply and
            req==reply['requestId']==original['journal'][0]['request']==original['receipts'][0]['request'],
            'Mismatched retries and responses')
    require(original['intents'][0]['token']==case['input']['declaredEffects'][0]['operationId'] and
            original['intents'][0]['origin_commit']==original['journal'][0]['seq']==reply['commitSeq'] and
            case['input']['declaredEffects']==reply['declaredEffects'],'Different effect or commit receipt')
    return 8


def substitutions(tag, case, checker):
    tests={'FAULT-02':[
        lambda r:r['pre'].update(witness='before-transaction'),lambda r:r['pre'].update(signal='SIGTERM'),
        lambda r:r['pre'].update(visible=r['committed']),lambda r:r['pre'].update(acknowledged=True),
        lambda r:r['faults'].pop(),lambda r:r['faults'][0].update(visible=r['committed']),
        lambda r:r.update(snapshotAfter=r['committed']),lambda r:r['committed']['events'].pop()],
        'FAULT-03':[
        lambda r:r['post'].update(acknowledged=True),lambda r:r['post'].update(witness='before-ack '+'0'*64),
        lambda r:r['post'].update(signal='SIGTERM'),lambda r:r['reopened']['receipts'].clear(),
        lambda r:r['reopened']['intents'].append(r['committed']['intents'][0]),lambda r:r['reply'].update(requestId='other'),
        lambda r:r['committed']['intents'][0].update(origin_commit=0),lambda r:r['committed']['journal'].append(r['committed']['journal'][0])]}[tag]
    for alter in tests:
        changed=copy.deepcopy(case)
        alter(changed)
        try:
            checker(changed)
        except (ValueError, KeyError, TypeError, IndexError):
            continue
        raise ValueError('Accepted substituted case '+tag)
    return len(tests)


def evaluate_sqlite(repo, pins, raw):
    from review_sqlite_boundaries import validate
    require(raw['source']==pins['source'] and raw['productTree']==pins['productTree'] and raw['node']==pins['node'],
            'Wrong source, product or node executable')
    require(validate(repo,raw,'INT-01')==8,'Detached stock atomic verification failed')
    case=raw['cases'][0]
    return {tag:{'executed':1,'assertions':fn(case),'negativeSubstitutions':substitutions(tag,case,fn),
                 'source':raw['source'],'observerSha256':raw['observerSha256'],'fixtureSha256':raw['fixtureSha256'],
                 'writerCut':case['pre']['witness'] if tag=='FAULT-02' else 'before-ack',
                 'durableJournalRows':len(case['reopened']['journal']),
                 'durableReceiptRows':len(case['reopened']['receipts']),
                 'durableDeclaredEffects':len(case['reopened']['intents'])}
            for tag,fn in [('FAULT-02',rollback),('FAULT-03',retry)]}
