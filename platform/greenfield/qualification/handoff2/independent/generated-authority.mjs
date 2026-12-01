import assert from "node:assert/strict";
import {createHash, randomUUID} from "node:crypto";
import {execFileSync} from "node:child_process";
import {mkdirSync, readFileSync, writeFileSync} from "node:fs";
import {resolve, join} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {pathToFileURL} from "node:url";

const [checkout, output, seedArg, sequenceArg] = process.argv.slice(2);
const root = resolve(checkout), reports = resolve(output);
const sobol = join(root, "product/apps/server/src/sobol");
const migrations = join(root, "product/apps/server/src/persistence/Migrations");
const fixture = join(root,"platform/greenfield/qualification/handoff2/fixtures/generated-campaign.v1.json");
const config = JSON.parse(readFileSync(fixture)).generator;
const hash = bytes => createHash("sha256").update(bytes).digest("hex");
const native = file => import(pathToFileURL(join(sobol,file+".ts")));
const {orgTransaction, runOrg, historicalOrgGraph} = await native("orgTime");
const {officeProgram} = await native("officeProgram");
const {sobolOperation}=await import(pathToFileURL(join(root,"product/packages/contracts/src/sobol-office/index.ts")));
const {openOfficeBudget, chargeOfficeAttempt} = await native("officeBudget");
const {delegationProgram, checkDelegatedOrder} = await native("delegation");
const {provisionDelegation} = await native("officeDelegation");
const {provisionProgram} = await native("officeProvision");
const {nativeSelectionId} = await native("nativeModelSelection");
const schema = [];
for (const [file, name] of [
  ["orgSchema","orgSchema"],["officeSchema","officeSchema"],["officeBranchSchema","officeBranchSchema"],
  ["officeNativeHistory","nativeHistorySchema"],["officeBudgetSchema","officeBudgetSchema"],["officeUsageSchema","officeUsageSchema"],
  ["officeActivationSchema","officeActivationSchema"],["delegation","delegationSchema"],["officeDelegationSchema","officeDelegationSchema"],
]) schema.push(...(await native(file))[name]);
function migrated(sqlFile, start) {
  const sql = [...readFileSync(join(migrations,sqlFile),"utf8").matchAll(/yield\* sql`([^`]+)`/g)].map(m=>m[1].trim());
  const found=sql.filter(s=>s.replace(/\s+/g," ").startsWith(start));
  assert.equal(found.length,1,start);
  return found[0];
}
const ddl = [
  migrated("031_AuthAuthorizationScopes.ts","CREATE TABLE auth_sessions ("),
  migrated("121_SobolBinding.ts","CREATE TABLE sobol_bindings ("),
  migrated("121_SobolBinding.ts","CREATE TABLE sobol_tool_reservations ("),
  migrated("122_SobolModelAttempts.ts","CREATE TABLE sobol_model_attempts ("),
  migrated("005_Projections.ts","CREATE TABLE IF NOT EXISTS projection_projects ("),
  migrated("016_CanonicalizeModelSelections.ts","ALTER TABLE projection_projects ADD COLUMN default_model_selection_json"),
  migrated("076_ProjectionProjectsPinArchive.ts","ALTER TABLE projection_projects ADD COLUMN archived_at"),
];
for(const name of ["threads","runs","run_attempts","provider_threads"]){
  ddl.push(migrated("055_OrchestrationV2.ts","CREATE TABLE orchestration_v2_projection_"+name+" ("));
}
const selection={instanceId:"property-local",model:"local-inert/property"};
const catalog=new Map([[nativeSelectionId(selection),selection]]);
const owner={channel:"office",sessionId:"owner"};
const asMoney=minorUnits=>({money:{currency:"XTS",minorUnits},tokens:null,wallTimeMs:null});
const key=id=>Buffer.from(id.split(".").at(-1),"base64url").toString();
const ref={id:"owner-record",digest:"sha256:"+"a".repeat(64)};
function schedule(seed,sequence) {
  let x=seed>>>0;
  function next(){x^=x<<13;x^=x>>>17;x^=x<<5;return x>>>0;}
  for(let i=0;i<sequence*config.maxCommands;i++)next();
  const pick=n=>next()%n;
  return {envelope:600+pick(201),allocated:150+pick(101),delegated:20+pick(51),fork:30+pick(51),
    spent:1+pick(15),actions:pick(2)?["read","produce"]:["read"],builder:pick(2),attemptUnits:1+pick(3)};
}
function run(seed,sequence,plan) {
  const db=new DatabaseSync(":memory:");
  const trace=[];
  const step=(label, data={})=>trace.push({label,...data});
  const observation=(label,actual,expected)=>{assert.deepEqual(actual,expected,label);step(label,{actual,expected});};
  try {
    db.exec("PRAGMA foreign_keys=ON");
    for(const sql of [...ddl,...schema])db.exec(sql);
    db.prepare("INSERT INTO auth_sessions(session_id,subject,scopes,method,issued_at,expires_at) VALUES(?,?,?,?,?,?)")
      .run("owner","desktop-bootstrap",'["access:write"]',"test-session","2026-01-01","2100-01-01");
    db.prepare("INSERT INTO projection_projects(project_id,title,workspace_root,scripts_json,created_at,updated_at,default_model_selection_json) VALUES(?,?,?,?,?,?,?)")
      .run("property","Generated project","/property","[]","2026-01-01","2026-01-01",JSON.stringify(selection));
    function tx(program) {
      db.exec("BEGIN IMMEDIATE");
      try {const result=runOrg(db,null,program);db.exec("COMMIT");return result;}
      catch(error){db.exec("ROLLBACK");throw error;}
    }
    const call=(op,input)=>tx(officeProgram(owner,op,input,catalog,new Set(),"/property"));
    const query=(scope,op,args={})=>call(op,{scope,readPoint:{mode:"live"},args});
    const cas=scope=>{
      const value=query(scope,"branches.list");
      const branch=value.data.items.find(x=>x.id===scope.branchId);
      return {branchRevision:value.readPoint.branchRevision,policyRevision:branch.policyRevision,activationGeneration:branch.activationGeneration};
    };
    const intent=(scope,args)=>({scope,requestId:randomUUID(),expected:cas(scope),args});
    const mutate=(scope,op,args)=>{const r=call(op,intent(scope,args));assert.equal(r.status,"succeeded",op+": "+JSON.stringify(r.error));return r;};
    const scope=call("organization.create",{requestId:randomUUID(),expected:{policyRevision:1},args:{name:"Authority property",initialState:"paused",advisorDefinitionRef:ref}}).resultRef.scope;
    const advisor=query(scope,"organization.get").data.advisorId;
    const workers=["Amber","Blue"].map(name=>mutate(scope,"structure.change",{action:"create_matryoshka",parentId:advisor,name,definitionRef:ref}).resultRef.id);
    const criteria={kind:"draft",draft:{items:[{id:"budget",description:"Inspect budget",verification:{kind:"artifact",instruction:"Compare receipts."},required:true}]}};
    const order=mutate(scope,"workOrder.create",{title:"Parent",description:"Delegate a generated fraction",criteria,assigneeId:advisor,priority:"normal",parentWorkOrderId:null}).resultRef.id;
    const criteriaRef=query(scope,"workOrders.list").data.items[0].criteriaRef;
    const parent={...scope,rootId:order}, within={...scope,rootId:workers[plan.builder]};
    const other={...scope,rootId:workers[1-plan.builder]};
    const opening = {op:"control.fund",scope,requestId:randomUUID(),expected:cas(scope),authorizationRef:ref,
      amount:asMoney(plan.envelope),tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:1}};
    const money = {invalidOpenings: [], cuts: {}};
    for (const invalid of [{currency:["XTS"],minorUnits:1},{currency:"XTS",minorUnits:0.5},
                           {currency:"XTS",minorUnits:-1},{currency:"XTS",minorUnits:Number.MAX_SAFE_INTEGER+1}]) {
      const amount = {...opening.amount, money:invalid};
      const code = refusal(() => tx(openOfficeBudget("owner", {...opening, amount})));
      const count = db.prepare("SELECT count(*) n FROM sobol_control_opening").get().n;
      money.invalidOpenings.push({amount:invalid,code,openings:count});
    }
    const budget=tx(openOfficeBudget("owner",opening));
    const checkpoint=mutate(scope,"checkpoint.create",{fromReadPoint:{mode:"at",branchId:scope.branchId,commitSeq:query(scope,"organization.get").readPoint.commitSeq},continuation:"portable",closureRequired:true,label:"Funded source"});
    const fork=mutate(scope,"branch.fork",{checkpointRef:{id:checkpoint.resultRef.id,digest:checkpoint.resultRef.digest},name:"Independent",initialState:"paused",continuation:"portable"}).resultRef.scope;
    const attempts=()=>db.prepare("SELECT COUNT(*) n FROM sobol_control_native_orders").get().n;
    const resume=()=>intent(fork,{reason:"Run with the fork's own authority."});
    observation("unfundedResume",[call("scope.resume",resume()).error.code,attempts()],["INSUFFICIENT_BUDGET",0]);
    function allocate(target,units,revision) {
      const req=intent(scope,{sourceScope:scope,sourceBudgetId:budget.budgetId,sourceBudgetRevision:revision,targetScope:target,targetExpected:cas(target),amount:asMoney(units)});
      const reply=call("budget.allocate",req);
      assert.equal(reply.status,"succeeded",JSON.stringify(reply.error));
      assert.deepEqual(call("budget.allocate",req),reply);
      return reply;
    }
    const openingWallets = () => [...tx(historicalOrgGraph(scope.branchId)).nodes.values()]
      .filter(node=>node.kind==="budget" && node.state==="funded").map(node=>JSON.parse(node.text).officeBudget);
    const walletsBefore = openingWallets();
    const foreign = {money:{currency:"EUR",minorUnits:plan.allocated},tokens:null,wallTimeMs:null};
    const wrong = call("budget.allocate",intent(scope,{sourceScope:scope, sourceBudgetId:budget.budgetId,
      sourceBudgetRevision:1,targetScope:parent,targetExpected:cas(parent),amount:foreign}));
    money.foreignAllocation = {amount:foreign, status:wrong.status,code:wrong.error?.code,
      before:walletsBefore.map(a=>[a.key,a.revision,a.limit]),after:openingWallets().map(a=>[a.key,a.revision,a.limit])};
    allocate(parent,plan.allocated,1);
    allocate(fork,plan.fork,2);
    const funded=call("scope.resume",resume());
    observation("fundedResume",[funded.status,funded.phase,attempts()],["accepted","preparing",1]);
    const childOrder=query(fork,"workOrders.list").data.items[0].id;
    assert.notEqual(childOrder,order);
    observation("freshForkAuthority",db.prepare("SELECT COUNT(*) n FROM sobol_delegation_grants WHERE work_order=?").get(childOrder).n,0);
    orgTransaction(db,{op:"resume",branch:scope.branchId,scope:"subtree",root:null,request:"activate-source",expected:cas(scope).branchRevision});
    tx(delegationProgram({op:"delegation.fund",branch:scope.branchId,request:"fund-native",expected:cas(scope).branchRevision,order:key(order),units:10,actions:["a".repeat(64)]}));
    tx(provisionDelegation("owner",{op:"control.delegationProfile",branchId:scope.branchId,requestId:randomUUID(),expectedPolicyRevision:cas(scope).policyRevision,parentWorkOrderId:order,attemptUnits:plan.attemptUnits,actionClasses:{read:[],produce:["a".repeat(64)]}}));
    const delegate=(target,actions,amount)=>intent(scope,{parentWorkOrderId:order,assigneeId:within.rootId,title:"Generated child",description:"Bounded assignment",criteriaRef,bounds:{targetScope:target,budget:asMoney(amount),allowedActionClasses:actions}});
    const denied=(label,req,reason)=>{const r=call("workOrder.delegate",req);observation(label,[r.status,r.error.code],["rejected",reason]);};
    denied("foreignScope",delegate(other,plan.actions,plan.delegated),"SCOPE_MISMATCH");
    denied("ungrantedAction",delegate(within,["request_review"],plan.delegated),"FORBIDDEN");
    denied("overdraft",delegate(within,plan.actions,plan.allocated+1),"INSUFFICIENT_BUDGET");
    const req=delegate(within,plan.actions,plan.delegated), result=call("workOrder.delegate",req);
    assert.equal(result.status,"succeeded",JSON.stringify(result.error));assert.deepEqual(call("workOrder.delegate",req),result);
    const child=result.resultRef.id;
    const grant=db.prepare("SELECT units,actions,parent_order FROM sobol_delegation_grants WHERE work_order=?").get(child);
    observation("grantedAttemptScope",[grant.units,JSON.parse(grant.actions),grant.parent_order===order],[plan.attemptUnits,plan.actions.includes("produce")?["a".repeat(64)]:[],true]);
    const graph=tx(historicalOrgGraph(scope.branchId));
    assert.equal(tx(checkDelegatedOrder(graph.branch,key(child),child)),true);
    // Fixture rows represent an already-running provider. The actual native caller
    // resolver joins its projected thread, run, attempt, provider and generation.
    db.prepare("INSERT INTO sobol_bindings VALUES(?,1,'cmd','binding-digest','t','r','a','engine','pt','session','worker','credential','criteria','artifact','fixture',3,'[]',NULL)").run(child);
    db.exec(`INSERT INTO orchestration_v2_projection_threads VALUES('t','property','Child','opencode','local','agent','pt','now','now',NULL,NULL,'{}');
      INSERT INTO orchestration_v2_projection_runs VALUES('r','t',1,'opencode','pt','running','now',NULL,'{"activeAttemptId":"a"}');
      INSERT INTO orchestration_v2_projection_run_attempts VALUES('a','t','r',1,'root','opencode','pt',NULL,'running','{}');
      INSERT INTO orchestration_v2_projection_provider_threads VALUES('pt','t',NULL,'opencode','ps','active',1,1,'now','{"providerInstanceId":"engine","nativeThreadRef":{"strength":"strong","nativeId":"session"}}');`);
    const selector={threadId:"t",providerInstanceId:"engine",providerSessionId:"ps"};
    const caller={channel:"mcp",...selector,nativeSessionId:"session",generation:1,workOrderId:child};
    const local={...scope,rootId:child}, readInput={scope:local,readPoint:{mode:"live"},args:{entityId:child}};
    const permission=sobolOperation("entity.get").neededPermission;
    const provision=(op,permissions)=>tx(provisionProgram("owner",{op,target:selector,requestId:randomUUID(),scope:local,
      expected:{policyRevision:cas(scope).policyRevision},permissions}));
    provision("control.grant",[permission]);
    const entity=tx(officeProgram(caller,"entity.get",readInput));
    observation("boundNativeRead",entity.data.entity.id===child,true);
    function refusal(operation) {
      try {operation();} catch(error) { return error.code; }
      throw new Error("expected authorization to refuse the operation");
    }
    const stale=refusal(()=>tx(officeProgram({...caller,generation:2},"entity.get",readInput)));
    const sibling=refusal(()=>tx(officeProgram(caller,"entity.get",{...readInput,scope:other,args:{entityId:other.rootId}})));
    const review=refusal(()=>provision("control.grant",["sobol:acceptance:request"]));
    provision("control.revoke",[permission]);
    const revoked=refusal(()=>tx(officeProgram(caller,"entity.get",readInput)));
    observation("effectiveAuthority",{stale,sibling,review,revoked},{stale:"BINDING_STALE",sibling:"FORBIDDEN",review:"FORBIDDEN",revoked:"FORBIDDEN"});
    provision("control.grant",[permission]);
    const wallet=g=>g.nodes.values().filter(n=>n.kind==="budget" && n.state==="funded").map(n=>JSON.parse(n.text).officeBudget).filter(a=>a.branch===g.branch);
    const snapshot=()=>[...wallet(tx(historicalOrgGraph(scope.branchId))),...wallet(tx(historicalOrgGraph(fork.branchId)))];
    const balance=(label,spent,held)=>{
      const rows=snapshot();
      assert.equal(rows.length,4);
      const sourceRows=rows.filter(a=>a.branch===scope.branchId);
      const branchWallet=rows.find(a=>a.branch===fork.branchId);
      const parentWallet=sourceRows.find(a=>a.subject===key(order)), childWallet=sourceRows.find(a=>a.subject===key(child));
      const rootWallet=sourceRows.find(a=>a!==parentWallet && a!==childWallet);
      const byOwner=[rootWallet,parentWallet,childWallet,branchWallet];
      money.cuts[label] = {
        wallets: byOwner.map(a=>({key:a.key,limit:a.limit,spent:a.spent,reserved:a.reserved})),
        charges: db.prepare("SELECT attempt,account,hold,settlement FROM sobol_control_charges ORDER BY attempt").all()
          .map(row=>({...row,hold:JSON.parse(row.hold),settlement:row.settlement===null ? null : JSON.parse(row.settlement)})),
      };
      const limits=byOwner.map(a=>a.limit.money.minorUnits);
      const expected=[plan.envelope-plan.allocated-plan.fork,plan.allocated-plan.delegated,plan.delegated,plan.fork];
      observation(label,{limits,spent:byOwner.map(a=>a.spent.money.minorUnits),held:byOwner.map(a=>a.reserved.money.minorUnits)},
        {limits:expected,spent:[0,0,spent,0],held:[0,0,held,0]});
    };
    balance("allocationConservation",0,0);
    tx(chargeOfficeAttempt(child,"generated-attempt","reserve"));
    balance("reservationConservation",0,plan.delegated);
    tx(chargeOfficeAttempt(child,"generated-attempt","settle",plan.spent,0));
    tx(chargeOfficeAttempt(child,"generated-attempt","settle",plan.spent,0));
    balance("settlementConservation",plan.spent,0);
    const before=tx(officeProgram(caller,"entity.get",readInput));
    tx(delegationProgram({op:"delegation.cancel",branch:scope.branchId,request:"cancel-parent",expected:cas(scope).branchRevision,order:key(order)}));
    const ledger=tx(checkDelegatedOrder(scope.branchId,key(child),child));
    const read=refusal(()=>tx(officeProgram(caller,"entity.get",readInput)));
    const regrant=refusal(()=>provision("control.grant",[permission]));
    observation("parentCancellation",{before:before.data.entity.id===child,ledger,read,regrant},
      {before:true,ledger:false,read:"BINDING_STALE",regrant:"BINDING_STALE"});
    return {seed,sequence,plan,trace,money};
  } catch(error) {
    writeFileSync(join(reports,"authority-counterexample.json"),JSON.stringify({seed,sequence,plan,trace,error:String(error),stack:error.stack},null,2)+"\n");throw error;
  } finally {db.close();}
}
mkdirSync(reports,{recursive:true});
const records=[];
for(const seed of config.seedSet){
  if(seedArg!==undefined && seed!==Number(seedArg))continue;
  for(let sequence=0;sequence<config.sequencesPerSeed;sequence++){
    if(sequenceArg!==undefined && sequence!==Number(sequenceArg))continue;
    records.push(run(seed,sequence,schedule(seed,sequence)));
  }
}
assert.ok(records.length);
const graph={format:"sobol.generated-authority.v1",criterion:"PROP-03",source:execFileSync("git",["-C",root,"rev-parse","HEAD"],{encoding:"utf8"}).trim(),fixtureSha256:hash(readFileSync(fixture)),harnessSha256:hash(readFileSync(new URL(import.meta.url))),records};
writeFileSync(join(reports,"authority.json"),JSON.stringify(graph,null,2)+"\n");
console.log(JSON.stringify({schedules:records.length,assertions:records.reduce((n,r)=>n+r.trace.length,0)}));
