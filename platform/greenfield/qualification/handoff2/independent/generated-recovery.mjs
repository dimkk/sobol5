import assert from "node:assert/strict";
import {spawn,execFileSync} from "node:child_process";
import {createHash} from "node:crypto";
import {mkdirSync,mkdtempSync,readFileSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join,resolve} from "node:path";
import {fileURLToPath,pathToFileURL} from "node:url";
import {DatabaseSync} from "node:sqlite";
const script=fileURLToPath(import.meta.url);
const [role,src,...args]=process.argv.slice(2);
const root=resolve(src), location=file=>pathToFileURL(join(root,"product/apps/server/src/sobol",file+".ts"));
const {orgTransaction,runOrg,orgAdmissionProgram}=await import(location("orgTime"));
const {officeProgram}=await import(location("officeProgram"));
const {ownerCutover}=await import(location("officeHostAuthority"));
const {openOfficeBudget}=await import(location("officeBudget"));
const {provisionProgram}=await import(location("officeProvision"));
const {planTransfer}=await import(location("officePortable"));
const {verifyTransfer}=await import(location("officePortableHost"));
const {officeClosurePlan,verifyOfficeRoots}=await import(location("officeBranches"));
const portable=join(root,"platform/greenfield/ops/organization/portable.py");
const owner={channel:"office",sessionId:"owner"}, peer={channel:"mcp",sessionId:"reader"};
const sha=bytes=>createHash("sha256").update(bytes).digest("hex");
function canonical(o){if(o===null||typeof o!=="object")return JSON.stringify(o);
  if(Array.isArray(o))return "["+o.map(canonical).join(",")+"]";
  return "{"+Object.keys(o).sort().map(k=>JSON.stringify(k)+":"+canonical(o[k])).join(",")+"}";}
const hash=o=>sha(canonical(o));
const txn=(db,gen)=>{
  db.exec("BEGIN IMMEDIATE");try{const ret=runOrg(db,null,gen);db.exec("COMMIT");return JSON.parse(JSON.stringify(ret));}
  catch(error){db.exec("ROLLBACK");throw error;}
};
function barrier(name){process.send({barrier:name});return new Promise(()=>{setInterval(()=>{},60000);});}
if(role==="writer"){
  const [path,recipePath,barrierName]=args;
  const recipe=JSON.parse(readFileSync(recipePath,"utf8")), db=new DatabaseSync(path);
  db.exec("PRAGMA foreign_keys=ON;BEGIN IMMEDIATE");
  if(barrierName==="before-write")await barrier(barrierName);
  const gen=recipe.surface==="owner"?ownerCutover("owner",recipe.raw):officeProgram(owner,recipe.operation,recipe.raw);
  let cursor=gen.next();
  while(!cursor.done){
    const {sql,params}=cursor.value;
    const rows=db.prepare(sql).all(...params);
    if(barrierName==="after-first-write" && recipe.afterPattern &&
       new RegExp(recipe.afterPattern,"i").test(sql))await barrier(barrierName);
    cursor=gen.next(rows);
  }
  if(barrierName==="before-commit")await barrier(barrierName);
  db.exec("COMMIT");
  if(barrierName==="after-commit-before-ack")await barrier(barrierName);
  throw Error("writer did not reach requested barrier");
}
assert.equal(role,"campaign");
const [receiptPath,seedText,sequenceText]=args, seed=Number(seedText);
const specPath=join(root,"platform/greenfield/qualification/handoff2/fixtures/generated-campaign.v1.json");
const spec=JSON.parse(readFileSync(specPath)).generator;
assert.ok(spec.seedSet.includes(seed));
mkdirSync(receiptPath,{recursive:true});
const temp=mkdtempSync(join(tmpdir(),"sobol-model-recovery-"));
const ddls=[];
for(const [name,key] of [["orgSchema","orgSchema"],["officeSchema","officeSchema"],["officeBranchSchema","officeBranchSchema"],
  ["officeNativeHistory","nativeHistorySchema"],["officeBudgetSchema","officeBudgetSchema"],["officeUsageSchema","officeUsageSchema"],
  ["officeRestoreSchema","officeRestoreSchema"],["officeHostSchema","officeHostSchema"]])ddls.push(...(await import(location(name)))[key]);
const git=(repository,...argv)=>execFileSync("git",["--git-dir",repository,...argv],{encoding:"utf8"});
function host(dir){
  mkdirSync(dir,{recursive:true,mode:0o700});const repo=join(dir,"assets.git"), store=join(dir,"manifests"), path=join(dir,"state.sqlite");
  mkdirSync(store,{mode:0o700});git(repo,"init","--bare","--quiet");
  const open=()=>{const x=new DatabaseSync(path);x.exec("PRAGMA foreign_keys=ON");return x;};
  let db=open();for(const ddl of ddls)db.exec(ddl);
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL),
      ('reader','mcp-client','["orchestration:read","orchestration:operate"]','2100-01-01',NULL)`);
  const env=()=>Object.assign(process.env,{SOBOL_OFFICE_PORTABLE:portable,SOBOL_OFFICE_MANIFEST_DIR:store,SOBOL_ORG_GIT_DIR:repo});
  async function call(op,input,caller=owner){
    env();let transfer,closure;
    if(op==="state.export"||op==="state.restore"){
      const plan=runOrg(db,null,planTransfer(caller,op,input));if(plan)transfer=await verifyTransfer(plan);
    }
    if(op==="checkpoint.create")closure=await verifyOfficeRoots(runOrg(db,null,officeClosurePlan(caller,op,input)));
    return txn(db,officeProgram(caller,op,input,new Map(),closure,transfer));
  }
  return {dir,repo,store,path,get db(){return db;},call,close(){db.close();},reopen(){db.close();db=open();},
    admin(raw){return txn(db,ownerCutover("owner",raw));}, native(op,branch,extra){return orgTransaction(db,{op,branch,...extra});},
    admission(id){return runOrg(db,null,orgAdmissionProgram(id));}};
}
async function killWriter(host,recipe,point){
  const path=join(host.dir,"command.json"); writeFileSync(path,JSON.stringify(recipe));
  const child=spawn(process.execPath,[script,"writer",root,host.path,path,point],{stdio:["ignore","ignore","pipe","ipc"]});
  let stderr="",reached=false;
  child.stderr.on("data",data=>stderr=(stderr+data).slice(-1600));
  const outcome=await new Promise((yes,no)=>{
    const timer=setTimeout(()=>{child.kill("SIGKILL");no(Error("writer barrier timeout "+point));},20000);
    child.on("error",err=>{clearTimeout(timer);no(err);});
    child.on("message",message=>{
      if(message.barrier===point){reached=true;child.kill("SIGKILL");}
    });
    child.on("exit",(code,signal)=>{clearTimeout(timer);yes({code,signal});});
  });
  assert.ok(reached,"missing "+point+": "+stderr);assert.equal(outcome.signal,"SIGKILL");
  host.reopen();
  return {point,signal:outcome.signal,committed:point==="after-commit-before-ack"};
}
const fresh=(h,scope)=>{
  const b=h.admin({op:"cutover.status",scope});
  return {branchRevision:b.branchRevision,policyRevision:b.policyRevision,activationGeneration:b.generation};
};
const live=(scope,args={})=>({scope,args,readPoint:{mode:"live"}});
const ok=r=>{assert.equal(r.status,"succeeded",JSON.stringify(r));return r;};
function beforeAndAfter(seed,seq){
  let state=seed>>>0;
  const next=()=>{state^=state<<13;state^=state>>>17;state^=state<<5;return state>>>0;};
  for(let n=0;n<seq*spec.maxCommands;n++)next();
  const barriers=["before-write","after-first-write","before-commit","after-commit-before-ack"];
  // Latin rotations assure participation even for short replay runs and each point for every command.
  return [0,1,2].map((n)=>barriers[(seq+n+(seed&3))%4]).concat([String(next())]);
}
async function execute(seq){
  const h=host(join(temp,"p"+seq)), t=host(join(temp,"r"+seq));let index=0;
  const uuid=()=>{const b=Buffer.from(sha([seed,seq,index++].join(":")),"hex").subarray(0,16);
    b[6]=(b[6]&15)|64;b[8]=(b[8]&63)|128;return b.toString("hex").replace(/^(........)(....)(....)(....)(............)$/,"$1-$2-$3-$4-$5");};
  const choices=beforeAndAfter(seed,seq), results=[];
  const model={drafts:[],sourcePhase:"local",receiverPhase:"restore-awaiting-cutover",deniedOnSource:false};
  try{
    const create=q=>q.call("organization.create",{requestId:uuid(),expected:{policyRevision:1},
      args:{name:"Recovery model",advisorDefinitionRef:{id:"advisor",digest:"sha256:"+sha("definition")},initialState:"paused"}}).then(ok);
    const a=await create(h),b=await create(t),scope=a.resultRef.scope,base=b.resultRef.scope;
    const pre=await h.call("organization.get",live(scope));
    const controlInput={scope,requestId:uuid(),expected:fresh(h,scope),args:{title:"work-"+choices[3],description:"retain immutable bytes",
      criteria:{kind:"draft",draft:{items:[{id:"fixed",description:"read exactly retained bytes",verification:{kind:"artifact",instruction:"use independent digest"},required:true}]}},
      assigneeId:null,priority:"normal",parentWorkOrderId:null}};
    const first=await killWriter(h,{surface:"office",operation:"workOrder.create",raw:controlInput,afterPattern:"INSERT INTO sobol_org_events"},choices[0]);
    results.push(first);
    if(first.committed)model.drafts.push(controlInput.args.title);
    const list=async host=>(await host.call("workOrders.list",live(scope))).data.items.map(x=>x.title);
    assert.deepEqual(await list(h),model.drafts);
    const retained=h.db.prepare("SELECT COUNT(*) n FROM sobol_control_commits WHERE request=?").get(controlInput.requestId).n;
    assert.equal(retained,first.committed?1:0);
    const order=ok(await h.call("workOrder.create",controlInput));
    if(!first.committed)model.drafts.push(controlInput.args.title);
    assert.deepEqual(await list(h),model.drafts);
    assert.deepEqual(await h.call("workOrder.create",controlInput,{channel:"mcp",sessionId:"owner"}),order);
    assert.equal(h.db.prepare("SELECT COUNT(*) n FROM sobol_control_commits WHERE request=?").get(controlInput.requestId).n,1);
    const collision=await h.call("workOrder.create",{...controlInput,args:{...controlInput.args,title:"other"}});
    assert.equal(collision.error.code,"IDEMPOTENCY_CONFLICT");
    assert.equal((await h.call("workOrder.create",{...controlInput,requestId:uuid()})).error.code,"STALE_REVISION");
    const oldRead={scope,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:pre.readPoint.commitSeq},args:{}};
    assert.equal(hash((await h.call("organization.get",oldRead)).data),hash(pre.data));
    const allocation=17+seq;
    const fund=txn(h.db,openOfficeBudget("owner",{op:"control.fund",scope,requestId:uuid(),expected:fresh(h,scope),
      authorizationRef:{id:"bound-input",digest:"sha256:"+sha("fund")},amount:{money:{currency:"XTS",minorUnits:allocation},tokens:allocation,wallTimeMs:null},
      tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:1}}));
    assert.ok(fund.budgetId);
    await assert.rejects(()=>h.call("organization.get",live(scope),peer));
    txn(h.db,provisionProgram("owner",{op:"control.grant",scope,requestId:uuid(),expected:{policyRevision:fresh(h,scope).policyRevision},
      target:{sessionId:"reader"},permissions:["sobol:read"]}));
    assert.equal(hash((await h.call("organization.get",live(scope),peer)).data),hash((await h.call("organization.get",live(scope))).data));
    // A real immutable Git object crosses the boundary; the receiver starts from a new store and DB.
    const bytes=Buffer.from("source "+seed+" schedule "+seq+"\n","utf8");
    const oid=execFileSync("git",["--git-dir",h.repo,"hash-object","-w","--stdin"],{input:bytes,encoding:"utf8"}).trim();
    let rev=fresh(h,scope).branchRevision;
    h.native("resume",scope.branchId,{request:uuid(),expected:rev++,scope:"subtree",root:null});
    h.native("put",scope.branchId,{request:uuid(),expected:rev++,entity:{key:"proof",kind:"artifact",parent:scope.organizationId,refs:[{kind:"blob",oid}]}});
    h.native("pause",scope.branchId,{request:uuid(),expected:rev,scope:"subtree",root:null});
    const snap=await h.call("organization.get",live(scope));
    const cp=ok(await h.call("checkpoint.create",{scope,expected:fresh(h,scope),requestId:uuid(),args:{
      fromReadPoint:{mode:"at",branchId:scope.branchId,commitSeq:snap.readPoint.commitSeq},label:"model cut",continuation:"portable",closureRequired:true}}));
    const sent=ok(await h.call("state.export",{scope,expected:fresh(h,scope),requestId:uuid(),args:{
      checkpointRef:{id:cp.resultRef.id,digest:cp.resultRef.digest},format:"sobol.portable.v1",includeAssetClosure:true}}));
    const manifestRef={id:sent.resultRef.id,digest:sent.resultRef.digest};
    const target=t.admin({op:"cutover.target",requestId:uuid()});
    const archive=join(h.store,manifestRef.id+".json");
    assert.equal("sha256:"+sha(readFileSync(archive)),manifestRef.digest);
    execFileSync("python3",["-I",portable,"receive",archive,manifestRef.digest.slice(7),t.repo,t.store,JSON.stringify(base)],{stdio:"pipe"});
    const restore={scope:base,expected:fresh(t,base),requestId:uuid(),args:{manifestRef,expectedManifestDigest:manifestRef.digest,name:"Receiver",initialState:"paused"}};
    const recovered=ok(await t.call("state.restore",restore)),dest=recovered.resultRef.scope;
    t.reopen();assert.deepEqual(await t.call("state.restore",restore),recovered);
    const targetView=await t.call("organization.get",live(dest));
    const sourceFacts=snap.data.entities, targetFacts=targetView.data.entities;
    assert.deepEqual(targetFacts.map(e=>e.originId).sort(),sourceFacts.map(e=>e.originId).sort());
    const byOrigin=new Map(targetFacts.map(e=>[e.originId,e]));
    const sourceById=new Map(sourceFacts.map(e=>[e.id,e]));
    for(const entity of sourceFacts){
      const copy=byOrigin.get(entity.originId);
      assert.notEqual(copy.id,entity.id);
      assert.equal(copy.parentId,entity.parentId===null?null:byOrigin.get(sourceById.get(entity.parentId).originId).id);
    }
    assert.equal(t.admin({op:"cutover.status",scope:dest}).phase,model.receiverPhase);
    assert.deepEqual(execFileSync("git",["--git-dir",t.repo,"cat-file","blob",oid]),bytes);
    const targetJob=byOrigin.get(order.resultRef.id).id;
    assert.equal(t.admission(targetJob).reason,"restore-not-activated");
    await assert.rejects(()=>t.call("organization.get",live(dest),peer));
    const funds=(await t.call("resources.get",live(dest))).data.groups;
    assert.equal(funds.reduce((n,g)=>n+(g.limit.money?.minorUnits??0),0),0);
    const retire={op:"cutover.retire",scope,expected:fresh(h,scope),target,manifestDigest:manifestRef.digest};
    const second=await killWriter(h,{surface:"owner",raw:retire,afterPattern:"INSERT INTO sobol_host_retirements"},choices[1]);
    results.push(second);model.sourcePhase=second.committed?"source-retired":"local";
    assert.equal(h.admin({op:"cutover.status",scope}).phase,model.sourcePhase);
    if(second.committed){
      await assert.rejects(()=>h.call("organization.get",live(scope),peer));
      assert.equal(h.admission(order.resultRef.id).reason,"source-retired");
    }
    const seal=h.admin(retire);model.sourcePhase="source-retired";
    assert.deepEqual(h.admin(retire),seal);
    assert.equal(h.admin({op:"cutover.status",scope}).phase,model.sourcePhase);
    assert.equal(h.admission(order.resultRef.id).reason,"source-retired");
    const activate={op:"cutover.activate",scope:dest,expected:fresh(t,dest),seal:seal.seal,expectedSealDigest:seal.sealDigest};
    const third=await killWriter(t,{surface:"owner",raw:activate,afterPattern:"INSERT INTO sobol_host_activations"},choices[2]);
    results.push(third);model.receiverPhase=third.committed?"receiver-authorized":"restore-awaiting-cutover";
    assert.equal(t.admin({op:"cutover.status",scope:dest}).phase,model.receiverPhase);
    assert.equal(t.admission(targetJob).reason,third.committed?"paused":"restore-not-activated");
    const activated=t.admin(activate);assert.deepEqual(t.admin(activate),activated);
    t.reopen();h.reopen();model.receiverPhase="receiver-authorized";
    assert.equal(t.admin({op:"cutover.status",scope:dest}).phase,model.receiverPhase);
    assert.equal(h.admin({op:"cutover.status",scope}).phase,"source-retired");
    assert.equal(h.admission(order.resultRef.id).allowed,false);
    assert.equal(t.admission(targetJob).reason,"paused");assert.equal(t.admission(order.resultRef.id).allowed,false);
    assert.equal(t.db.prepare("SELECT COUNT(*) n FROM sobol_control_grants WHERE branch=?").get(dest.branchId).n,0);
    await assert.rejects(()=>h.call("organization.get",live(scope),peer));
    await assert.rejects(()=>t.call("organization.get",live(dest),peer));
    await assert.rejects(()=>h.call("workOrder.create",controlInput),/source-retired/);
    assert.equal(h.db.prepare("SELECT COUNT(*) n FROM sobol_control_commits WHERE request=?").get(controlInput.requestId).n,1);
    return {sequence:seq,seed,barriers:results,sourceAuthority:h.admin({op:"cutover.status",scope}).authority,
      receiverAuthority:t.admin({op:"cutover.status",scope:dest}).authority,initialCut:pre.readPoint,sourceCut:snap.readPoint,
      sourceBudget:allocation,receiverInitialFunded:0,onceWorkReceiptHash:hash(order),nodeCount:targetFacts.length,
      gitObject:oid,objectSha256:sha(bytes),manifestSha256:manifestRef.digest,retirementSeal:seal.sealDigest,activatedGeneration:activated.generation};
  }catch(error){writeFileSync(join(receiptPath,"failure-"+seed+".json"),JSON.stringify({seed,sequence:seq,choices,results,model,message:error.message,stack:error.stack},null,2));throw error;}
  finally{h.close();t.close();}
}
try{
  const records=[];
  for(let seq=0;seq<spec.sequencesPerSeed;seq++)if(sequenceText===undefined||seq===Number(sequenceText))records.push(await execute(seq));
  assert.ok(records.length);
  const pins=Object.fromEntries(["orgTime","officeProgram","officePortable","officeHostAuthority","officeBudget"].map(n=>[n,sha(readFileSync(location(n)))]));
  writeFileSync(join(receiptPath,"recovery-model-"+seed+".json"),JSON.stringify({sourceSha:execFileSync("git",["-C",root,"rev-parse","HEAD"],{encoding:"utf8"}).trim(),sourceHashes:pins,
    specSha256:sha(readFileSync(specPath)),harnessSha256:sha(readFileSync(script)),scope:"native SQLite, production writer generators, verified Git bundle, distinct file stores on one runner; no installed UI/provider",seed,
    invariants:["INV-01","INV-03","INV-04","INV-05","INV-06","INV-07","INV-09"],records},null,2)+"\n");
  console.log("Seed "+seed+": "+records.length+" legal histories, "+records.reduce((n,s)=>n+s.barriers.length,0)+" witnessed OS SIGKILL and reopen boundaries");
}finally{rmSync(temp,{recursive:true,force:true});}
