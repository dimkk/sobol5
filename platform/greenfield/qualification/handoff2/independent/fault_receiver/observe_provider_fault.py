"""Observe admission, public spending and durable attempt rows during bounded loopback provider faults."""
import argparse
import contextlib
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from uuid import uuid4

from fault_inputs import open_freeze, source_args, stage, require, digest
from fault_provider import public

def now():
    return time.monotonic_ns()

def rows(database,order):
    with contextlib.closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True)) as db:
        db.row_factory=sqlite3.Row
        db.execute('BEGIN')
        charges=[dict(row) for row in db.execute("""
            SELECT p.attempt,p.turn_attempt,p.logical_id,p.body_digest,p.kind,p.max_input,p.max_output,c.hold,c.settlement,
                   pr.input_rate,pr.output_rate,p.work_order_id,j.thread,j.run
            FROM sobol_control_native_physical p JOIN sobol_control_charges c ON c.attempt=p.attempt
            JOIN sobol_control_native_prices pr ON pr.attempt=p.attempt
            LEFT JOIN sobol_control_native_orders j ON j.attempt=p.turn_attempt
            WHERE p.work_order_id=? ORDER BY p.rowid""",(order,))]
        jobs=[dict(row) for row in db.execute("""
            SELECT j.thread,j.run,j.attempt,t.status AS attempt_status,r.status AS run_status,a.status AS activation
            FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
            LEFT JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run AND t.thread_id=j.thread
            LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread WHERE j.order_id=?""",(order,))]
    return {'charges':charges,'jobs':jobs}

def terminal(result):
    states={'completed','failed','cancelled','interrupted'}
    return len(result['jobs'])==1 and all(result['jobs'][0][k] in states for k in ('run_status','attempt_status'))


class Receiver(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def forward(self,body):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.upstream,timeout=40)
        try:
            conn.request('POST',self.path,body=body,headers={'Content-Type':'application/json'})
            response=conn.getresponse()
            return response.status,response.getheader('Content-Type'),response.read()
        finally:
            conn.close()

    def reply(self,status,kind,body):
        self.send_response(status)
        self.send_header('Content-Type',kind)
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def close_stream(self):
        self.close_connection=True
        with contextlib.suppress(OSError):
            self.connection.shutdown(socket.SHUT_RDWR)

    def do_POST(self):
        ctrl=self.server.ctrl
        require(self.path=='/v1/chat/completions','Unexpected local fixture route')
        size=int(self.headers.get('Content-Length','0'))
        require(0<size<4_000_000,'Invalid local request size')
        body=self.rfile.read(size)
        if not ctrl['armed']:
            self.reply(*self.forward(body))
            return
        with ctrl['lock']:
            ordinal=len(ctrl['wire'])+1
            event={'ordinal':ordinal,'bodySha256':hashlib.sha256(body).hexdigest(),
                   'received':now(),'beforeBody':rows(ctrl['db'],ctrl['order'])}
            ctrl['wire'].append(event);ctrl['started'].set()
        if ctrl['mode']=='hang':
            require(ordinal==1 and ctrl['release'].wait(90),'Unexpected request or missed hang barrier')
            event.update(closed=now(),reply='peer-closed-without-headers-usage-or-body')
            self.close_stream();ctrl['closed'].set()
            return
        if ordinal==2:
            status,kind,response=self.forward(body)
            require(status==200 and response.endswith(b'data: [DONE]\n\n'),'Incomplete real deterministic response')
            frames=[json.loads(line[6:]) for line in response.splitlines() if line.startswith(b'data: {')]
            usage,=[frame['usage'] for frame in frames if 'usage' in frame]
            event.update(responseSha256=hashlib.sha256(response).hexdigest(),reply='successful-SSE-with-usage',
                         responseUsage=[usage['prompt_tokens'],usage['completion_tokens']])
            self.reply(status,kind,response)
            return
        require(ordinal==1 and ctrl['release'].wait(45),'Unexpected retry or missed delay barrier')
        model=json.loads(body)['model']
        frame={'id':'fault04-local','object':'chat.completion.chunk','created':1,'model':model,
               'choices':[{'index':0,'delta':{'role':'assistant','content':'partial'},'finish_reason':None}]}
        first=('data: '+json.dumps(frame)+'\n\n').encode()
        self.protocol_version='HTTP/1.1'
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream');self.send_header('Transfer-Encoding','chunked')
        self.send_header('Connection','close');self.end_headers()
        self.wfile.write(('%x\r\n'%len(first)).encode()+first+b'\r\n');self.wfile.flush()
        event.update(frameSha256=hashlib.sha256(first).hexdigest(),firstFrame=now())
        ctrl['partial'].set()
        require(ctrl['cut'].wait(45),'Missed SSE cut barrier')
        event.update(closed=now(),reply='interrupted-chunked-SSE-without-usage-or-DONE')
        self.close_stream()


def run(args):
    pins=open_freeze(args)
    require(not args.output.exists() and args.output.parent.is_dir(),'New output in an existing private directory required')
    interfaces=[line.split(':',1)[0].strip() for line in Path('/proc/net/dev').read_text().splitlines()[2:]]
    require(os.getuid()!=0 and interfaces==['lo'],'Non-root receiver on loopback only required')
    kit=args.kit.resolve()
    require(digest(args.archive)==pins['runtime'] and digest(kit/'generation/bin/node')==pins['node'] and
            digest(kit/'generation/bin/opencode')==pins['elf'],'Unrelated runtime or installed binaries')
    qualification=args.output.parent/('qualified-'+args.mode)
    stage(args.repo,args.source,qualification)
    sys.path[:0]=[str(qualification),str(kit/'platform/greenfield/ops/recovery')]
    import native_inference
    from installed import launch
    from handoff_host import branch_expected
    from office_mcp_scenario import NoRedirect,administrative_token,owner_command
    ctrl={k:threading.Event() for k in ('started','release','cut','partial','closed')}
    ctrl.update(armed=False,wire=[],lock=threading.Lock(),mode=args.mode)
    report={**pins,'mode':'no-headers-until-owner-cancels' if args.mode=='hang' else 'cut-with-one-funded-retry',
            'format':'sobol.h2.diagnostic-loopback-fault.v1','interfaces':interfaces,'observerSha256':digest(Path(__file__)),
            'wire':ctrl['wire'],'phase':'starting','snapshots':{}}
    original=native_inference.deterministic_provider
    @contextlib.contextmanager
    def with_fault(seed,**kwargs):
        with original(seed,**kwargs) as witness, ThreadingHTTPServer(('127.0.0.1',0),Receiver) as proxy:
            settings=witness.config['providers'][witness.selection.split('/',1)[0]]['settings']
            upstream=urllib.parse.urlsplit(settings['baseURL'])
            require(upstream.hostname=='127.0.0.1','Provider must be local')
            proxy.upstream=upstream.port;proxy.ctrl=ctrl
            settings['baseURL']=f'http://127.0.0.1:{proxy.server_port}/v1'
            serving=threading.Thread(target=proxy.serve_forever,daemon=True);serving.start()
            try:
                yield witness
            finally:
                ctrl['release'].set();ctrl['cut'].set();proxy.shutdown();serving.join(4)
    native_inference.deterministic_provider=with_fault
    try:
        with launch(kit,pins['generation'],True) as env:
            origin,bootstrap,_,_,database,_,standard,_,witness=env
            def rpc(tag,payload):
                req={'origin':origin,'bootstrap':bootstrap,'tag':tag,'payload':payload}
                result=subprocess.run([kit/'generation/bin/node',qualification/'mcp_receiver_owner.mjs'],
                             input=json.dumps(req).encode(),capture_output=True,timeout=125,check=True)
                reply=json.loads(result.stdout)
                require(reply['_tag']=='Success','Native RPC did not succeed')
                return reply['value']
            def read(op,scope,args=None):
                return rpc('sobol.officeQuery',{'operation':op,'input':{'scope':scope,'readPoint':{'mode':'live'},'args':args or {}}})
            def write(op,scope,args):
                return rpc('sobol.officeCommand',{'operation':op,'input':{'scope':scope,'requestId':str(uuid4()),
                          'expected':branch_expected(read,scope),'args':args}})
            baseline=standard()
            require(baseline['physicalRequests']==1,'Native positive control missing')
            report['baseline']={k:baseline[k] for k in ('physicalRequests','requestSha256','providerModel')}
            selected={'instanceId':'opencode','model':witness.selection}
            proj=rpc('projects.mutate',{'type':'project.update','commandId':str(uuid4()),'projectId':baseline['nativeProject'],
                                         'defaultModelSelection':selected})
            require(proj['defaultModelSelection']==selected,'Model registration failed')
            fid={'id':'fault04','digest':'sha256:'+hashlib.sha256(b'Fault 04').hexdigest()}
            seed=rpc('sobol.officeCommand',{'operation':'organization.create','input':{'requestId':str(uuid4()),
                'expected':{'policyRevision':1},'args':{'name':'Loopback fault','initialState':'paused','advisorDefinitionRef':fid}}})
            require(seed['status']=='succeeded','Organization refused')
            scope=seed['resultRef']['scope']
            http=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
            owner=administrative_token(origin,bootstrap,http)
            tokens,minor=(100000,100000) if args.mode=='hang' else (640,1024)
            wallet=owner_command(origin,owner,http,{'op':'control.fund','requestId':str(uuid4()),'scope':scope,
                'expected':branch_expected(read,scope),'authorizationRef':fid,'amount':{'money':{'currency':'XTS','minorUnits':minor},
                'tokens':tokens,'wallTimeMs':None},'tariff':{'inputTokenMinorUnits':1,'outputTokenMinorUnits':4}})
            work=write('workOrder.create',scope,{'title':'Observe provider delay','description':witness.prompt+' Acknowledge fixture.',
                'criteria':{'kind':'draft','draft':{'items':[{'id':'one','description':'Observe the reply.',
                'verification':{'kind':'test','instruction':'Check the fixture reply.'},'required':True}]}},
                'priority':'normal','assigneeId':None,'parentWorkOrderId':None})
            require(work['status']=='succeeded','Work creation refused')
            order=work['resultRef']['id']
            report.update(work=order,budget=wallet['budgetId'])
            ctrl.update(armed=True,db=database,order=order)
            def capture(name):
                ledger=rows(database,order);groups=read('resources.get',scope)['data']['groups']
                report['snapshots'][name]={'ns':now(),'ledger':ledger,'resources':groups}
            def wait_terminal(seconds):
                end=time.monotonic()+seconds
                while time.monotonic()<end and not terminal(rows(database,order)):
                    time.sleep(.15)
            capture('initial')
            resumed=write('scope.resume',scope,{'reason':'Observe funded loopback stream recovery.'})
            require(resumed['status']=='accepted','Native activation refused')
            report['activation']=resumed['operationId']
            require(ctrl['started'].wait(75),'Native sender did not contact bounded provider')
            capture('delayed-before-headers')
            time.sleep(2);capture('still-waiting-for-headers')
            if args.mode=='hang':
                paused=write('scope.pause',scope,{'reason':'Stop pending loopback request before any headers or usage.'})
                require(paused['status']=='succeeded' and paused['phase']=='paused','Owner pause did not commit')
                report['pause']={'status':paused['status'],'phase':paused['phase'],'commitSeq':paused['commitSeq'],'id':paused['operationId']}
                capture('pause-committed-while-provider-hung')
                wait_terminal(25);capture('before-ending-hung-connection')
                ctrl['release'].set();require(ctrl['closed'].wait(20),'No confirmation of zero-byte receiver close')
            else:
                ctrl['release'].set();require(ctrl['partial'].wait(20),'No first SSE frame')
                capture('first-frame-no-usage');time.sleep(2);capture('stalled-no-usage')
                ctrl['cut'].set()
            wait_terminal(80)
            capture('after-interruption');capture('reopened-after-terminal-or-deadline')
            report['observedTerminal']=terminal(rows(database,order));report['phase']='observed'
    finally:
        native_inference.deterministic_provider=original
        ctrl['release'].set();ctrl['cut'].set()
    args.output.write_text(json.dumps(public(report),sort_keys=True,separators=(',',':')))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    source_args(parser)
    parser.add_argument('--kit',required=True,type=Path)
    parser.add_argument('--archive',required=True,type=Path)
    parser.add_argument('mode',choices=('hang','retry'))
    parser.add_argument('output',type=Path)
    run(parser.parse_args())
