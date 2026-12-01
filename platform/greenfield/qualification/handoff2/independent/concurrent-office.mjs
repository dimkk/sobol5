import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {createHash, randomUUID} from "node:crypto";
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join,resolve} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {fileURLToPath, pathToFileURL} from "node:url";
import {Worker, isMainThread, parentPort, workerData} from "node:worker_threads";

const checkout=fileURLToPath(new URL("../../../../../",import.meta.url));
const native=name=>import(pathToFileURL(join(checkout,"product/apps/server/src/sobol",name+".ts")));
const {runOrg,historicalOrgGraph,instanceId}=await native("orgTime");
const {identify}=await native("officeAuthority");
const {officeProgram}=await native("officeProgram");
const {openOfficeBudget}=await native("officeBudget");
const {provisionProgram}=await native("officeProvision");
const {readOfficeFrame,observeOfficeFrames}=await native("officeStream");
const {notifyOfficeCommit}=await native("officeSignal");

const owner={channel:"office",sessionId:"owner"};
const observer={channel:"mcp",sessionId:"observer"};
const ref={id:"concurrency-fixture",digest:"sha256:"+"6".repeat(64)};
const amount=n=>({money:{currency:"XTS",minorUnits:n},tokens:null,wallTimeMs:null});
const bounded=15000;

function database(file) {
  const db=new DatabaseSync(file);
  db.exec("PRAGMA busy_timeout=12000; PRAGMA foreign_keys=ON");
  return db;
}
function transact(db,program) {
  db.exec("BEGIN");
  try {
    const value=runOrg(db,null,program);
    db.exec("COMMIT");
    return value;
  } catch(error) {db.exec("ROLLBACK");throw error;}
}
function program(task) {
  if(task.op==="control.revoke")return provisionProgram("owner",task.input);
  return officeProgram(task.caller,task.op,task.input);
}

if(!isMainThread){
  const db=database(workerData.file);
  parentPort.on("message",task=>{
    if(task==="close"){db.close();parentPort.close();return;}
    const state=new Int32Array(task.state);
    const tick=()=>Atomics.add(state,0,1)+1;
    function boundary(stage,extra={}){
      parentPort.postMessage({stage,tick:tick(),...extra});
    }
    function waitFor(n){
      while(Atomics.load(state,task.slot)<n){
        const actual=Atomics.load(state,task.slot);
        if(actual>=n)break;
        assert.notEqual(Atomics.wait(state,task.slot,actual,bounded),"timed-out","worker barrier "+n);
      }
    }
    try {
      boundary("invoke");
      const actor=transact(db,identify(task.caller));
      boundary("authenticated",{principal:actor.principal});
      waitFor(1);
      boundary("writer");
      db.exec("BEGIN");
      let reply;
      try {
        reply=runOrg(db,null,program(task));
        boundary("staged");
        waitFor(2);
        db.exec("COMMIT");
      } catch(error) {
        db.exec("ROLLBACK");
        if(!error.code)throw error;
        boundary("refused",{error:error.code});return;
      }
      boundary("committed");
      waitFor(3);
      boundary("reply",{reply});
    } catch(error){parentPort.postMessage({stage:"error",message:error.stack});}
  });
}

export class Lane{
  constructor(file){
    this.worker=new Worker(new URL(import.meta.url),{workerData:{file}});
    this.history=[];this.queue=[];this.wake=null;this.fatal=null;
    this.worker.on("message",event=>{
      this.history.push(event);
      this.queue.push(event);this.wake?.();this.wake=null;
    });
    this.worker.on("error",err=>{this.fatal=err;this.wake?.();});
  }
  start(task,state,slot){
    this.slot=slot;this.state=state;this.history=[];this.queue=[];
    this.worker.postMessage({...task,state:state.buffer,slot});
  }
  allow(n){Atomics.store(this.state,this.slot,n);Atomics.notify(this.state,this.slot);}
  async until(stage){
    for(;;){
      if(this.fatal)throw this.fatal;
      if(this.queue.length){
        const e=this.queue.shift();
        if(e.stage==="error")throw new Error(e.message);
        if(e.stage===stage)return e;
        if(e.stage==="refused"||e.stage==="reply")throw new Error("Unexpected "+e.stage+" awaiting "+stage+" "+JSON.stringify(e));
        continue;
      }
      await new Promise((resolve,reject)=>{
        const timer=setTimeout(()=>reject(new Error("Unreached "+stage)),bounded);
        this.wake=()=>{clearTimeout(timer);resolve();};
      });
    }
  }
}

async function initialize(db){
  db.exec("PRAGMA journal_mode=WAL");
  const migration=readFileSync(join(checkout,"product/apps/server/src/persistence/Migrations/031_AuthAuthorizationScopes.ts"),"utf8");
  const auth=[...migration.matchAll(/yield\* sql`([^`]+)`/g)].map(m=>m[1].trim()).find(s=>s.startsWith("CREATE TABLE auth_sessions ("));
  assert.ok(auth);db.exec(auth);
  for(const [file,symbol] of [["orgSchema","orgSchema"],["officeSchema","officeSchema"],["officeBranchSchema","officeBranchSchema"],["officeNativeHistory","nativeHistorySchema"],["officeBudgetSchema","officeBudgetSchema"],["officeUsageSchema","officeUsageSchema"],["officeActivationSchema","officeActivationSchema"]]){
    for(const sql of (await native(file))[symbol])db.exec(sql);
  }
  for(const [id,subject,scopes] of [["owner","desktop-bootstrap",["access:write"]],["observer","bound-human",["orchestration:operate"]]]){
    db.prepare("INSERT INTO auth_sessions(session_id,subject,scopes,method,issued_at,expires_at) VALUES(?,?,?,?,?,?)").run(id,subject,JSON.stringify(scopes),"test-session","2026-01-01","2100-01-01");
  }
}

const criteria={kind:"draft",draft:{items:[{id:"bounds",description:"Observe boundaries",verification:{kind:"test",instruction:"Check stored observations."},required:true}]}};
const order=title=>({title,description:"Concurrent transaction",criteria,assigneeId:null,priority:"normal",parentWorkOrderId:null});
const query=(db,scope,op,args={})=>transact(db,officeProgram(owner,op,{scope,readPoint:{mode:"live"},args}));
function cas(db,scope){
  const {readPoint,data}=query(db,scope,"branches.list");
  const b=data.items.find(x=>x.id===scope.branchId);
  return {branchRevision:readPoint.branchRevision,policyRevision:b.policyRevision,activationGeneration:b.activationGeneration};
}
function command(db,scope,op,args,caller=owner){
  return {op,caller,input:{scope,requestId:randomUUID(),expected:cas(db,scope),args}};
}
function invoke(db,task){return transact(db,program(task));}
function snapshot(db,scope){
  const page=query(db,scope,"workOrders.list");
  return {graph:graph(db,scope),rev:page.readPoint.branchRevision,cut:page.readPoint.commitSeq,orders:page.data.items.map(x=>[x.id,x.title]).sort(),
    wallet:query(db,scope,"resources.get").data};
}
function graph(db,scope){
  const g=transact(db,historicalOrgGraph(scope.branchId));
  const nodes=[...g.nodes.values()].sort((a,b)=>a.key.localeCompare(b.key));
  const hash=createHash("sha256").update(JSON.stringify(nodes)).digest("hex");
  const wallets=[];
  for(const node of nodes){
    if(node.kind!=="budget"||node.state!=="funded"||!node.text)continue;
    const account=JSON.parse(node.text).officeBudget;
    if(account?.branch===scope.branchId)wallets.push({id:instanceId(g.namespace,node.key),subject:account.subject,
      revision:account.revision,limit:account.limit,spent:account.spent,reserved:account.reserved});
  }
  return {hash,rev:g.at,wallets,entries:nodes.filter(n=>n.kind==="order"||n.kind==="criteria").map(n=>({
    id:instanceId(g.namespace,n.key),kind:n.kind,parent:n.parent?instanceId(g.namespace,n.parent):null
  }))};
}
function ledger(db,ids){
  return ids.flatMap(id=>db.prepare("SELECT request,operation_id,seq,receipt FROM sobol_control_commits WHERE request=? ORDER BY seq").all(id))
    .map(r=>({request:r.request,operation:r.operation_id,seq:r.seq,receipt:JSON.parse(r.receipt)}));
}
function grant(db,scope,op){
  return {op,caller:owner,input:{op,requestId:randomUUID(),expected:{policyRevision:cas(db,scope).policyRevision},scope,target:{sessionId:"observer"},permissions:["sobol:work:write"]}};
}
function seeded(seed,sequence){
  let s=seed>>>0;
  const next=()=>{s^=s<<13;s^=s>>>17;s^=s<<5;return s>>>0;};
  for(let i=0;i<sequence*40;i++)next();
  return {winner:next()%2,funding:45+next()%45,streamFirst:next()%2===0};
}

async function history(db,lanes,seed,sequence){
  const plan=seeded(seed,sequence);
  const family=["cas","retry","fork","budget","revoke"][sequence%5];
  const root=invoke(db,{op:"organization.create",caller:owner,input:{requestId:randomUUID(),expected:{policyRevision:db.prepare("SELECT policy FROM sobol_control_authority").get().policy},args:{name:"WAL "+seed+" "+sequence,initialState:"paused",advisorDefinitionRef:ref}}}).resultRef.scope;
  let child;
  let tasks;
  const create=(scope,title,caller)=>command(db,scope,"workOrder.create",order(title),caller);
  if(family==="cas")tasks=[create(root,"Amber"),create(root,"Blue")];
  if(family==="retry"){
    const req=create(root,"Retried");tasks=[req,{...req,caller:{...owner,channel:"mcp"}}];
  }
  if(family==="fork"||family==="budget"){
    if(family==="budget")transact(db,openOfficeBudget("owner",{op:"control.fund",scope:root,requestId:randomUUID(),expected:cas(db,root),authorizationRef:{...ref,id:"fund."+root.branchId},amount:amount(100),tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:1}}));
    const scope=root;
    const cut=query(db,root,"organization.get").readPoint;
    const point=invoke(db,command(db,scope,"checkpoint.create",{fromReadPoint:{mode:"at",branchId:scope.branchId,commitSeq:cut.commitSeq},continuation:"portable",closureRequired:true,label:"Fixed source"}));
    const fork=invoke(db,command(db,scope,"branch.fork",{checkpointRef:{id:point.resultRef.id,digest:point.resultRef.digest},name:"Fork",initialState:"paused",continuation:"portable"}));
    child=fork.resultRef.scope;
    if(family==="fork")tasks=[create(root,"Source only"),create(child,"Child only")];
    else{
      const accounts=db.prepare("SELECT receipt FROM sobol_control_opening WHERE branch=?").get(root.branchId);
      const budget=JSON.parse(accounts.receipt).budgetId;
      tasks=[plan.funding,100-plan.funding].map(n=>command(db,root,"budget.allocate",{sourceScope:root,sourceBudgetId:budget,sourceBudgetRevision:1,targetScope:child,targetExpected:cas(db,child),amount:amount(n)}));
    }
  }
  if(family==="revoke"){
    const g=grant(db,root,"control.grant");
    transact(db,provisionProgram("owner",g.input));
    tasks=[grant(db,root,"control.revoke"),create(root,"Scoped only",observer)];
  }
  const scopes=child?[root,child]:[root];
  const ids=[...new Set(tasks.map(x=>x.input.requestId))];
  const before=scopes.map(s=>snapshot(db,s));
  const state=new Int32Array(new SharedArrayBuffer(12));
  const tick=()=>Atomics.add(state,0,1)+1;
  const winner=plan.winner,loser=1-winner,first=lanes[winner],second=lanes[loser];
  tasks.forEach((task,i)=>lanes[i].start(task,state,i+1));
  await Promise.all(lanes.map(l=>l.until("authenticated")));
  first.allow(1);await first.until("staged");
  second.allow(1);await second.until("writer");
  // No query that can publish pending native changes may enter a writer while
  // the first transaction is stopped. This independent WAL reader only reads.
  const during={tick:tick(),graphs:scopes.map(s=>graph(db,s)),receipts:ledger(db,ids)};
  first.allow(2);await first.until("committed");

  const streamInput={scope:root,afterCommitSeq:before[0].cut};
  let highWaterStarted,permitHighWater;
  const registered=new Promise(done=>{highWaterStarted=done;});
  const capture=new Promise(done=>{permitHighWater=done;});
  let reads=0;
  const frames=observeOfficeFrames(streamInput,async(input,start,cursor)=>{
    if(++reads===1){highWaterStarted();await capture;}
    return transact(db,readOfficeFrame(owner,input,start,cursor));
  });
  const initial=frames.next();
  await registered;
  const registration=tick();
  // For denied requests the native writer rolls back before a staged receipt.
  const denied=family==="revoke"&&winner===0;
  await second.until(denied?"refused":"staged");
  const visible={tick:tick(),graphs:scopes.map(s=>graph(db,s)),receipts:ledger(db,ids)};
  if(plan.streamFirst){permitHighWater();} // capture the first durable prefix
  let firstFrame;
  if(plan.streamFirst)firstFrame=(await initial).value;
  if(!denied){
    second.allow(2);await second.until("committed");notifyOfficeCommit();
    second.allow(3);await second.until("reply");
  }
  if(!plan.streamFirst){permitHighWater();firstFrame=(await initial).value;}
  first.allow(3);await first.until("reply");
  const replies=lanes.map(l=>l.history.at(-1));
  const after=scopes.map(s=>snapshot(db,s));
  const framesSeen=[firstFrame];
  if(firstFrame.deliveredThroughCommitSeq<after[0].cut){
    const next=await frames.next();assert.ok(next.value);framesSeen.push(next.value);
  }
  await frames.return();
  const tail=framesSeen.at(-1);
  if(tail.kind==="resnapshot_required"){
    const current=query(db,root,"workOrders.list"),last=framesSeen.at(-2);
    assert.equal(tail.reason,"policy_changed");
    const recovery=observeOfficeFrames({scope:root,afterCommitSeq:last.deliveredThroughCommitSeq},
      async(selector,start,cursor)=>transact(db,readOfficeFrame(owner,selector,start,cursor)));
    const fresh=(await recovery.next()).value;
    assert.equal(fresh.deliveredThroughCommitSeq,current.readPoint.commitSeq);
    framesSeen.push(fresh);await recovery.return();
  }
  return {seed,sequence,family,plan,scopes,before,during,visible,after,tasks,replies,ledger:ledger(db,ids),
    trace:lanes.map(l=>l.history.map(({stage,tick,principal,error})=>({stage,tick,principal,error}))),
    stream:{registration,frames:framesSeen.map(f=>({kind:f.kind,through:f.deliveredThroughCommitSeq,reason:f.reason,head:f.headCommitSeq,events:f.events?.map(e=>({seq:e.commitSeq,id:e.id,transaction:e.transactionId,index:e.transactionIndex,count:e.transactionCount,branch:e.branchId,request:e.causationRequestId,kind:e.type}))}))}};
}

export async function boundaryFixture(file) {
  const db = database(file);
  await initialize(db);
  const created = invoke(db, {op:"organization.create", caller:owner, input:{
    requestId:randomUUID(), expected:{policyRevision:db.prepare("SELECT policy FROM sobol_control_authority").get().policy},
    args:{name:"Office transaction boundaries", initialState:"paused", advisorDefinitionRef:ref},
  }});
  const scope = created.resultRef.scope;
  const work = invoke(db, command(db, scope, "workOrder.create", order("Boundary observation")));
  return {db, scope, workOrderId:work.resultRef.id, expected:()=>cas(db,scope),
    snapshot:()=>query(db,scope,"workOrders.list")};
}

async function main(){
  const [out,seedArg,seqArg]=process.argv.slice(2);assert.ok(out,"pass evidence directory");
  mkdirSync(out,{recursive:true});
  const fixture=join(checkout,"platform/greenfield/qualification/handoff2/fixtures/generated-campaign.v1.json");
  const config=JSON.parse(readFileSync(fixture)).generator;
  const temp=mkdtempSync(join(tmpdir(),"sobol-model02-")),file=join(temp,"histories.sqlite");
  const db=database(file),lanes=[];
  const git=(...args)=>execFileSync("git",["-C",checkout,...args],{encoding:"utf8"}).trim();
  const sha=v=>createHash("sha256").update(v).digest("hex");
  const journal={format:"sobol.model02.concurrent-office.v1",source:git("rev-parse","HEAD"),productTree:git("rev-parse","HEAD:product"),
    test:sha(readFileSync(fileURLToPath(import.meta.url))),fixture:sha(readFileSync(fixture)),runtime:sha(readFileSync(process.execPath)),
    clock:"shared atomic counter and bounded monotonic worker waits",sqlite:"disk WAL, independent worker connections",started:new Date().toISOString(),records:[]};
  try{
    await initialize(db);
    lanes.push(new Lane(file),new Lane(file));
    for(const seed of config.seedSet)for(let sequence=0;sequence<config.sequencesPerSeed;sequence++){
      if((seedArg&&Number(seedArg)!==seed)||(seqArg!==undefined&&Number(seqArg)!==sequence))continue;
      try{journal.records.push(await history(db,lanes,seed,sequence));}
      catch(error){
        writeFileSync(join(out,"counterexample.json"),JSON.stringify({seed,sequence,source:journal.source,error:error.stack,workers:lanes.map(x=>x.history)},null,2)+"\n");
        throw error;
      }
    }
    writeFileSync(join(out,"concurrent-office.json"),JSON.stringify(journal)+"\n");
    console.log(journal.records.length+" WAL histories, "+journal.source);
  }finally{
    await Promise.all(lanes.map(l=>l.worker.terminate()));db.close();rmSync(temp,{recursive:true,force:true});
  }
}

if(isMainThread && process.argv[1] && pathToFileURL(resolve(process.argv[1])).href===import.meta.url)await main();
