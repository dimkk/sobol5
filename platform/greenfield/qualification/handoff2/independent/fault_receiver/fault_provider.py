"""Verify live reservations and durable terminal accounting across two real fault schedules."""
import copy
import hashlib
import json

from fault_inputs import require


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def public(value):
    identifiers={'id','subjectId','work','budget','activation','attempt','turn_attempt','logical_id','work_order_id','thread','run'}
    if isinstance(value,list):
        return [public(item) for item in value]
    if isinstance(value,dict):
        return {key:sha(item.encode()) if key in identifiers and isinstance(item,str) and not
                (key=='activation' and item in ('running','cancelled')) else public(item) for key,item in value.items()}
    return value


def response_bytes(complete,model):
    if not complete:
        frame={'id':'fault04-local','object':'chat.completion.chunk','created':1,'model':model,
               'choices':[{'index':0,'delta':{'role':'assistant','content':'partial'},'finish_reason':None}]}
        return ('data: '+json.dumps(frame)+'\n\n').encode()
    chunks=[]
    reply='reply-'+sha(b'answer:4387')[:24]
    for delta,end in (({'role':'assistant'},None),({'content':reply},None),({},'stop')):
        frame={'id':'chatcmpl-witness','object':'chat.completion.chunk','created':1,'model':model,
               'choices':[{'index':0,'delta':delta,'finish_reason':end}]}
        if end:
            frame['usage']={'prompt_tokens':17,'completion_tokens':5,'total_tokens':22}
        chunks.append('data: '+json.dumps(frame)+'\n\n')
    return (''.join(chunks)+'data: [DONE]\n\n').encode()


def inspect(mode, data, pins, observer):
    passed=[]
    def check(predicate, name):
        require(predicate,mode+': '+name)
        passed.append(name)
    check(all(data[k]==v for k,v in pins.items()) and data['observerSha256']==observer and
          data['interfaces']==['lo'] and data['phase']=='observed' and data['observedTerminal'] is True,'wrong receiver or candidate')
    base=data['baseline']
    check(base['physicalRequests']==1 and len(base['requestSha256'])==64,'missing native positive control')
    edges=data['wire'];snaps=data['snapshots'];final=snaps['reopened-after-terminal-or-deadline']
    expected=1 if mode=='hang' else 2
    check(len(edges)==expected and [x['ordinal'] for x in edges]==list(range(1,expected+1)),'wire cardinality')
    check(snaps['initial']['ledger']=={'charges':[],'jobs':[]},'different initial ledger')
    group,=snaps['initial']['resources']
    money=lambda x:{'currency':'XTS','minorUnits':x}
    amount=lambda t,x:{'tokens':t,'money':money(x),'wallTimeMs':None}
    bounds=(100000,100000) if mode=='hang' else (640,1024)
    def wallet(snapshot, reserved,spent,tokens):
        g,=snapshot['resources'];m=g['metrics']
        return (g['subjectId']==group['subjectId'] and g['limit']==amount(*bounds) and
                m['reserved']==money(reserved) and m['spent']==money(spent) and m['tokens']==tokens)
    check(wallet(snaps['initial'],0,0,0),'initial wallet')
    wire_charges=[]
    for i,edge in enumerate(edges):
        led=edge['beforeBody'];job,=led['jobs']
        check(len(led['charges'])==i+1 and job['attempt_status']==job['run_status']=='running','unreserved send')
        for row in led['charges']:
            check(row['work_order_id']==data['work'] and row['thread']==job['thread'] and row['run']==job['run'] and
                  row['turn_attempt']==job['attempt'] and row['kind']=='primary' and row['settlement'] is None and
                  json.loads(row['hold'])==amount(320,512) and (row['max_input'],row['max_output'],row['input_rate'],row['output_rate'])==(256,64,1,4),
                  'different native job, hold or tariff')
        row=led['charges'][-1]
        check(edge['bodySha256']==row['body_digest'] and led['charges'][:-1]==wire_charges,'body digest or older hold changed')
        wire_charges.append(row)
    check(len({r['attempt'] for r in wire_charges})==expected and len({r['turn_attempt'] for r in wire_charges})==1,
          'incorrect physical attempt identity')
    for s in ('delayed-before-headers','still-waiting-for-headers'):
        sample=snaps[s];job,=sample['ledger']['jobs']
        check(sample['ledger']['charges']==wire_charges[:1] and job['run_status']==job['attempt_status']=='running' and
              wallet(sample,512,0,0),'pending request lost or consumed its reservation')
    check(edges[0]['received']<snaps['delayed-before-headers']['ns']<snaps['still-waiting-for-headers']['ns'] and
          snaps['still-waiting-for-headers']['ns']-snaps['delayed-before-headers']['ns']>=2_000_000_000,'missing delayed response')
    state='interrupted' if mode=='hang' else 'completed'
    job,=final['ledger']['jobs'];first,=edges[0]['beforeBody']['jobs']
    check(job['run_status']==job['attempt_status']==state and all(job[k]==first[k] for k in ('thread','run','attempt')),
          'wrong job or terminal state')
    check(snaps['after-interruption']['ledger']==final['ledger'] and snaps['after-interruption']['resources']==final['resources'] and
          snaps['after-interruption']['ns']<final['ns'],'independent terminal reads disagree')
    check(final['ledger']['charges'][0]==wire_charges[0],'ambiguous first charge was settled or released')
    if mode=='hang':
        check(data['mode']=='no-headers-until-owner-cancels' and edges[0]['reply']=='peer-closed-without-headers-usage-or-body'
              and 'firstFrame' not in edges[0] and data['pause']['status']=='succeeded' and data['pause']['phase']=='paused','pause did not commit during hang')
        paused=snaps['pause-committed-while-provider-hung'];at=snaps['before-ending-hung-connection'];j,=at['ledger']['jobs']
        check(snaps['still-waiting-for-headers']['ns']<paused['ns']<at['ns']<edges[0]['closed']<snaps['after-interruption']['ns'] and
              j['run_status']==j['attempt_status']=='interrupted' and j['activation']=='cancelled','hang released before interruption')
        check(all(s['ledger']['charges']==wire_charges and wallet(s,512,0,0) for s in (paused,at,final)),'final unknown liability')
    else:
        check(data['mode']=='cut-with-one-funded-retry' and edges[0]['reply']=='interrupted-chunked-SSE-without-usage-or-DONE' and
              edges[1]['reply']=='successful-SSE-with-usage' and edges[0]['bodySha256']==edges[1]['bodySha256'],'incomplete retry or different body')
        model=base['providerModel'].split('/')[1]
        check(edges[0]['frameSha256']==sha(response_bytes(False,model)) and edges[1]['responseSha256']==sha(response_bytes(True,model)) and
              edges[1]['responseUsage']==[17,5],'observed frames do not establish expected usage')
        a=snaps['first-frame-no-usage'];b=snaps['stalled-no-usage']
        check(snaps['still-waiting-for-headers']['ns']<edges[0]['firstFrame']<a['ns']<b['ns']<edges[0]['closed']<
              edges[1]['received']<snaps['after-interruption']['ns'] and b['ns']-a['ns']>=2_000_000_000,'missing partial stream or retry out of order')
        check(all(wallet(s,512,0,0) and s['ledger']['charges']==wire_charges[:1] for s in (a,b)),'partial frame accepted as final usage')
        check(final['ledger']['charges']==[wire_charges[0],dict(wire_charges[1],settlement='[17,5]')] and
              wallet(final,512,37,22),'retry usage or final liability incorrect')
    return len(passed)


def negatives(mode,data,pins,observer):
    mutations=[lambda r:r['wire'][0]['beforeBody']['charges'].clear(),lambda r:r['wire'][0].update(bodySha256='0'*64),
               lambda r:r['snapshots']['still-waiting-for-headers']['resources'][0]['metrics']['reserved'].update(minorUnits=0),
               lambda r:r['snapshots']['reopened-after-terminal-or-deadline']['ledger']['charges'][0].update(settlement='[0,0]'),
               lambda r:r['snapshots']['after-interruption']['ledger']['jobs'][0].update(run_status='running')]
    if mode=='hang':
        mutations += [lambda r:r['pause'].update(phase='running'),lambda r:r['wire'][0].update(closed=r['wire'][0]['received'])]
    else:
        mutations += [lambda r:r['wire'][1].update(responseSha256='0'*64),
                      lambda r:r['wire'][1]['beforeBody']['charges'][1].update(attempt=r['wire'][0]['beforeBody']['charges'][0]['attempt']),
                      lambda r:r['wire'][1].update(bodySha256='0'*64),lambda r:r['snapshots']['first-frame-no-usage']['ledger']['charges'].clear()]
    for mutation in mutations:
        wrong=copy.deepcopy(data);mutation(wrong)
        try:
            inspect(mode,wrong,pins,observer)
        except (ValueError, KeyError, TypeError, IndexError):
            continue
        raise ValueError('Accepted substituted primary record in '+mode)
    return len(mutations)
