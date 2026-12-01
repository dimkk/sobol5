import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {execFileSync} from "node:child_process";
import {mkdtempSync, readFileSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join, resolve} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {fileURLToPath, pathToFileURL} from "node:url";

const SOURCE = "dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb";
const reducer = "product/apps/server/src/sobol/orgTime.ts";
const schema = "product/apps/server/src/sobol/orgSchema.ts";
const root = resolve(process.argv[2]);
const output = resolve(process.argv[3]);
const git = (...args) => execFileSync("git", ["-C", root, ...args], {encoding:"utf8"}).trim();
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
function canonical(value) {
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  if (value !== null && typeof value === "object")
    return "{" + Object.keys(value).sort().map(k => JSON.stringify(k) + ":" + canonical(value[k])).join(",") + "}";
  return JSON.stringify(value);
}
const hash = value => sha(canonical(value));
const plain = value => JSON.parse(JSON.stringify(value));
function check(label, actual, expected) {
  assert.deepEqual(plain(actual), plain(expected), label);
}
const src = p => pathToFileURL(join(root,p)).href;
const {historicalOrgGraph,orgProgram,orgTransaction,recordNativeExternalEffect,runOrg} = await import(src(reducer));
const {orgSchema} = await import(src(schema));
const code = fileURLToPath(import.meta.url);
const productTree = git("rev-parse", SOURCE + ":product");
assert.equal(git("rev-parse","HEAD:product"),productTree);
for (const path of [reducer,schema,"product/apps/server/src/sobol/officeHostGuard.ts"]) {
  assert.equal(git("hash-object",path),git("rev-parse", SOURCE+":"+path));
}
assert.equal(sha(readFileSync(join(root,reducer))),"feb52c6b9d2b75f88c0b8208ca667806c8969090cf3e4de63e8be197e0595d30");
const fixture = {branch:"unit",checkpointChild:"tail",recoveryChild:"recovered",namespace:"issued by stock init/fork",
  entities:[["root","organization",null],["team","matryoshka","root"],["job","order","team"]],
  initialTitle:"Draft",revisedTitle:"Reviewed",effectAction:"record synthetic observation",evidence:"bounded observation for the isolated unit fixture\n"};
const report = {format:"sobol.h2.org-transition-controls.v1",component:"UT-01",source:SOURCE,verifier:git("rev-parse","HEAD"),
  productTree,reducerSha256:sha(readFileSync(join(root,reducer))),schemaSha256:sha(readFileSync(join(root,schema))),
  observerSha256:sha(readFileSync(code)),node:process.version,nodeSha256:sha(readFileSync(process.execPath)),
  fixture,fixtureSha256:hash(fixture),cases:[],objects:{},status:"running"};
const retain = value => {
  const clean=plain(value), id=hash(clean);
  report.objects[id]=clean;
  return id;
};
const folder=mkdtempSync(join(tmpdir(),"sobol-org-transition-"));
const file=join(folder,"org.sqlite");
const db=new DatabaseSync(file);
db.exec("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON");
for(const stmt of orgSchema) db.exec(stmt);
const reader=new DatabaseSync(file,{readOnly:true});
reader.exec("PRAGMA query_only=ON");
const tables=["branches","events","versions","points","imports","approvals","receipts"];
function database() {
  return retain(Object.fromEntries(tables.map(t=>[t,reader.prepare("SELECT * FROM sobol_org_"+t+" ORDER BY rowid").all()])));
}
function drive(program,read=reader,transform,onWrite) {
  const writes=[];
  let step=program.next();
  while(!step.done){
    const {sql,params}=step.value;
    if(/^SELECT\b/i.test(sql.trim())){
      let rows=read.prepare(sql).all(...params);
      if(transform) rows=transform(sql,rows);
      step=program.next(rows);
    }else{
      assert.match(sql,/^INSERT INTO sobol_org_(versions|events|receipts)\b/);
      writes.push({table:/INSERT INTO sobol_org_(\w+)/.exec(sql)[1],params:plain(params)});
      onWrite?.(writes.at(-1));
      step=program.next([]);
    }
  }
  return {reply:step.value??null,writes};
}
const id=(ns,key)=>"s5."+Buffer.from(ns,"hex").toString("base64url")+"."+Buffer.from(key).toString("base64url");
const entity=(ns,key,kind,parent,extra={})=>({key,kind,parent,origin:id(ns,key),links:[],refs:[],...extra});
const sorted=list=>[...list].sort((a,b)=>a.key<b.key?-1:a.key>b.key?1:0);
function projection(branch,at,expected,paused=[]) {
  const actual=drive(historicalOrgGraph(branch,at)).reply;
  check("semantic entities",sorted(actual.nodes.values()),sorted(expected));
  check("effective fences",[...actual.fences.values()],paused);
  assert.equal(actual.at,at);
  return retain({branch,namespace:actual.namespace,at,entities:sorted(actual.nodes.values()),fences:[...actual.fences.values()]});
}
const command=(branch,key,kind,parent,expected,extra={})=>({op:"put",branch,request:"put-"+branch+"-"+key+"-"+expected,
  expected,entity:{key,kind,parent,...extra}});
function transition(label,cmd,entities,fences,expectedReply,expectedKinds){
  const before=database(), plan=drive(orgProgram(cmd));
  assert.equal(database(),before,"deciding a transition wrote to the database");
  check("exact transition reply",plan.reply,expectedReply);
  check("write set",plan.writes.map(w=>w.table),expectedKinds);
  const receipt=plan.writes.find(w=>w.table==="receipts");
  if(receipt) check("planned receipt",receipt.params,[cmd.request,hash(cmd),canonical(expectedReply)]);
  const event=plan.writes.find(w=>w.table==="events");
  if(event && expectedReply.key){
    const entry=entities.find(e=>e.key===expectedReply.key);
    const version=plan.writes.find(w=>w.table==="versions");
    if(version) check("new immutable version",version.params,[hash(entry),canonical(entry)]);
    else assert.equal(reader.prepare("SELECT body FROM sobol_org_versions WHERE digest=?").get(hash(entry)).body,canonical(entry));
    check("event-to-version binding",event.params,[cmd.branch,expectedReply.at,"put",entry.key,hash(entry)]);
  } else if(event){
    const f={root:cmd.root,scope:cmd.scope};
    check("fence event",plan.writes.find(w=>w.table==="events").params,[cmd.branch,expectedReply.at,cmd.op,hash(f),canonical(f)]);
  }
  check("ordinary committed reply",orgTransaction(db,cmd),expectedReply);
  const after=database(), point=projection(cmd.branch,expectedReply.at,entities,fences);
  if(!expectedKinds.length) assert.equal(before,after,"replay modified stored facts");
  report.cases.push({label,command:retain(cmd),before,plan:retain(plan),after,point});
  return expectedReply;
}
function rejected(label,cmd,reason) {
  const before=database(), seen=[], proposed=[];
  const refusal=()=>drive(orgProgram(cmd),reader,(sql,rows)=>{seen.push(sql);return rows;},item=>proposed.push(item));
  assert.throws(refusal,e=>e.message===reason);
  check("rejected command proposed writes",proposed,[]);
  assert.equal(database(),before);
  assert.throws(()=>orgTransaction(db,cmd),e=>e.message===reason);
  assert.equal(database(),before,"invalid transition changed immutable rows");
  report.cases.push({label,command:retain(cmd),pre:before,post:before,reason,reads:seen.length,proposedWrites:proposed.length});
}
const reply=(branch,ns,at,e)=>({branch,at,key:e.key,id:id(ns,e.key),digest:hash(e)});
const putKinds=["versions","events","receipts"];

try {
  const b=fixture.branch, child=fixture.checkpointChild, recovery=fixture.recoveryChild;
  const {namespace}=orgTransaction(db,{op:"init",branch:b});
  assert.match(namespace,/^[a-f0-9]{32}$/);
  const [org,team,job]=fixture.entities.map(([key,kind,parent])=>entity(namespace,key,kind,parent,key==="job"?{text:fixture.initialTitle}:{}));
  const graph=[org,team,job], edited={...job,text:fixture.revisedTitle}, afterEdit=[org,team,edited];
  const cold=projection(b,0,[]);
  for(let i=0;i<graph.length;i++){
    const e=graph[i], args=e.key==="job"?{text:fixture.initialTitle}:{};
    transition("create-"+e.key,command(b,e.key,e.kind,e.parent,i,args),graph.slice(0,i+1),[],reply(b,namespace,i+1,e),putKinds);
  }
  const cp=orgTransaction(db,{op:"checkpoint",request:"unit-checkpoint",branch:b});
  const snap={format:"sobol.org.snapshot.v1",source:b,sourceId:namespace,at:3,root:null,scope:"subtree",
              nativeCoverage:"unavailable",entities:sorted(graph)};
  assert.equal(cp.checkpoint,hash(snap));
  check("exported checkpoint",orgTransaction(db,{op:"export",checkpoint:cp.checkpoint}),{...snap,digest:hash(snap)});
  const fork=orgTransaction(db,{op:"fork",branch:child,request:"unit-fork",checkpoint:cp.checkpoint});
  assert.notEqual(fork.namespace,namespace);
  const liveEdit=command(b,"job","order","team",3,{text:fixture.revisedTitle});
  const liveReceipt=transition("edit-from-genesis",liveEdit,afterEdit,[],reply(b,namespace,4,edited),putKinds);
  transition("edit-from-checkpoint",command(child,"job","order","team",0,{text:fixture.revisedTitle}),
             afterEdit,[],reply(child,fork.namespace,1,edited),["events","receipts"]);
  const beforeReplay=database();
  projection(b,3,graph);const fixed=projection(b,4,afterEdit);projection(child,0,graph);const tail=projection(child,1,afterEdit);
  assert.equal(hash(report.objects[fixed].entities),hash(report.objects[tail].entities));
  assert.equal(database(),beforeReplay);
  report.cases.push({label:"genesis-checkpoint-tail",cold,checkpoint:retain({...snap,digest:cp.checkpoint}),fixed,tail});
  transition("exact-retry",liveEdit,afterEdit,[],liveReceipt,[]);
  rejected("same-request-other-command",{...liveEdit,entity:{...liveEdit.entity,text:"Other"}},"request id reused with different command");
  rejected("stale-revision",command(b,"other","order","team",1),"stale target revision");
  rejected("dangling-parent",command(b,"other","order","missing",4),"missing parent");
  rejected("cycle",command(b,"team","matryoshka","job",4),"cyclic hierarchy");
  rejected("immutable-kind",command(b,"job","knowledge","team",4),"origin kind is immutable");
  const fence={root:"team",scope:"subtree"};
  transition("pause",{op:"pause",branch:b,request:"pause-team",...fence},afterEdit,[fence],{branch:b,at:5,...fence,paused:true},["events","receipts"]);
  rejected("paused-write",command(b,"blocked","order","team",5),"scope paused");
  transition("resume",{op:"resume",branch:b,request:"resume-team",...fence},afterEdit,[],{branch:b,at:6,...fence,paused:false},["events","receipts"]);

  // This is the native history component for an already observed invocation. The fixture sends no external request.
  const sourceGraph=drive(historicalOrgGraph(b)).reply;
  const obs={format:"sobol.native-tool-effect.v1",operationId:"test-operation",actionDigest:"sha256:"+sha(fixture.effectAction),
    workOrderId:id(namespace,"job"),threadId:"test-thread",runId:"test-run",attemptId:"test-attempt",generation:1,
    providerThreadId:"test-provider",turnItemId:"test-item",nativeItemId:null};
  const key="n."+hash(["external",namespace,"job",obs.attemptId,obs.turnItemId]).slice(0,38);
  const effect=entity(namespace,key,"effect","job",{state:"unknown",text:canonical(obs)});
  const beforeEffect=database(), effectPlan=drive(recordNativeExternalEffect(sourceGraph,"job",obs));
  check("effect writes",effectPlan.writes.map(w=>w.params),[[hash(effect),canonical(effect)],[b,7,"put",key,hash(effect)]]);
  assert.equal(database(),beforeEffect);
  db.exec("BEGIN IMMEDIATE");
  try {runOrg(db,null,recordNativeExternalEffect(sourceGraph,"job",obs));db.exec("COMMIT");}
  catch(error){db.exec("ROLLBACK");throw error;}
  const withEffect=[...afterEdit,effect], effectPoint=projection(b,7,withEffect), originalEffect=database();
  const current=drive(historicalOrgGraph(b)).reply;
  check("late observation is inert",drive(recordNativeExternalEffect(current,"job",{...obs,nativeItemId:"late-item"})).writes,[]);
  assert.throws(()=>drive(recordNativeExternalEffect(current,"job",{...obs,operationId:"distinct"})),/conflicting native external effect/);
  assert.equal(database(),originalEffect);
  report.cases.push({label:"unknown-native-effect",before:beforeEffect,after:originalEffect,observation:retain(obs),
                     plan:retain(effectPlan),point:effectPoint,lateWrites:0,conflict:"conflicting native external effect"});

  const effectCp=orgTransaction(db,{op:"checkpoint",request:"effect-checkpoint",branch:b});
  const recoveryFork=orgTransaction(db,{op:"fork",branch:recovery,request:"effect-fork",checkpoint:effectCp.checkpoint});
  const open={...effect,state:"reconcile"}, recovered=[...afterEdit,open];
  const prePoint=projection(recovery,0,recovered);
  const oid=execFileSync("git",["hash-object","--stdin"],{input:fixture.evidence,encoding:"utf8"}).trim();
  const refs=[{kind:"evidence",oid}];
  const reconcile={op:"reconcile",branch:recovery,request:"closed-with-proof",expected:0,key,state:"settled",refs};
  rejected("reconcile-without-proof",{...reconcile,request:"empty-proof",refs:[]},"immutable reconciliation evidence required");
  const done={...open,state:"settled",refs}, settled=[...afterEdit,done], beforeResolution=database();
  const intended=drive(orgProgram(reconcile));
  check("reconciliation writes",intended.writes.map(w=>w.table),putKinds);
  // Interrupt after each actual DML at the caller's component boundary and run the stock transaction rollback.
  const prefixes=[];
  for(let cut=1;cut<=intended.writes.length;cut++){
    const marker=new Error("component-write-"+cut), seen=[];
    const sink={exec:s=>db.exec(s),prepare(statement){const real=db.prepare(statement);return {all(...args){
      const rows=real.all(...args);
      if(/^INSERT\b/i.test(statement.trim())){
        seen.push({table:/INSERT INTO sobol_org_(\w+)/.exec(statement)[1],params:plain(args)});
        if(seen.length===cut)throw marker;
      }
      return rows;
    }};}};
    assert.throws(()=>orgTransaction(sink,reconcile),e=>e===marker);
    check("actual partial prefix",seen,intended.writes.slice(0,cut));
    assert.equal(database(),beforeResolution);
    assert.equal(projection(recovery,0,recovered),prePoint);
    prefixes.push({afterWrite:cut,seen:retain(seen),post:beforeResolution,point:prePoint});
  }
  const resolved=transition("complete-effect-reconciliation",reconcile,settled,[],reply(recovery,recoveryFork.namespace,1,done),putKinds);
  const whole=database();
  transition("canonical-resolution-retry",reconcile,settled,[],resolved,[]);
  assert.equal(database(),whole);
  projection(b,7,withEffect);
  report.cases.push({label:"interrupted-reconciliation-prefixes",pre:beforeResolution,whole,
    prefixEvidence:prefixes,command:retain(reconcile),receipt:retain(resolved),effectBefore:retain(open),effectAfter:retain(done)});
  // A deliberately damaged input to the read-only fold must be rejected; no code or database row is altered.
  const beforeDamage=database();
  let changed=false;
  assert.throws(()=>drive(historicalOrgGraph(b,7),reader,(sql,rows)=>{
    if(sql.includes("ORDER BY e.rev")){assert.equal(rows.length,7);changed=true;return rows.map((r,i)=>i===1?{...r,rev:99}:r);}
    return rows;
  }),/event ordinal mismatch/);
  assert.equal(changed,true);assert.equal(database(),beforeDamage);
  report.cases.push({label:"damaged-history-refused",branch:b,cut:7,reason:"event ordinal mismatch",before:beforeDamage,after:beforeDamage});
  report.sequenceSha256=hash(report.cases.map(c=>[c.label,c.command??c.observation??null]));
  report.status="observed";
  console.log("Native component cases",report.cases.length,"interrupted write prefixes",prefixes.length);
} catch(error) {
  report.status="counterexample";report.error=String(error?.message??error).slice(0,2000);
  throw error;
} finally {
  reader.close();db.close();rmSync(folder,{recursive:true,force:true});
  writeFileSync(output,JSON.stringify(report)+"\n",{flag:"wx"});
  console.log("Raw SHA-256",sha(readFileSync(output)));
}
