import sys,os,subprocess,json,tempfile,contextlib,urllib.request,hashlib,secrets,concurrent.futures,time,sqlite3,re
from pathlib import Path
import argparse
parser=argparse.ArgumentParser()
parser.add_argument('kit',type=Path)
parser.add_argument('archive',type=Path)
parser.add_argument('source',type=Path)
parser.add_argument('receipt',type=Path)
args=parser.parse_args()
kit=args.kit.resolve()

runtime=kit/'generation'
topic=args.source.resolve()/'platform/greenfield'
sys.path.insert(0,str(topic/'ops/recovery'))
from native_inference import deferred_providers
sys.path.insert(0,str(kit/'platform/greenfield/ops/recovery'))
import runtime_health as runner
prooffile=args.receipt.resolve()
fixture_sha=hashlib.sha256((topic/'ops/recovery/native_inference.py').read_bytes()).hexdigest()
if fixture_sha!='321c6abd86029ee96dbe91373ea8e760e8754e76310f7c61aa4588a893338480':
 raise ValueError('Receiver fixture revision differs')

proof={'kit':json.loads((kit/'kit.json').read_bytes())['generation'],'candidateTarSha256':'59f7729ca8b8d253837a217fcc601dbba001f1181939d9d6ee886310740c8015','fixtureRevision':'738eb11b1e2bcde558e8e340910566203032a4d5','fixtureSha256':fixture_sha,'instances':[],'catalogs':[]}
with args.archive.open('rb') as archive:
 archive_sha=hashlib.file_digest(archive,'sha256').hexdigest()
if archive_sha!=proof['candidateTarSha256']:raise ValueError('Historical archive bytes differ')
proof['archiveBytes']=args.archive.stat().st_size
if proof['kit']!='9eb3ce1cdbed4725cbde268484427e62b0e320f823360169cb0d08aa4eda95b5':
 raise ValueError('Historical generation differs')
# Confirm the receiver is exercising the delivered generation before invoking it.
subprocess.run([sys.executable,'-I',str(kit/'platform/greenfield/ops/recovery/verify_toolkit.py'),str(runtime),'--expect',proof['kit']],check=True,stdout=subprocess.DEVNULL)
def save():
 prooffile.write_text(json.dumps(proof,sort_keys=True,indent=2)+'\n')
def digest(x):
 return hashlib.sha256(x).hexdigest()
def safe(value):
 # Only publish categories that have a fixed, public meaning.
 value=str(value).lower()
 return [p for p in ['provider turn failed','not found','not available','invalid','disabled','not configured','timeout','unknown provider','not installed','model','opencode_alt','permission denied','policy','no matching'] if p in value]
with tempfile.TemporaryDirectory(prefix='sobol-dual-10a3-') as t, contextlib.ExitStack() as stack:
 state=Path(t)
 home,project,env=runner.config(runtime,state,opencode=runtime/'bin/opencode',engineering=False)
 config,count,w,start=stack.enter_context(deferred_providers('actual-dual-instance-10a3'))
 selections=[w.selection,w.alternate_selection]; ids=['opencode','opencode_alt']
 sf=home/'userdata/settings.json';settings=json.loads(sf.read_bytes())
 base=settings['providerInstances']['opencode']
 for sid,selection in zip(ids,selections):
  provider,model=selection.split('/')
  profile={**config,'model':selection,'providers':{provider:config['providers'][provider]},
           'policies':[{'action':'provider.use','resource':'*','effect':'deny'},{'action':'provider.use','resource':provider,'effect':'allow'}]}
  controls={'OPENCODE_CONFIG_CONTENT':json.dumps(profile),'OPENCODE_DISABLE_MODELS_FETCH':'1','OPENCODE_DISABLE_AUTOUPDATE':'1','OPENCODE_DISABLE_FFF':'1'}
  settings['providerInstances'][sid]={**base,'environment':[{'name':k,'value':v} for k,v in controls.items()]}
  opaque='t3.'+digest(json.dumps([sid,selection],separators=(',',':')).encode())
  proof['instances'].append({'instanceId':sid,'driver':base['driver'],'selection':selection,'opaqueId':opaque,'endpoint':profile['providers'][provider]['settings']['baseURL']})
 sf.write_text(json.dumps(settings))
 port=runner.port();origin='http://127.0.0.1:'+str(port);secret=secrets.token_hex(32)
 fd=stack.enter_context(tempfile.TemporaryFile()); fd.write(json.dumps({'mode':'desktop','host':'127.0.0.1','port':port,'t3Home':str(home),'noBrowser':True,'tailscaleServeEnabled':False,'tailscaleServePort':443,'shellEnvironmentPrepared':True,'desktopBootstrapToken':secret}).encode());fd.seek(0)
 logs=stack.enter_context(tempfile.TemporaryFile());argv=runner.t3_args(runtime,home,project,port);argv[-1:-1]=['--bootstrap-fd',str(fd.fileno())]
 server=subprocess.Popen(argv,cwd=project,env=env,pass_fds=(fd.fileno(),),stdout=logs,stderr=logs,start_new_session=True)
 stack.callback(runner.stop,server);runner.read_when_ready(server,urllib.request.Request(origin+'/api/auth/session'),logs)
 def cli(*args,timeout=140):
  return subprocess.run([*argv[:2],*map(str,args),'--base-dir',str(home)],cwd=project,env=env,capture_output=True,text=True,timeout=timeout)
 def catalog():
  q=json.dumps({'origin':origin,'bootstrap':secret,'tag':'server.getConfig','payload':{}})
  reply=subprocess.run([argv[0],str(topic/'qualification/handoff2/mcp_receiver_owner.mjs')],cwd=project,env=env,input=q,text=True,capture_output=True,timeout=26)
  if reply.returncode:return {'clientError':reply.returncode,'safeError':safe(reply.stderr)}
  obj=json.loads(reply.stdout);data=obj.get('value',{});providers=data.get('providers',[])
  return {'topKeys':list(data) if not providers else [],'inventory':[{'id':p.get('instanceId'),'enabled':p.get('enabled'),'installed':p.get('installed'),'status':p.get('status'),'auth':(p.get('auth') or {}).get('status'),'retained':p.get('modelsRetained'),'availability':p.get('availability'),'models':[m['slug'] for m in p.get('models',[]) if isinstance(m,dict) and 'release-witness' in m.get('slug','')]} for p in providers if p.get('instanceId') in ids]}
 proof['preStartCount']=count();proof['catalogs'].append(catalog())
 proof['started']=start()
 result=cli('project','add',project)
 proof['projectCliCode']=result.returncode
 for i in range(10):
  c=catalog()
  if c not in proof['catalogs']:proof['catalogs'].append(c)
  save()
  if all(any(x.get('id')==j and s in x.get('models',[]) for x in c.get('inventory',[])) for j,s in zip(ids,selections)):break
  time.sleep(2)
 for row in proof['instances']:
  before=count()
  r=cli('thread','start','--provider',row['instanceId'],'--model',row['selection'],'--wait','--json',project,w.prompt)
  try:answer=json.loads(r.stdout)
  except ValueError:answer={}
  row.update(cliExit=r.returncode,safeError=safe(r.stderr+' '+str(answer.get('error',''))),status=answer.get('status'),runId=answer.get('runId'),threadId=answer.get('threadId'),exactReply=answer.get('reply')==w.response,observedPosts=count()-before)
  if count()>before:row['observedRecords']=[dict(x) for x in w.received[before:]]
  save()
 import uuid
 sys.path.insert(0,str(topic/'qualification/handoff2'))
 from office_mcp_scenario import administrative_token, change_grant
 def owner_rpc(tag,payload):
  q=json.dumps({'origin':origin,'bootstrap':secret,'tag':tag,'payload':payload})
  reply=subprocess.run([argv[0],str(topic/'qualification/handoff2/mcp_receiver_owner.mjs')],cwd=project,env=env,input=q,text=True,capture_output=True,check=True,timeout=26)
  result=json.loads(reply.stdout)
  if result.get('_tag')!='Success': raise RuntimeError('Owner RPC failed: '+str(safe(result)))
  return result['value']
 created=owner_rpc('sobol.officeCommand',{'operation':'organization.create','input':{'requestId':str(uuid.uuid4()),'expected':{'policyRevision':1},'args':{'name':'Dual native instances','initialState':'paused','advisorDefinitionRef':{'id':'dual-instance-test','digest':'sha256:'+digest(b'dual-instance')}}}})
 if not created.get('resultRef'):raise RuntimeError('org create '+str({k:created.get(k) for k in ('status','error')}))
 scope=created['resultRef']['scope']
 caps=owner_rpc('sobol.officeQuery',{'operation':'capabilities.get','input':{'scope':scope,'args':{},'readPoint':{'mode':'live'}}})['data']
 valid=[i['opaqueId'] for i in proof['instances']]
 crossed=['t3.'+digest(json.dumps([sid,selection],separators=(',',':')).encode()) for sid,selection in zip(ids,reversed(selections))]
 proof['office']={'organizationId':scope['organizationId'],'branchId':scope['branchId'],'policyRevision':caps['policyRevision'],'nativeAllowedMatches':[v for v in valid if v in caps['allowedModelIds']], 'crossedAllowed':[v for v in crossed if v in caps['allowedModelIds']]}
 save()
 if set(proof['office']['nativeAllowedMatches'])!=set(valid) or proof['office']['crossedAllowed']:raise RuntimeError('Native owner admitted a different catalog')
 issued=cli('auth','session','issue','--subject','mcp-client','--scope','orchestration:read','--scope','orchestration:operate','--json')
 sid=json.loads(issued.stdout)['sessionId'];opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));owner=administrative_token(origin,secret,opener)
 granted=change_grant(origin,owner,opener,sid,scope,caps['policyRevision'],'control.grant',['sobol:model:select:'+v for v in valid])
 proof['office']['grant']={'requestId':granted['requestId'],'policyRevision':granted['policyRevision'],'permissions':['sobol:model:select:'+v for v in valid]}
 try:
  change_grant(origin,owner,opener,sid,scope,granted['policyRevision'],'control.grant',['sobol:model:select:'+v for v in crossed])
 except urllib.error.HTTPError as exc:
  raw=exc.read()
  try: error=json.loads(raw)
  except ValueError:error={}
  proof['office']['crossedRefusal']={'status':exc.code,'code':error.get('error',error.get('code'))}
 else:raise RuntimeError('Crossed native instance/model unexpectedly granted')
 db=sqlite3.connect('file:'+str(home/'userdata/statev2.sqlite')+'?mode=ro',uri=True)
 for table in ('orchestration_v2_projection_provider_threads','orchestration_v2_projection_run_attempts','orchestration_v2_projection_runs','orchestration_v2_projection_provider_turns'):
  proof[table]={'rowCount':db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]}
  if table.endswith('provider_threads'):
   proof[table]['identities']=[dict(threadId=tid,providerInstanceId=json.loads(payload).get('providerInstanceId')) for tid,payload in db.execute('SELECT thread_id,payload_json FROM '+table)]
 db.close()
 if any(row['cliExit']!=0 or not row['exactReply'] or row['observedPosts']!=1 or row['status']!='completed' for row in proof['instances']):
  raise RuntimeError('A native T3 selection did not complete with exactly one physical POST')
 if {x['providerInstanceId'] for x in proof['orchestration_v2_projection_provider_threads']['identities']}!=set(ids):
  raise RuntimeError('Native T3 projection did not record both configured instances')
 if proof['office']['crossedRefusal']!={'status':409,'code':'MODEL_NOT_ALLOWED'} or count()!=2:
  raise RuntimeError('Native admission negative control differed')
 proof['postCount']=count();proof['catalogs'].append(catalog());save()
 print(json.dumps(proof))
