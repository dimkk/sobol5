import { revokeDelegation } from "./officeOwnerRevocation.ts";
import { advisorExamGrant, localFileActions } from "./officeAdvisorExam.ts";
import { provisionDelegation } from "./officeDelegation.ts";
import {officeAccounts as localAccounts} from "./officeBudget.ts";
import { delegationProgram, delegationSchema } from "./delegation.ts";
import { grantLocalProducer, localProducerWorkspace } from "./officeOwnerAllowance.ts";
import { officeDelegationSchema } from "./officeDelegationSchema.ts";
import { goalInput } from "./officeGoalInput.ts";
import { parseStageInput, commitStageInput } from "./officeInputProgram.ts";
import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { createHash, randomUUID } from "node:crypto";
import { orgSchema } from "./orgSchema.ts";
import { officeSchema } from "./officeSchema.ts";
import { officeBranchSchema } from "./officeBranchSchema.ts";
import { officeActivationSchema } from "./officeActivationSchema.ts";
import { officeBudgetSchema } from "./officeBudgetSchema.ts";
import { nativeHistorySchema } from "./officeNativeHistory.ts";
import { officeUsageSchema } from "./officeUsageSchema.ts";
import { instanceId, runOrg, historicalOrgGraph, officeEntityModel, orgProgram, saveOfficeConfiguration, type OrgQuery, type OrgRow } from "./orgTime.ts";
import { officeProgram } from "./officeProgram.ts";
import { configureOfficeProfile, ownerProfileAction, profileIntent } from "./officeProfile.ts";
import { ServerProvider } from "@t3tools/contracts";
import * as Schema from "effect/Schema";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import { firstFunding, ownerList, ownerOverview } from "./officeOwnerView.ts";
import { correctionAdvice, diagnose, feedbackRules } from "./officeFeedback.ts";
import type { Scope, Receipt } from "@t3tools/contracts/sobol-office";

const owner={channel:"office" as const,sessionId:"owner"};
const expected=(branchRevision:number)=>({policyRevision:1,branchRevision,activationGeneration:0});
function world(){
  const db=new DatabaseSync(":memory:");
  for(const sql of [...orgSchema,...officeSchema,...officeBranchSchema,...nativeHistorySchema,
    ...officeBudgetSchema,...officeActivationSchema,...officeDelegationSchema,...officeUsageSchema])db.exec(sql);
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL),
      ('paired','paired-client','["access:write","orchestration:operate"]','2100-01-01',NULL)`);
  function run<T>(p:Generator<OrgQuery,T,OrgRow[]>) {
    db.exec("BEGIN");
    try{const out=runOrg(db,null,p);db.exec("COMMIT");return out;}
    catch(e){db.exec("ROLLBACK");throw e;}
  }
  const directory=run(ownerList("owner",{}));
  const created=run(officeProgram(owner,"organization.create",{requestId:randomUUID(),expected:{policyRevision:1},
    args:{name:"Research",initialState:"paused",advisorDefinitionRef:directory.advisorDefinitionRef}})) as Receipt;
  const scope=created.resultRef!.scope;
  const overview=(target:Scope=scope)=>run(ownerOverview("owner",{scope:target},[],Date.now()));
  return {db,run,scope,overview};
}

test("owner discovery, non-monetary opening balance and retries share the native wallet",()=>{
  const {db,run,scope,overview}=world();
  try{
    assert.equal(run(ownerList("owner",{})).branches[0]?.branchId,scope.branchId);
    assert.throws(()=>run(ownerList("paired",{})),/owner/);
    assert.throws(()=>run(ownerOverview("paired",{scope},[],0)),/owner/);
    assert.throws(()=>overview({...scope,branchId:randomUUID()}),/unavailable/);
    assert.throws(()=>overview({...scope,rootId:"outside",extent:"self"}),/entire/);
    assert.equal(overview().canFund,true);
    const command={scope,expected:expected(3),requestId:randomUUID(),amount:{tokens:2000,wallTimeMs:6000,money:null},
      tariff:{inputTokenMinorUnits:0,outputTokenMinorUnits:0}};
    assert.throws(()=>run(firstFunding("paired",command)),/owner/);
    assert.throws(()=>run(firstFunding("owner",{...command,amount:{...command.amount,money:{currency:"USD",minorUnits:1}}})),/non-monetary/);
    const result=run(firstFunding("owner",command));
    assert.deepEqual(run(firstFunding("owner",command)),result);
    assert.throws(()=>run(firstFunding("owner",{...command,amount:{...command.amount,tokens:3000}})),/already used/);
    const read=overview();
    assert.equal(read.canFund,false);
    assert.equal(read.accounts.length,1);
    assert.equal(read.accounts[0]?.revision,1);
    assert.deepEqual(read.accounts[0]?.limit,command.amount);
    assert.equal(read.windows[0]?.requests,null);
    run(officeProgram(owner,"organization.create",{requestId:randomUUID(),expected:{policyRevision:1},
      args:{name:"Other",initialState:"paused",advisorDefinitionRef:run(ownerList("owner",{})).advisorDefinitionRef}}));
    const next=overview();
    assert.ok(next.commitSeq>read.commitSeq);
    assert.deepEqual(next.accounts,read.accounts);
    assert.equal(db.prepare("SELECT count(*) n FROM sobol_control_charges").get()?.n,0);
  }finally{db.close();}
});

test("explicit local XTS estimates bind two exact rates and never create a spendable external wallet",()=>{
  const {db,run,scope,overview}=world();
  try{
    const amount={tokens:2000,wallTimeMs:6000,money:{currency:"XTS",minorUnits:7000}};
    const command={scope,expected:expected(3),requestId:randomUUID(),amount,
      tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:2}};
    assert.throws(()=>run(firstFunding("paired",command)),/owner/);
    for(const cost of [0,-1,0.5,Number.MAX_SAFE_INTEGER,"1"])
      assert.throws(()=>run(firstFunding("owner",{...command,tariff:{...command.tariff,inputTokenMinorUnits:cost}})),/non-monetary/);
    for(const money of [null,{currency:"USD",minorUnits:1},{currency:"XTS",minorUnits:0}])
      assert.throws(()=>run(firstFunding("owner",{...command,amount:{...amount,money}})));
    assert.equal(overview().canFund,true);
    const saved=run(firstFunding("owner",command));
    assert.deepEqual(run(firstFunding("owner",command)),saved);
    assert.throws(()=>run(firstFunding("owner",{...command,tariff:{...command.tariff,outputTokenMinorUnits:1}})),/already used/);
    assert.deepEqual(overview().accounts[0]?.limit,amount);
    const [account]=localAccounts(run(historicalOrgGraph(scope.branchId)));
    assert.equal(account?.loopbackOnly,true);
    assert.equal(account?.inputRate,1);
    assert.equal(account?.outputRate,2);
    assert.equal(db.prepare("SELECT count(*) n FROM sobol_control_charges").get()?.n,0);
  }finally{db.close();}
});

test("a paused house covers its own members, but self and sibling fences do not",()=>{
  const {db,run,scope}=world();
  try{
    const graph=()=>run(historicalOrgGraph(scope.branchId));
    const root=[...graph().nodes.values()].find(e=>e.kind==="organization")!.key;
    const command=(op:string,fields:object)=>run(orgProgram({op,branch:scope.branchId,expected:graph().at,request:randomUUID(),...fields}));
    command("resume",{root:null,scope:"subtree"});
    command("put",{entity:{key:"house",parent:root,kind:"organization"}});
    command("put",{entity:{key:"worker",parent:"house",kind:"matryoshka"}});
    command("put",{entity:{key:"sibling",parent:root,kind:"matryoshka"}});
    const selection={instanceId:"sobol-hermes",model:"local"};
    const modelId=nativeSelectionId(selection),catalog=new Map([[modelId,selection]]);
    const apply=(member:string)=>{
      const g=graph();
      return run(configureOfficeProfile({owner:true,write:true,epoch:0,principal:"installation-owner"},
        {creator:"installation-owner"},{...scope,rootId:instanceId(g.namespace,member)},g,
        {targetBranchId:scope.branchId,modelId},catalog));
    };
    command("pause",{root:"worker",scope:"self"});
    assert.throws(()=>apply("worker"),/Pause the member/);
    command("resume",{root:"worker",scope:"self"});
    command("pause",{root:"house",scope:"subtree"});
    assert.throws(()=>apply("sibling"),/Pause the member/);
    assert.equal(apply("worker").phase,"paused");
    assert.equal(officeEntityModel(graph(),"worker"),modelId);
    assert.equal(officeEntityModel(graph(),"sibling"),undefined);
  }finally{db.close();}
});

test("profile change binds one paused member, retains earlier reads and rejects unsettled reservations",()=>{
  const {db,run,scope,overview}=world();
  try{
    const graph=()=>run(historicalOrgGraph(scope.branchId));
    const first=graph();
    const key=[...first.nodes.values()].find(e=>e.kind==="matryoshka")!.key;
    const entityId=instanceId(first.namespace,key);
    const a={instanceId:"sobol-hermes",model:"local"};
    const b={instanceId:"opencode",model:"local"};
    const catalog=new Map([[nativeSelectionId(a),a],[nativeSelectionId(b),b]]);
    const request=(rev:number,modelId:string)=>profileIntent({scope,expected:expected(rev),requestId:randomUUID(),args:{entityId,modelId}});
    const submit=(input:ReturnType<typeof request>,sessionId="owner")=>run(officeProgram(
      {...owner,sessionId},"branch.configure",input,catalog,new Set(),undefined,{ownerProfile:true})) as Receipt;
    const input=request(3,nativeSelectionId(a));
    assert.throws(()=>submit(input,"paired"),/Permission|owner/);
    const receipt=submit(input);
    assert.equal(receipt.status,"succeeded");
    assert.deepEqual(submit(input),receipt);
    assert.equal(officeEntityModel(first,key),undefined);
    assert.equal(officeEntityModel(graph(),key),nativeSelectionId(a));
    const fake={entityId,modelId:nativeSelectionId(a),strategyRef:{id:"adopt",digest:"sha256:"+"f".repeat(64)}};
    const procedure=(args:object)=>profileIntent({scope,expected:expected(4),requestId:randomUUID(),args});
    assert.throws(()=>procedure({...fake,grade:"PASS"}));
    assert.throws(()=>procedure({...fake,strategyRef:{...fake.strategyRef,text:"untrusted"}}));
    assert.equal(submit(procedure(fake)).error?.code,"EVIDENCE_INVALID");
    assert.equal(submit(procedure({...fake,strategyRef:{...fake.strategyRef,id:"revert"}})).error?.code,"EVIDENCE_INVALID");
    assert.equal(submit(procedure({...fake,modelId:nativeSelectionId(b)})).error?.code,"INVALID_ARGUMENT");
    assert.equal(graph().at,4);
    assert.equal(submit(request(3,nativeSelectionId(b))).error?.code,"STALE_REVISION");
    db.prepare("INSERT INTO sobol_control_charges VALUES('unknown',?,'a','{}',0,NULL)").run(scope.branchId);
    assert.equal(submit(request(4,nativeSelectionId(b))).error?.code,"EXTERNAL_EFFECT_UNRESOLVED");
    db.exec("UPDATE sobol_control_charges SET settlement='[0,0]' WHERE attempt='unknown'");
    assert.equal(submit(request(4,nativeSelectionId(b))).status,"succeeded");
    assert.equal(officeEntityModel(graph(),key),nativeSelectionId(b));
    assert.equal(officeEntityModel(run(historicalOrgGraph(scope.branchId,4)),key),nativeSelectionId(a));
    assert.equal(overview().trace.length,0);
    assert.equal(graph().namespace,first.namespace);
    assert.equal(graph().fences.size,1);
  }finally{db.close();}
});

test("owner automatic mode replaces only an exact paused pin and has its own replay identity",()=>{
  const {db,run,scope}=world();
  try{
    const graph=()=>run(historicalOrgGraph(scope.branchId));
    const worker=[...graph().nodes.values()].find(e=>e.kind==="matryoshka")!;
    const entityId=instanceId(graph().namespace,worker.key);
    const a={instanceId:"opencode",model:"first"},b={...a,model:"second"};
    const modelId=nativeSelectionId(a),alt=nativeSelectionId(b);
    const catalog=new Map([[modelId,a],[alt,b]]);
    const provider=Schema.decodeUnknownSync(ServerProvider)({
      instanceId:a.instanceId,driver:"opencode",models:[a,b].map(x=>({slug:x.model,name:x.model,isCustom:false,capabilities:null})),
      version:null,enabled:true,installed:true,status:"ready",auth:{status:"authenticated",type:"api"},
      checkedAt:new Date().toISOString(),
    });
    const view=()=>run(ownerOverview("owner",{scope},[provider],Date.now()));
    const input=(extra:object={})=>({scope,requestId:randomUUID(),expected:expected(graph().at),args:{entityId,modelId,...extra}});
    const submit=(raw:unknown,sessionId="owner")=>{
      const {intent,automatic}=ownerProfileAction(raw);
      return run(officeProgram({...owner,sessionId},"branch.configure",intent,catalog,new Set(),undefined,
        {ownerProfile:true,automatic})) as Receipt;
    };
    for(const automatic of [null,false,"true",1])assert.throws(()=>ownerProfileAction(input({automatic})));
    assert.throws(()=>ownerProfileAction(input({automatic:true,strategyRef:{id:"adopt",digest:"sha256:"+"a".repeat(64)}})));
    assert.throws(()=>ownerProfileAction(input({automatic:true,grade:"PASS"})));
    assert.equal(submit(input({automatic:true})).error?.code,"MODEL_NOT_ALLOWED");
    const manual=submit(input());
    assert.equal(manual.status,"succeeded");
    assert.deepEqual(view().automaticEligible,[entityId]);
    assert.deepEqual(view().automaticMembers,[]);
    assert.equal(submit(input({automatic:true,modelId:alt})).error?.code,"MODEL_NOT_ALLOWED");
    const automatic=input({automatic:true});
    assert.throws(()=>submit(automatic,"paired"),/Permission|owner/);
    db.prepare("INSERT INTO sobol_control_charges VALUES('unknown',?,'a','{}',0,NULL)").run(scope.branchId);
    assert.deepEqual(view().automaticEligible,[]);
    assert.equal(submit(input({automatic:true})).error?.code,"EXTERNAL_EFFECT_UNRESOLVED");
    db.exec("UPDATE sobol_control_charges SET settlement='[0,0]' WHERE attempt='unknown'");
    const action=submit(automatic);
    assert.equal(action.status,"succeeded");
    assert.deepEqual(submit(automatic),action);
    assert.equal(submit({...automatic,args:{entityId,modelId}}).error?.code,"IDEMPOTENCY_CONFLICT");
    assert.equal(officeEntityModel(graph(),worker.key),undefined);
    assert.equal(officeEntityModel(run(historicalOrgGraph(scope.branchId,manual.branchRevision)),worker.key),modelId);
    assert.deepEqual(view().automaticMembers,[entityId]);
    assert.deepEqual(view().automaticEligible,[]);
    assert.equal(submit(input({modelId:alt})).status,"succeeded");
    assert.equal(officeEntityModel(graph(),worker.key),alt);
    assert.deepEqual(view().automaticMembers,[]);
    assert.deepEqual(view().automaticEligible,[entityId]);
    run(saveOfficeConfiguration(graph(),modelId));
    assert.deepEqual(view().automaticEligible,[]);
    assert.equal(submit(input({automatic:true,modelId:alt})).error?.code,"MODEL_NOT_ALLOWED");
    assert.equal(officeEntityModel(graph(),worker.key),alt);
  }finally{db.close();}
});

test("feedback separates observation from one bounded signed correction",()=>{
  assert.equal(Object.keys(feedbackRules).length,17);
  assert.deepEqual(diagnose("order",{ended:true,accepted:true},"ACTIVE",false),[]);
  assert.deepEqual(diagnose("order",{repeated:true},"OFF",false),[]);
  assert.equal(diagnose("order",{repeated:true},"ACTIVE",true)[0]?.status,"held");
  assert.equal(diagnose("order",{denied:true},"FLAG_ONLY",false)[0]?.status,"flagged");
  assert.equal(correctionAdvice("FLAG_ONLY",0),undefined);
  assert.equal(correctionAdvice("ACTIVE",1),undefined);
  assert.match(correctionAdvice("ACTIVE",0)!,/signed review/);
});

test("owner can freeze exact criteria and inspect a retained non-executable review input",()=>{
  const {db,run,scope,overview}=world();
  try{
    const graph=run(historicalOrgGraph(scope.branchId));
    const key=[...graph.nodes.values()].find(e=>e.kind==="matryoshka")!.key;
    const goal=run(officeProgram(owner,"workOrder.create",{scope,expected:expected(3),requestId:randomUUID(),
      args:{title:"Сводка",description:"Два раздела",assigneeId:instanceId(graph.namespace,key),
        priority:"normal",parentWorkOrderId:null,criteria:{kind:"draft",draft:{items:[
          {id:"ok",description:"Проверяемые ссылки",required:true,verification:{kind:"domain",instruction:"Сверить с реестром"}}
        ]}}}})) as Receipt;
    assert.equal(goal.status,"succeeded");
    const workOrderId=goal.resultRef!.id;
    const raw={scope,expected:expected(5),requestId:randomUUID(),workOrderId};
    assert.throws(()=>run(goalInput("paired",raw)),/owner/);
    assert.throws(()=>run(goalInput("owner",{...raw,files:[]})),/retained/);
    assert.throws(()=>run(goalInput("owner",{...raw,workOrderId:"outside"})),/original/);
    assert.equal(overview().briefs?.[0]?.criteria[0]?.verification,"Сверить с реестром");
    const parsed=parseStageInput(run(goalInput("owner",raw)));
    assert.equal(parsed.purpose,undefined);
    assert.equal(parsed.files.length,1);
    const file=parsed.files[0]!;
    assert.equal(file.executable,false);
    assert.equal(file.bytes.toString(),"# Сводка\n\nДва раздела\n\n## 1. Проверяемые ссылки\n\nСверить с реестром\n");
    const snapshot={tree:"c".repeat(40),results:[{name:"goal.md",oid:"b".repeat(40)}]};
    const commit=()=>run(commitStageInput("owner",parsed,snapshot));
    const receipt=commit();
    assert.deepEqual(commit(),receipt);
    assert.deepEqual(overview().inputs,[{workOrderId,path:"goal.md",digest:file.digest,managed:false}]);
    const retry=parseStageInput(run(goalInput("owner",{...raw,requestId:randomUUID()})));
    assert.throws(()=>run(commitStageInput("owner",retry,snapshot)),/changed/);
    const change=(patch:Record<string,unknown>)=>run(officeProgram(owner,"workOrder.update",{
      scope,requestId:randomUUID(),expected:expected(run(historicalOrgGraph(scope.branchId)).at),
      args:{workOrderId,...patch}})) as Receipt;
    for(const patch of [{title:"Другое задание"},{description:"Один раздел"},
      {criteria:{kind:"draft",draft:{items:[{id:"changed",description:"Достаточно одной ссылки",
        required:true,verification:{kind:"domain",instruction:"Пересчитать"}}]}}}]){
      assert.equal(change(patch).error?.code,"CRITERIA_CHANGED");
    }
    assert.equal(change({priority:"high"}).status,"succeeded");
    const plan=run(officeProgram(owner,"plan.set",{scope,requestId:randomUUID(),
      expected:expected(run(historicalOrgGraph(scope.branchId)).at),
      args:{workOrderId,basedOnPlanVersion:null,steps:[{id:"check",text:"Собрать ссылки",verify:"Сверить с реестром"}]}})) as Receipt;
    assert.equal(plan.status,"succeeded");
    assert.equal(overview().briefs?.[0]?.description,"Два раздела");
    assert.equal(overview().inputs?.[0]?.digest,file.digest);
    db.exec("CREATE TABLE sobol_model_attempts(work_order_id TEXT,attempt_id TEXT PRIMARY KEY,state TEXT,generation INTEGER);CREATE TABLE sobol_tool_reservations(work_order_id TEXT,invocation_id TEXT PRIMARY KEY,action_digest TEXT,generation INTEGER)");
    for(const stmt of delegationSchema)db.exec(stmt);
    const at=()=>expected(run(historicalOrgGraph(scope.branchId)).at);
    const payload={scope,expected:at(),requestId:randomUUID(),workOrderId,units:24,childUnits:12};
    assert.throws(()=>run(grantLocalProducer("paired",payload)),/owner/);
    assert.throws(()=>run(grantLocalProducer("owner",{...payload,actions:[]})),/finite/);
    assert.throws(()=>run(grantLocalProducer("owner",{...payload,childUnits:24})),/finite/);
    assert.throws(()=>run(grantLocalProducer("owner",payload)),/budget/);
    const amount={tokens:12000,wallTimeMs:60000,money:null};
    const funding=run(firstFunding("owner",{scope,expected:at(),requestId:randomUUID(),amount,
      tariff:{inputTokenMinorUnits:0,outputTokenMinorUnits:0}})) as {budgetId:string;budgetRevision:number};
    const allocation=run(officeProgram(owner,"budget.allocate",{scope,expected:at(),requestId:randomUUID(),args:{
      sourceScope:scope,sourceBudgetId:funding.budgetId,sourceBudgetRevision:funding.budgetRevision,
      targetScope:{...scope,rootId:workOrderId},targetExpected:at(),amount}})) as Receipt;
    assert.equal(allocation.status,"succeeded");
    assert.throws(()=>run(grantLocalProducer("owner",payload)),/Refresh/);
    const request={...payload,expected:at()};
    const grant=run(grantLocalProducer("owner",request));
    assert.deepEqual(run(grantLocalProducer("owner",request)),grant);
    assert.deepEqual(overview().allowances,[grant]);
    assert.throws(()=>run(grantLocalProducer("owner",{...request,childUnits:11})),/already used/);
    const row=db.prepare("SELECT actions FROM sobol_delegation_grants WHERE work_order=?").get(workOrderId);
    assert.deepEqual(JSON.parse(String(row?.actions)),[
      "12cf988c7815ab1b3c3ea6d90bee34217a1f1be5fd8d5c81e14a4dbe747b349e",
      "2c1bf319a84f29cbdda73f552803732c23561768fe4427d68e59fd6d3d1c339c",
      "96fd379d13cc56dd47aa49e2bf42f4ac8591c3f59ae52b05baa3b73077d5a7ab"
    ]);
    const thread=randomUUID(),store="/installation/state/assets.git";
    const pathDigest=createHash("sha256").update("/installation/state/work-orders/"+thread).digest("hex");
    const files=(id:string)=>run(localProducerWorkspace(id,thread,store));
    assert.equal(files(workOrderId),undefined);
    const child=randomUUID();
    db.prepare(`INSERT INTO sobol_delegation_grants(work_order,parent_order,units,actions,lineage,state)
      VALUES(?,?,12,?,'[]','active')`).run(child,workOrderId,String(row?.actions));
    db.prepare("INSERT INTO sobol_control_delegate_bounds VALUES(?,?,?,?,?)")
      .run(child,workOrderId,JSON.stringify(scope),'["read","produce"]',funding.budgetId);
    assert.deepEqual(files(child),{thread,pathDigest,read:true});
    assert.equal(run(localProducerWorkspace(child,thread,"relative")),undefined);
    assert.equal(run(localProducerWorkspace(child,"../bad",store)),undefined);
    db.prepare("UPDATE sobol_delegation_grants SET state='closed' WHERE work_order=?").run(child);
    assert.equal(files(child),undefined);
    const cancel={scope,workOrderId,expected:at(),requestId:randomUUID()};
    const result=run(revokeDelegation("owner",cancel));
    assert.deepEqual(result,{requestId:cancel.requestId,commitSeq:overview().commitSeq,workOrderId,state:"closed",closedCount:1});
    assert.deepEqual(overview().allowances,[]);
    assert.equal(overview().delegations?.[0]?.state,"closed");
    assert.throws(()=>run(grantLocalProducer("owner",request)),/unavailable/);
    assert.throws(()=>run(grantLocalProducer("owner",{...request,requestId:randomUUID(),expected:at()})),/pinned/);
    assert.deepEqual(run(revokeDelegation("owner",cancel)),result);


  }finally{db.close();}
});

test("advisor exam requires the original assigned goal, a finite direct allowance and no delegation",()=>{
  const {db,run,scope,overview}=world();
  try{
    db.exec("CREATE TABLE sobol_model_attempts(work_order_id TEXT,attempt_id TEXT PRIMARY KEY,state TEXT,generation INTEGER);CREATE TABLE sobol_tool_reservations(work_order_id TEXT,invocation_id TEXT PRIMARY KEY,action_digest TEXT,generation INTEGER)");
    for(const stmt of delegationSchema)db.exec(stmt);
    const graph=()=>run(historicalOrgGraph(scope.branchId));
    const at=()=>expected(graph().at);
    const root=graph();
    const advisor=instanceId(root.namespace,[...root.nodes.values()].find(e=>e.kind==="matryoshka")!.key);
    const order=(assigneeId:string|null)=>(run(officeProgram(owner,"workOrder.create",{scope,expected:at(),requestId:randomUUID(),
      args:{title:"Priorities",description:"Reconcile two deadlines",assigneeId,priority:"normal",parentWorkOrderId:null,
        criteria:{kind:"draft",draft:{items:[{id:"capacity",description:"Stay within available time",required:true,
          verification:{kind:"domain",instruction:"Check both commitments."}}]}}}})) as Receipt).resultRef!.id;
    const unassigned=order(null),workOrderId=order(advisor),other=order(advisor);
    const advisorExam={units:6,expiresAt:Math.floor(Date.now()/1000)+3600};
    const command=(work=workOrderId)=>({scope,expected:at(),requestId:randomUUID(),workOrderId:work,advisorExam});
    const snapshot={tree:"d".repeat(40),results:[{name:"goal.md",oid:"e".repeat(40)}]};
    const stage=(raw:unknown)=>run(commitStageInput("owner",parseStageInput(raw),snapshot));
    const input=()=>run(goalInput("owner",command()));
    assert.throws(()=>run(goalInput("paired",command())),/owner/);
    for(const invalid of [null,{}, {...advisorExam,units:0},{...advisorExam,expiresAt:1.5},{...advisorExam,actions:[]}])
      assert.throws(()=>run(goalInput("owner",{...command(),advisorExam:invalid})),/finite/);
    assert.throws(()=>stage(run(goalInput("owner",command(unassigned)))),/root advisor/);
    assert.throws(()=>stage(input()),/local budget/);
    assert.throws(()=>stage({...input(),files:[{path:"goal.md",contentBase64:"YQ==",executable:false}]}),/original/);
    assert.throws(()=>stage({...input(),files:[{path:"goal.md",contentBase64:"YQ==",executable:true}]}),/non-executable/);
    const amount={tokens:12000,wallTimeMs:60000,money:null};
    const funding=run(firstFunding("owner",{scope,expected:at(),requestId:randomUUID(),amount,
      tariff:{inputTokenMinorUnits:0,outputTokenMinorUnits:0}})) as {budgetId:string;budgetRevision:number};
    const allocation=run(officeProgram(owner,"budget.allocate",{scope,expected:at(),requestId:randomUUID(),args:{
      sourceScope:scope,sourceBudgetId:funding.budgetId,sourceBudgetRevision:funding.budgetRevision,
      targetScope:{...scope,rootId:workOrderId},targetExpected:at(),amount}})) as Receipt;
    assert.equal(allocation.status,"succeeded");
    assert.throws(()=>stage({...input(),advisorExam:{...advisorExam,expiresAt:1}}),/future expiry/);
    assert.equal(db.prepare("SELECT COUNT(*) n FROM sobol_delegation_grants").get()?.n,0);
    assert.deepEqual(overview().advisorExamEligible,[workOrderId]);
    const raw=input(),receipt=stage(raw);
    assert.deepEqual(overview().advisorExamEligible,[]);
    assert.deepEqual(stage(raw),receipt);
    assert.throws(()=>stage({...raw,advisorExam:{...advisorExam,units:7}}),/another digest/);
    assert.deepEqual(overview().inputs?.[0]?.advisorExam,{...advisorExam,state:"active"});
    assert.equal(overview().inputs?.[0]?.managed,true);
    assert.deepEqual(overview().allowances,[]);
    const key=[...graph().nodes.values()].find(e=>instanceId(root.namespace,e.key)===workOrderId)!.key;
    const grant=run(advisorExamGrant(graph(),key,workOrderId,advisorExam));
    assert.deepEqual(JSON.parse(grant.actions),["read_workspace,goal.md","write_result,result.txt","write_result,corrected.txt"]
      .map(value=>createHash("sha256").update(JSON.stringify(value.split(","))).digest("hex")).sort());
    assert.throws(()=>run(advisorExamGrant(graph(),key,unassigned,advisorExam)),/unavailable/);
    assert.throws(()=>run(provisionDelegation("owner",{op:"control.delegationProfile",branchId:scope.branchId,
      parentWorkOrderId:workOrderId,expectedPolicyRevision:1,requestId:randomUUID(),attemptUnits:1,
      actionClasses:{read:[localFileActions[0]]}})),/cannot delegate/);
    const invoke=(op:string,fields:Record<string,unknown>)=>run(delegationProgram({op,branch:scope.branchId,
      expected:graph().at,request:randomUUID(),order:key,...fields}));
    assert.throws(()=>invoke("delegation.allocate",{parent:key,order:[...graph().nodes.values()].find(e=>instanceId(root.namespace,e.key)===other)!.key,
      units:1,actions:[]}),/cannot delegate/);
    const request={requestId:randomUUID(),scope,workOrderId,expected:at()};
    const cancel=(cmd:unknown,session="owner")=>run(revokeDelegation(session,cmd));
    assert.throws(()=>cancel(request,"paired"),/owner/);
    assert.throws(()=>cancel({...request,reason:"testing"}),/funded/);
    assert.throws(()=>cancel({...request,scope:{...scope,rootId:workOrderId}}),/whole/);
    assert.throws(()=>cancel({...request,scope:{...scope,branchId:randomUUID()}}),/unavailable/);
    for(const field of ["branchRevision","policyRevision","activationGeneration"])
      assert.throws(()=>cancel({...request,expected:{...at(),[field]:99}}),/Refresh/);
    assert.equal(overview().delegations?.[0]?.state,"active");
    const revoked=cancel(request);
    assert.deepEqual(revoked,{requestId:request.requestId,commitSeq:overview().commitSeq,workOrderId,state:"closed",closedCount:1});
    const after=overview();
    assert.deepEqual(after.delegations,[{workOrderId,parentOrderId:null,units:6,returned:6,
      state:"closed",descendants:0,running:false,unsettled:false}]);
    assert.deepEqual(cancel(request),revoked);
    assert.equal(overview().commitSeq,after.commitSeq);
    assert.throws(()=>cancel(request,"paired"),/owner/);
    assert.throws(()=>cancel({...request,workOrderId:other}),/already used/);
    assert.throws(()=>cancel({...request,expected:at(),requestId:randomUUID()}),/unavailable/);
    assert.deepEqual(stage(raw),receipt);
    assert.deepEqual(overview().advisorExamEligible,[]);
    assert.throws(()=>invoke("delegation.fund",{units:6,actions:localFileActions}),/already enrolled/);
    assert.throws(()=>run(advisorExamGrant(graph(),key,workOrderId,advisorExam)),/unavailable/);
    assert.equal(overview().inputs?.[0]?.advisorExam?.state,"closed");
  }finally{db.close();}
});
