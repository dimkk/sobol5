import { localDelegations, revokeDelegation } from "./officeOwnerRevocation.ts";
import type { RoutePlan } from "./officeAutomatic.ts";
import { recoverOfficeCompletions, completionGraceMs } from "./officeContinuation.ts";
import { EffectOutboxV2 } from "../orchestration-v2/EffectOutbox.ts";
import { forecastForOffice, readPacerUsage } from "./officePacerUsage.ts";
import { officeUsageSchema } from "./officeUsageSchema.ts";
import { normalizeClaudeTurnTokenUsage } from "../provider/ClaudeTurnTokenUsage.ts";
import { provisionProgram } from "./officeProvision.ts";
import { sobolOperation, type Receipt } from "@t3tools/contracts/sobol-office";
import { dispatchOfficeRpc } from "./officeIngress.ts";
import { ownerProfileAction } from "./officeProfile.ts";
import { goalBriefs, goalInput } from "./officeGoalInput.ts";
import { officeDelegationSchema } from "./officeDelegationSchema.ts";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { layer as outboxLayer } from "../orchestration-v2/EffectOutbox.ts";
import { orgSchema } from "./orgSchema.ts";
import { officeSchema } from "./officeSchema.ts";
import { nativeHistorySchema,publishNative } from "./officeNativeHistory.ts";
import { officeActivationSchema } from "./officeActivationSchema.ts";
import { officeBranchSchema } from "./officeBranchSchema.ts";
import { officeBudgetSchema } from "./officeBudgetSchema.ts";
import { officeRestoreSchema } from "./officeRestoreSchema.ts";
import { requireOfficeHostQuiescence } from "./officeHostAuthority.ts";
import { officeHostSchema } from "./officeHostSchema.ts";
import { commitStageInput, parseStageInput } from "./officeInputProgram.ts";
import { officePhysicalPriceSchema } from "./officePhysicalPriceSchema.ts";
import { officePhysicalSchema } from "./officePhysicalSchema.ts";
import { delegationSchema, delegationProgram, checkDelegatedOrder } from "./delegation.ts";
import { admitNativePhysical, issuePhysicalGrant, physicalAdmission } from "./officePhysicalAdmission.ts";
import { chargeOfficeAttempt, openOfficeBudget } from "./officeBudget.ts";
import { officeProgram } from "./officeProgram.ts";
import { recordNativeOrderWorkspace, historicalOrgGraph, instanceId, parseInstanceId, orgProgram, orgAdmissionProgram, runOrg } from "./orgTime.ts";
import { failPendingActivation, readActivation, releasePreparedActivation } from "./officeActivation.ts";
import { officeSignals } from "./officeFeedback.ts";
import { orderObservationsAt } from "./officeOrderHistory.ts";
import { admitOfficeNativeTurn, nativeOfficeActor, nativeOfficePhysicalActor, nativeOwnerProvisioningActor, settleOfficeNativeUsage, attachNativeWorkspace } from "./officeNativeAdmission.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import type { Program, Scope } from "./officeAuthority.ts";
import type { SobolTurn } from "./intent.ts";

const selection={instanceId:"test-instance",model:"local-catalog/lab-model-v42"};
const catalog=new Map([[nativeSelectionId(selection),selection]]);
function fixture(assignCanonicalAdvisor=false,filename=":memory:",models=catalog,model=selection,verified=new Set<string>()){
  const db=new DatabaseSync(filename);
  for(const statement of [...orgSchema,...officeSchema,...nativeHistorySchema,...officeActivationSchema,...officeBudgetSchema,...officeUsageSchema,...officeRestoreSchema,...officeHostSchema])db.exec(statement);
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES ('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL);
    CREATE TABLE projection_projects(project_id TEXT,workspace_root TEXT,default_model_selection_json TEXT,archived_at TEXT,deleted_at TEXT);
    CREATE TABLE orchestration_v2_projection_threads(thread_id TEXT,active_provider_thread_id TEXT,deleted_at TEXT,archived_at TEXT);
    CREATE TABLE orchestration_v2_projection_runs(thread_id TEXT,run_id TEXT,status TEXT,payload_json TEXT);
    CREATE TABLE orchestration_v2_projection_run_attempts(thread_id TEXT,run_id TEXT,attempt_id TEXT,provider_thread_id TEXT,status TEXT);
    CREATE TABLE orchestration_v2_projection_provider_threads(thread_id TEXT,provider_thread_id TEXT,status TEXT,owner_node_id TEXT,provider_session_id TEXT,payload_json TEXT);
    CREATE TABLE orchestration_v2_projection_provider_turns(thread_id TEXT,run_attempt_id TEXT,status TEXT,payload_json TEXT)`);
  db.exec("CREATE TABLE sobol_model_attempts(work_order_id TEXT,attempt_id TEXT PRIMARY KEY,state TEXT,generation INTEGER)");
  db.exec("CREATE TABLE sobol_tool_reservations(work_order_id TEXT,invocation_id TEXT PRIMARY KEY,action_digest TEXT,generation INTEGER)");
  for (const sql of [...delegationSchema,...officePhysicalSchema,...officePhysicalPriceSchema]) db.exec(sql);
  db.prepare("INSERT INTO projection_projects VALUES ('project','/workspace',?,NULL,NULL)").run(JSON.stringify(model));
  function tx<T>(p:Program<T>):T{
    db.exec("BEGIN IMMEDIATE");
    try{const result=runOrg(db,null,p);db.exec("COMMIT");return result;}
    catch(error){db.exec("ROLLBACK");throw error;}
  }
  const request=(operation:Parameters<typeof officeProgram>[1],input:unknown,evidence:Parameters<typeof officeProgram>[6]={})=>
    JSON.parse(JSON.stringify(tx(officeProgram({channel:"office",sessionId:"owner"},operation,input,models,verified,"/workspace",evidence))));
  const org=request("organization.create",{requestId:randomUUID(),expected:{policyRevision:1},args:{name:"Activation",initialState:"paused",
    advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)}}});
  const scope=org.resultRef.scope;
  const expected=(branchRevision:number)=>({branchRevision,activationGeneration:0,policyRevision:1});
  const advisor=assignCanonicalAdvisor?request("organization.get",{scope,readPoint:{mode:"live"},args:{}}).data.advisorId:null;
  const work=request("workOrder.create",{scope,requestId:randomUUID(),expected:expected(org.branchRevision),args:{
    title:"Verify",description:"Publish a verified file",priority:"normal",assigneeId:advisor,parentWorkOrderId:null,criteria:{kind:"draft",draft:{
      items:[{id:"digest",description:"File has expected digest",verification:{kind:"test",instruction:"Hash it."},required:true}]}}}});
  const resume=(rev:number)=>({scope,requestId:randomUUID(),expected:expected(rev),args:{reason:"Begin assigned work."}});
  function fund(tariff:Record<string,unknown>={inputTokenMinorUnits:0,outputTokenMinorUnits:0}, money:{currency:string;minorUnits:number}|null=null){
    return JSON.parse(JSON.stringify(tx(openOfficeBudget("owner",{op:"control.fund",scope,requestId:randomUUID(),
      expected:expected(work.branchRevision),authorizationRef:{id:"owner-opening",digest:"sha256:"+"c".repeat(64)},
      amount:{money,tokens:500,wallTimeMs:null},tariff})))).branchRevision as number;
  }
  function job(order?:string){
    const row=order ? db.prepare("SELECT * FROM sobol_control_native_orders WHERE order_id=?").get(order)!
      : db.prepare("SELECT * FROM sobol_control_native_orders LIMIT 1").get()!;
    const turn:SobolTurn={mcpCredentialId:"registry-credential",mcpFingerprint:"a".repeat(64),t3ProviderSessionId:"projected-provider-session",
      nativeMessageId:String(row.message),threadId:String(row.thread),attemptId:"actual-attempt",runId:"actual-run",
      providerThreadId:"actual-provider-thread",providerInstanceId:model.instanceId,model:model.model,
      driver:"opencode",sessionID:"actual-native-session",catalogSelectionAvailable:true,physicalAdmissionSupported:true};
    return {row,turn};
  }
  return {db,tx,request,scope,work,resume,fund,job};
}
test("resume checks delegated work before enqueue, including a grant issued before the current pause",()=>{
  const f=fixture(true);
  try{
    f.fund();
    const branch=f.scope.branchId,head=()=>f.tx(historicalOrgGraph(branch)).at;
    const advisor=f.request("organization.get",{scope:f.scope,readPoint:{mode:"live"},args:{}}).data.advisorId;
    const worker=f.request("structure.change",{...f.resume(head()),args:{action:"create_matryoshka",parentId:advisor,
      name:"Research",definitionRef:{id:"research",digest:"sha256:"+"2".repeat(64)}}}).resultRef.id;
    const child=f.request("workOrder.create",{...f.resume(head()),args:{
      title:"Evaluate",description:"Check the output",priority:"normal",assigneeId:worker,parentWorkOrderId:null,
      criteria:{kind:"draft",draft:{items:[{id:"proof",description:"Record findings",required:true,
        verification:{kind:"test",instruction:"Compare the expected output."}}]}}}}).resultRef.id;
    const parent=parseInstanceId(f.work.resultRef.id)!.key,order=parseInstanceId(child)!.key;
    const command=()=>({branch,request:randomUUID(),expected:head()});
    // Ordinary first starts require no synthetic grant.
    assert.equal(f.tx(checkDelegatedOrder(branch,order,child)),true);
    f.tx(delegationProgram({op:"delegation.fund",...command(),order:parent,units:3,actions:[]}));
    const input=f.resume(head()),refused=f.request("scope.resume",input);
    assert.equal(refused.status,"rejected");
    assert.equal(refused.error.code,"FORBIDDEN");
    assert.equal(refused.error.detail,"A current allocation from the parent work order is required.");
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_activations").get()?.n,0);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_native_orders").get()?.n,0);
    f.tx(orgProgram({op:"resume",...command(),root:null,scope:"subtree"}));
    f.tx(delegationProgram({op:"delegation.allocate",...command(),parent,order,units:1,actions:[]}));
    f.tx(orgProgram({op:"pause",...command(),root:null,scope:"subtree"}));
    assert.equal(f.tx(checkDelegatedOrder(branch,order,child)),true);
    assert.deepEqual(f.request("scope.resume",input),refused);
    const next=f.resume(head());
    next.expected.activationGeneration=Number(f.db.prepare("SELECT generation FROM sobol_control_branches WHERE branch=?").get(branch)!.generation);
    const accepted=f.request("scope.resume",next);
    assert.equal(accepted.status,"accepted",JSON.stringify(accepted.error));
    assert.deepEqual(f.request("scope.resume",next),accepted);
    const queued=f.db.prepare("SELECT order_id FROM sobol_control_native_orders WHERE activation=?").all(accepted.operationId);
    assert.deepEqual(queued.map(row=>row.order_id).sort(),[child,f.work.resultRef.id].sort());
  }finally{f.db.close();}
});
test("owner.revoke closes a live D1 subtree without pausing, replay or releasing an unknown charge",async()=>{
  const dir=mkdtempSync(join(tmpdir(),"sobol-revoke-")),filename=join(dir,"office.sqlite");
  const f=fixture(true,filename);
  try{
    f.db.exec(`INSERT INTO auth_sessions VALUES('paired','paired-client','["orchestration:operate"]','2100-01-01',NULL)`);
    const scope=f.scope,branch=scope.branchId;
    const graph=()=>f.tx(historicalOrgGraph(branch));
    const command=()=>({branch,request:randomUUID(),expected:graph().at});
    const advisor=f.request("organization.get",{scope,readPoint:{mode:"live"},args:{}}).data.advisorId;
    const worker=f.request("structure.change",{...f.resume(f.fund()),args:{action:"create_matryoshka",parentId:advisor,
      name:"Specialist",definitionRef:{id:"research",digest:"sha256:"+"2".repeat(64)}}}).resultRef.id;
    const child=f.request("workOrder.create",{...f.resume(graph().at),args:{
      title:"Evidence",description:"Record a measurable result",priority:"high",assigneeId:worker,parentWorkOrderId:null,
      criteria:{kind:"draft",draft:{items:[{id:"check",description:"Recompute",required:true,
        verification:{kind:"test",instruction:"Compare."}}]}}}}).resultRef.id;
    const workOrderId=f.work.resultRef.id,parent=parseInstanceId(workOrderId)!.key,order=parseInstanceId(child)!.key;
    f.tx(delegationProgram({op:"delegation.fund",...command(),order:parent,units:4,actions:[]}));
    f.tx(orgProgram({op:"resume",...command(),root:null,scope:"subtree"}));
    f.tx(delegationProgram({op:"delegation.allocate",...command(),parent,order,units:3,actions:[]}));
    f.tx(orgProgram({op:"pause",...command(),root:null,scope:"subtree"}));
    const input=f.resume(graph().at);
    input.expected.activationGeneration=2;
    const receipt=f.request("scope.resume",input);
    assert.equal(receipt.status,"accepted",JSON.stringify(receipt.error));
    f.db.exec("UPDATE sobol_control_native_orders SET prepared=1");
    f.tx(releasePreparedActivation(receipt.operationId,catalog));
    const {turn}=f.job(child);
    assert.ok(f.tx(admitOfficeNativeTurn(turn)));
    f.db.prepare("INSERT INTO orchestration_v2_projection_threads VALUES (?,?,NULL,NULL)").run(turn.threadId,turn.providerThreadId);
    f.db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'running',?)").run(turn.threadId,turn.runId,
      JSON.stringify({activeAttemptId:turn.attemptId,userMessageId:turn.nativeMessageId}));
    f.db.prepare("INSERT INTO orchestration_v2_projection_run_attempts VALUES (?,?,?,?,'running')").run(turn.threadId,turn.runId,turn.attemptId,turn.providerThreadId);
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?,?,'active',NULL,?,?)").run(turn.threadId,turn.providerThreadId,turn.t3ProviderSessionId!,
      JSON.stringify({providerInstanceId:turn.providerInstanceId,nativeThreadRef:{strength:"strong",nativeId:turn.sessionID}}));
    const issued=f.tx(issuePhysicalGrant(turn.threadId,turn.attemptId));
    const call={kind:"office.model.reserve",rootSession:turn.sessionID,sessionID:turn.sessionID,model:turn.model,
      logicalID:randomUUID(),attemptID:randomUUID(),requestKind:"primary",maxInputTokens:16,maxOutputTokens:8,
      maxWallMs:10_000,bodyDigest:"c".repeat(64),turnAttempt:turn.attemptId,endpoint:"http://127.0.0.1:4387/v1/chat/completions"};
    const send=(b:Record<string,unknown>)=>f.tx(physicalAdmission(issued.bearer,b)).allowed;
    assert.equal(send(call),true);
    const read=()=>f.tx(localDelegations(graph()));
    const before=read();
    assert.ok(before.every(g=>g.running && g.unsettled && g.state==="active"));
    assert.equal(before.find(g=>g.workOrderId===workOrderId)?.descendants,1);
    const request={scope,workOrderId,requestId:randomUUID(),
      expected:{branchRevision:graph().at,policyRevision:1,activationGeneration:3}};
    const charges=()=>f.db.prepare("SELECT * FROM sobol_control_charges").all();
    const held=charges();
    assert.equal(held[0]!.settlement,null);
    assert.equal(sobolOperation("owner.revoke"),undefined);
    await Effect.runPromise(Effect.gen(function*(){
      const sql=yield* SqlClient.SqlClient;
      const submit=(session:string)=>dispatchOfficeRpc(sql,session,"mutation",{operation:"owner.revoke",input:request});
      assert.equal(yield* Effect.flip(submit("paired")),"FORBIDDEN");
      const revoked=yield* submit("owner");
      assert.deepEqual(revoked,{requestId:request.requestId,commitSeq:f.db.prepare("SELECT seq FROM sobol_control_commits WHERE request=?").get(request.requestId)!.seq,workOrderId,state:"closed",closedCount:2});
      assert.deepEqual(yield* submit("owner"),revoked);
    }).pipe(Effect.provide(NodeSqlite.layer({filename}))));
    assert.deepEqual(charges(),held);
    assert.equal(graph().fences.size,0);
    assert.equal(graph().at,request.expected.branchRevision+2);
    assert.ok(read().every(g=>g.state==="closed" && g.unsettled && g.descendants===0));
    assert.equal(read().find(g=>g.workOrderId===workOrderId)?.returned,3);
    assert.equal(read().find(g=>g.workOrderId===child)?.returned,2);
    assert.equal(f.tx(checkDelegatedOrder(branch,order,child)),false);
    assert.equal(f.tx(checkDelegatedOrder(branch,parent,workOrderId)),false);
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!)),undefined);
    assert.equal(send({...call,attemptID:randomUUID()}),false);
    assert.equal(send({...call,kind:"office.model.settle",inputTokens:4,outputTokens:1}),true);
    assert.equal(charges().length,1);
    assert.equal(charges()[0]!.settlement,"[4,1]");
    assert.ok(read().every(g=>g.state==="closed"&&!g.unsettled));
    assert.throws(()=>f.tx(delegationProgram({op:"delegation.allocate",...command(),parent,order,units:1,actions:[]})),/already enrolled/);
    assert.deepEqual(f.tx(revokeDelegation("owner",request)),{requestId:request.requestId,commitSeq:f.db.prepare("SELECT seq FROM sobol_control_commits WHERE request=?").get(request.requestId)!.seq,workOrderId,state:"closed",closedCount:2});
  }finally{f.db.close();rmSync(dir,{recursive:true,force:true});}
});

test("owner.goal binds a deadline to the original order, writer receipt, history and native brief",async()=>{
  const dir=mkdtempSync(join(tmpdir(),"sobol-goal-")),filename=join(dir,"office.sqlite");
  const f=fixture(false,filename);
  try{
    for(const ddl of [...officeDelegationSchema,...officeBranchSchema])f.db.exec(ddl);
    f.db.exec(`INSERT INTO auth_sessions VALUES('paired','paired-client','["orchestration:operate"]','2100-01-01',NULL)`);
    const funded=f.fund(), deadlineMs=Date.parse("2025-01-01T04:05:06.789Z");
    const graph=(rev?:number)=>f.tx(historicalOrgGraph(f.scope.branchId,rev));
    const draft={...f.resume(funded),args:{title:"Timed work",description:"Inspect records",priority:"high",
      assigneeId:null,parentWorkOrderId:null,criteria:{kind:"draft",draft:{items:[
        {id:"ok",description:"No duplicates",verification:{kind:"test",instruction:"Count records."},required:true}]}}}};
    const timed={...draft,deadlineMs};
    assert.equal(sobolOperation("owner.goal"),undefined);
    assert.throws(()=>f.tx(officeProgram({channel:"mcp",sessionId:"owner"},"workOrder.create",draft,
      catalog,new Set(),undefined,{ownerGoalDeadlineMs:deadlineMs})),/owner/);
    const receipt=await Effect.runPromise(Effect.gen(function*(){
      const sql=yield* SqlClient.SqlClient;
      const submit=(input:unknown,operation="owner.goal",session="owner")=>
        dispatchOfficeRpc(sql,session,"mutation",{operation,input});
      for(const value of [0,-1,1.5,null,"2025-01-01",8_640_000_000_000_001,Number.MAX_SAFE_INTEGER+1])
        assert.equal(yield* Effect.flip(submit({...draft,deadlineMs:value})),"INVALID_ARGUMENT");
      assert.equal(yield* Effect.flip(submit(draft)),"INVALID_ARGUMENT");
      assert.equal(yield* Effect.flip(submit({...timed,budgetId:"external"})),"INVALID_ARGUMENT");
      assert.equal(yield* Effect.flip(submit({...timed,args:{...draft.args,deadlineMs}})),"INVALID_ARGUMENT");
      assert.equal(yield* Effect.flip(submit(timed,"workOrder.create")),"INVALID_ARGUMENT");
      assert.equal(yield* Effect.flip(submit(timed,"owner.goal","paired")),"FORBIDDEN");
      const saved=(yield* submit(timed)) as Receipt;
      assert.equal(saved.status,"succeeded");
      assert.deepEqual(yield* submit(timed),saved);
      assert.equal(((yield* submit({...timed,deadlineMs:deadlineMs+1})) as Receipt).error?.code,"IDEMPOTENCY_CONFLICT");
      assert.equal(((yield* submit(draft,"workOrder.create")) as Receipt).error?.code,"IDEMPOTENCY_CONFLICT");
      assert.equal(((yield* submit({...timed,requestId:randomUUID()})) as Receipt).error?.code,"STALE_REVISION");
      return saved;
    }).pipe(Effect.provide(NodeSqlite.layer({filename}))));
    const workOrderId=receipt.resultRef!.id;
    assert.equal(receipt.branchRevision,funded+2);
    assert.equal(graph().at,receipt.branchRevision);
    assert.equal(goalBriefs(graph(funded)).length,1);
    assert.equal(goalBriefs(graph()).length,2);
    const brief=goalBriefs(graph()).find(b=>b.workOrderId===workOrderId)!;
    assert.equal(brief.deadlineMs,deadlineMs);
    assert.equal(brief.description,draft.args.description);
    const input=f.tx(goalInput("owner",{scope:f.scope,workOrderId,
      requestId:randomUUID(),expected:f.resume(receipt.branchRevision).expected}));
    assert.match(Buffer.from(input.files[0]!.contentBase64,"base64").toString(),/2025-01-01T04:05:06\.789Z/);
    const view=f.tx(forecastForOffice(graph(),receipt.commitSeq,{work:[
      {id:workOrderId,deadlineMs:1,remaining:1,routeIds:[]},
      {id:f.work.resultRef.id,deadlineMs:1,remaining:1,routeIds:[]}]}));
    assert.equal(view.goals.find(g=>g.id===workOrderId)?.deadlineMs,deadlineMs);
    assert.equal(view.goals.find(g=>g.id===f.work.resultRef.id)?.deadlineMs,null);
    assert.equal(view.accounts.length,1);
    assert.equal(view.accounts[0]?.available.tokens,500);
    const point=f.request("checkpoint.create",{...f.resume(receipt.branchRevision),args:{
      fromReadPoint:{mode:"at",branchId:f.scope.branchId,commitSeq:receipt.commitSeq},
      continuation:"portable",label:"Timed goal",closureRequired:true}});
    assert.equal(point.status,"succeeded");
    const fork=f.request("branch.fork",{...f.resume(graph().at),args:{
      checkpointRef:{id:point.resultRef.id,digest:point.resultRef.digest},
      initialState:"paused",continuation:"portable",name:"Restored"}});
    assert.equal(fork.status,"succeeded");
    const child=f.tx(historicalOrgGraph(fork.resultRef.scope.branchId));
    const inherited=goalBriefs(child).find(b=>b.title===draft.args.title)!;
    assert.equal(inherited.deadlineMs,deadlineMs);
    assert.notEqual(inherited.workOrderId,workOrderId);
    const result=f.request("scope.resume",f.resume(graph().at));
    assert.equal(result.status,"accepted");
    assert.equal(JSON.parse(String(f.job(workOrderId).row.prompt)).deadlineMs,deadlineMs);
    assert.equal("deadlineMs" in JSON.parse(String(f.job(f.work.resultRef.id).row.prompt)),false);
    assert.equal(f.db.prepare("SELECT COUNT(*) AS n FROM sobol_control_charges").get()?.n,0);
  }finally{f.db.close();rmSync(dir,{recursive:true,force:true});}
});
test("an explicitly automatic order fails closed on missing, stale or substituted recommendations",()=>{
  const second={instanceId:"other-instance",model:"local-catalog/alternate"};
  const secondId=nativeSelectionId(second),both=new Map(catalog).set(secondId,second);
  const f=fixture(true,":memory:",both);
  try{
    const graph=()=>f.tx(historicalOrgGraph(f.scope.branchId));
    const memberId=f.request("organization.get",{scope:f.scope,readPoint:{mode:"live"},args:{}}).data.advisorId;
    f.fund();
    for(const mode of [{},{automatic:true}]){
      const {intent,automatic}=ownerProfileAction({...f.resume(graph().at),
        args:{entityId:memberId,modelId:nativeSelectionId(selection),...mode}});
      assert.equal(f.request("branch.configure",intent,{ownerProfile:true,automatic}).status,"succeeded");
    }
    // The trusted callback is supplied by the Office writer, never by RPC.
    const order=f.work.resultRef.id as string;
    const pick={modelId:secondId,memberId,expiresAtMs:Date.now()+60000,examDigest:"a".repeat(64)};
    const preferred=(candidate:typeof pick|string|null)=>function*(){return new Map([[order,candidate]]);};
    const resume=()=>f.resume(graph().at);
    assert.equal(f.request("scope.resume",resume()).error.code,"MODEL_NOT_ALLOWED");
    for(const unavailable of [null,secondId,{...pick,expiresAtMs:1},{...pick,memberId:"someone-else"},
      {...pick,modelId:"absent"}]){
      assert.equal(f.request("scope.resume",resume(),{preferred:preferred(unavailable)}).error.code,"MODEL_NOT_ALLOWED");
    }
    assert.equal(f.db.prepare("SELECT count(*) n FROM sobol_control_native_orders").get()?.n,0);
    const receipt=f.request("scope.resume",resume(),{preferred:preferred(pick)});
    assert.equal(receipt.status,"accepted");
    const {row,turn}=f.job(order);
    assert.equal(row.model_id,secondId);
    assert.equal(String(row.prompt).includes(pick.examDigest),false);
    f.db.exec("UPDATE sobol_control_native_orders SET prepared=1");
    for(const unavailable of [null,secondId,{...pick,examDigest:"b".repeat(64)},{...pick,expiresAtMs:1}]){
      assert.throws(()=>f.tx(releasePreparedActivation(receipt.operationId,both,undefined,undefined,preferred(unavailable))),
        /automatic route|current, measured/);
    }
    f.tx(releasePreparedActivation(receipt.operationId,both,undefined,undefined,preferred(pick)));
    assert.throws(()=>f.tx(admitOfficeNativeTurn(turn)),/no current issued/);
    const selected={...turn,model:second.model,providerInstanceId:second.instanceId};
    f.db.exec("UPDATE sobol_control_native_orders SET prompt=json_set(prompt,'$.automaticRoute.expiresAtMs',1)");
    assert.throws(()=>f.tx(admitOfficeNativeTurn(selected)),/expired/);
    f.db.prepare("UPDATE sobol_control_native_orders SET prompt=?").run(String(row.prompt));
    assert.equal(f.tx(admitOfficeNativeTurn(selected)),true);
    assert.equal(f.db.prepare("SELECT count(*) n FROM sobol_control_charges").get()?.n,0);
  }finally{f.db.close();}
});

test("drafts and a missing budget never dispatch; a revoked launch cannot survive pause/retry",()=>{
  const f=fixture();
  try{
    assert.equal(f.request("scope.resume",f.resume(f.work.branchRevision)).error.code,"INSUFFICIENT_BUDGET");
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_native_orders").get()?.n,0);
    const input=f.resume(f.fund()), receipt=f.request("scope.resume",input);
    assert.equal(receipt.phase,"preparing");assert.equal(receipt.status,"accepted");
    assert.deepEqual(f.request("scope.resume",input),receipt);
    assert.equal(f.tx(orgAdmissionProgram(f.work.resultRef.id)).allowed,false);
    assert.throws(()=>f.tx(releasePreparedActivation(receipt.operationId,catalog)),/still being prepared/);
    const job=f.job();
    assert.equal(JSON.parse(String(job.row.prompt)).criteria.draft.items[0].id,"digest");
    const paused=f.request("scope.pause",{...input,requestId:randomUUID(),args:{reason:"Pause preparation."}});
    assert.equal(paused.status,"succeeded");
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1").run();
    f.tx(releasePreparedActivation(receipt.operationId,catalog));
    assert.throws(()=>f.tx(admitOfficeNativeTurn(job.turn)),/no current issued/);
    assert.equal(f.request("scope.resume",input).status,"failed");
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_charges").get()?.n,0);
  }finally{f.db.close();}
});
test("parent resume prepares its eligible sibling and preserves the independent child pause",()=>{
  const f=fixture();
  try{
    const funded=f.fund();
    const nested=f.request("workOrder.create",{...f.resume(funded),args:{
      title:"Stay paused",description:"Held pending a separate decision",priority:"normal",assigneeId:null,parentWorkOrderId:null,
      criteria:{kind:"draft",draft:{items:[{id:"verify",description:"Verify",verification:{kind:"test",instruction:"Run."},required:true}]}}}});
    assert.equal(nested.status,"succeeded");
    const held=nested.resultRef.id;
    const paused=f.request("scope.pause",{...f.resume(nested.branchRevision),scope:{...f.scope,rootId:held,extent:"self"}});
    assert.equal(paused.status,"succeeded");
    const expected={branchRevision:paused.branchRevision,activationGeneration:1,policyRevision:1};
    const input={...f.resume(paused.branchRevision),expected};
    const batches:string[][]=[];
    const receipt=f.request("scope.resume",input,{preferred:function*(_graph,batch){
      batches.push([...batch.keys()]);return new Map();
    }});
    assert.deepEqual(batches,[[f.work.resultRef.id]]);
    assert.equal(receipt.status,"accepted");
    const queued=f.db.prepare("SELECT order_id FROM sobol_control_native_orders WHERE activation=?").all(receipt.operationId);
    assert.deepEqual(queued.map(row=>row.order_id),[f.work.resultRef.id]);
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1 WHERE activation=?").run(receipt.operationId);
    f.tx(releasePreparedActivation(receipt.operationId,catalog));
    assert.equal(f.tx(orgAdmissionProgram(f.work.resultRef.id)).allowed,true);
    assert.equal(f.tx(orgAdmissionProgram(held)).reason,"paused");
    assert.equal(f.db.prepare("SELECT COUNT(*) AS n FROM sobol_control_native_orders WHERE order_id=?").get(held)?.n,0);
  }finally{f.db.close();}
});
test("native identity, grant, physical reservation, receipt and terminal usage share a writer",()=>{
  const f=fixture();
  try{
    const selected=nativeSelectionId(selection);
    const tariff={inputTokenMinorUnits:1,outputTokenMinorUnits:4,modelRates:{[selected]:{inputTokenMinorUnits:1,outputTokenMinorUnits:2}}};
    const input=f.resume(f.fund(tariff,{currency:"XTS",minorUnits:500})), receipt=f.request("scope.resume",input), {row,turn}=f.job();
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1").run();
    f.tx(releasePreparedActivation(receipt.operationId,catalog));
    assert.equal(f.request("scope.resume",input).phase,"ready");
    for(const wrong of [{model:"another"},{nativeMessageId:"wrong"},{catalogSelectionAvailable:false},{physicalAdmissionSupported:false},{mcpCredentialId:undefined}])
      assert.throws(()=>f.tx(admitOfficeNativeTurn({...turn,...wrong})),/no current issued/);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_charges").get()?.n,0);
    f.tx(admitOfficeNativeTurn(turn));
    assert.equal(f.request("scope.resume",input).status,"succeeded");
    for(const ddl of officeBranchSchema)f.db.exec(ddl);
    const at=(readPoint:object)=>f.request("branches.list",{scope:f.scope,readPoint,args:{}}).data.items[0].executionState;
    assert.equal(at({mode:"live"}),"running");
    assert.equal(at({mode:"at",branchId:f.scope.branchId,commitSeq:receipt.commitSeq}),"paused");
    assert.throws(()=>f.tx(admitOfficeNativeTurn(turn)),/no current issued/);
    const historical=f.request("operation.get",{scope:f.scope,readPoint:{mode:"at",branchId:f.scope.branchId,commitSeq:receipt.commitSeq},args:{operationId:receipt.operationId}});
    assert.equal(historical.data.receipt.status,"accepted");
    f.db.prepare("INSERT INTO orchestration_v2_projection_threads VALUES (?,?,NULL,NULL)").run(turn.threadId,turn.providerThreadId);
    f.db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'running',?)").run(turn.threadId,turn.runId,JSON.stringify({activeAttemptId:turn.attemptId,userMessageId:turn.nativeMessageId}));
    f.db.prepare("INSERT INTO orchestration_v2_projection_run_attempts VALUES (?,?,?,?,'running')").run(turn.threadId,turn.runId,turn.attemptId,turn.providerThreadId);
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?,?,'active',NULL,?,?)").run(turn.threadId,turn.providerThreadId,turn.t3ProviderSessionId!,
      JSON.stringify({providerInstanceId:turn.providerInstanceId,nativeThreadRef:{strength:"strong",nativeId:turn.sessionID}}));
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.t3ProviderSessionId!)),undefined);
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!))?.workOrder,row.order_id);
    const issued=f.tx(issuePhysicalGrant(turn.threadId,turn.attemptId));
    const call={kind:"office.model.reserve",rootSession:turn.sessionID,sessionID:turn.sessionID,model:turn.model,
      logicalID:randomUUID(),attemptID:randomUUID(),requestKind:"primary",maxInputTokens:16,maxOutputTokens:8,
      maxWallMs:10_000,bodyDigest:"c".repeat(64),turnAttempt:turn.attemptId,endpoint:"http://127.0.0.1:4387/v1/chat/completions"};
    const secondCall={...call,attemptID:randomUUID(),bodyDigest:"d".repeat(64)};
    assert.equal(f.tx(physicalAdmission("0".repeat(64),call)).allowed,false);
    assert.deepEqual(f.tx(physicalAdmission(issued.bearer,call)), {allowed:true,attemptID:call.attemptID,logicalID:call.logicalID,
      bodyDigest:call.bodyDigest,turnAttempt:turn.attemptId,workOrderId:row.order_id,generation:issued.generation});
    assert.equal(f.tx(physicalAdmission(issued.bearer,call)).allowed,false);
    assert.equal(f.tx(physicalAdmission(issued.bearer,secondCall)).allowed,true);
    const holdCut=f.tx(historicalOrgGraph(f.scope.branchId)).at;
    const projectedUsage=(at:number)=>f.tx(readPacerUsage(f.scope.branchId,at));
    const unpaid=projectedUsage(holdCut)!;
    assert.deepEqual(unpaid.map(u=>[u.attempt,u.pending,u.inputTokens,u.amount.money?.minorUnits]),
      [[call.attemptID,true,null,32],[secondCall.attemptID,true,null,32]]);
    assert.deepEqual(f.tx(readPacerUsage("other",holdCut)),[]);
    const quote=f.db.prepare("SELECT model_id,input_rate,output_rate FROM sobol_control_native_prices WHERE attempt=?").get(call.attemptID)!;
    assert.deepEqual({...quote},{model_id:selected,input_rate:1,output_rate:2});
    assert.equal(JSON.parse(String(f.db.prepare("SELECT hold FROM sobol_control_charges WHERE attempt=?").get(call.attemptID)!.hold)).money.minorUnits,32);
    assert.throws(()=>f.db.prepare("UPDATE sobol_control_native_prices SET output_rate=4 WHERE attempt=?").run(call.attemptID),/immutable/);
    const target={threadId:turn.threadId,providerInstanceId:turn.providerInstanceId,providerSessionId:turn.t3ProviderSessionId};
    const scope={...f.scope,rootId:row.order_id,extent:"subtree"},permission=sobolOperation("entity.get")!.neededPermission;
    const grant={op:"control.grant",requestId:randomUUID(),scope,expected:{policyRevision:1},target,permissions:[permission]};
    const raised=JSON.parse(JSON.stringify(f.tx(provisionProgram("owner",grant))));
    assert.ok(raised.policyRevision>1);
    const caller={channel:"mcp" as const,threadId:turn.threadId,providerInstanceId:turn.providerInstanceId,registryCredentialId:turn.mcpCredentialId!};
    assert.ok(f.tx(officeProgram(caller,"entity.get",{scope,readPoint:{mode:"live"},args:{entityId:row.order_id}})));
    f.db.prepare("INSERT INTO sobol_control_grants(principal,branch,root,permission,epoch) VALUES(?,?,?,?,0)").run("different-principal",f.scope.branchId,"",permission);
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!)),undefined);
    f.tx(provisionProgram("owner",{...grant,op:"control.revoke",requestId:randomUUID(),expected:{policyRevision:raised.policyRevision+1}}));
    assert.throws(()=>f.tx(officeProgram(caller,"entity.get",{scope,readPoint:{mode:"live"},args:{entityId:row.order_id}})),/Permission is unavailable/);
    assert.equal(f.db.prepare("SELECT settlement FROM sobol_control_charges WHERE attempt=?").get(call.attemptID)?.settlement,null);
    const firstSettle={...call,kind:"office.model.settle",inputTokens:4,outputTokens:1};
    assert.equal(f.tx(physicalAdmission(issued.bearer,{...firstSettle,bodyDigest:"f".repeat(64)})).allowed,false);
    assert.equal(f.tx(physicalAdmission(issued.bearer,firstSettle)).allowed,true);
    assert.equal(f.tx(physicalAdmission(issued.bearer,firstSettle)).allowed,true);
    assert.equal(f.tx(physicalAdmission(issued.bearer,{...secondCall,kind:"office.model.settle",inputTokens:3,outputTokens:2})).allowed,true);
    const account=f.request("resources.get",{scope:f.scope,readPoint:{mode:"live"},args:{}}).data.total;
    assert.deepEqual(account.spent,{currency:"XTS",minorUnits:13});assert.equal(account.reserved.minorUnits,0);
    f.db.prepare("UPDATE orchestration_v2_projection_runs SET status='completed'").run();
    f.tx(settleOfficeNativeUsage(turn.threadId));
    assert.equal(f.db.prepare("SELECT settled FROM sobol_control_native_orders").get()?.settled,0);
    const recordTurn=f.db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,'completed',?)");
    const localUsage=normalizeClaudeTurnTokenUsage({subtype:"success",local_command:"/status",usage:{input_tokens:0,output_tokens:0}},
      true,"completed",[],{ledger:{inputTokens:3,outputTokens:2}});
    assert.deepEqual(localUsage.otherUsage,{inputTokens:3,outputTokens:2});
    recordTurn.run(turn.threadId,turn.attemptId,JSON.stringify({turnTokenUsage:localUsage}));
    f.tx(settleOfficeNativeUsage(turn.threadId));
    assert.equal(f.db.prepare("SELECT settled FROM sobol_control_native_orders").get()?.settled,0);
    recordTurn.run(turn.threadId,turn.attemptId,JSON.stringify({tokenUsage:{inputTokens:2,outputTokens:1},
      turnTokenUsage:{usageScope:"main_agent",usageStatus:"complete",hasSubagents:false,inputTokens:4,outputTokens:1}}));
    f.tx(settleOfficeNativeUsage(turn.threadId));f.tx(settleOfficeNativeUsage(turn.threadId));
    assert.equal(f.db.prepare("SELECT settled FROM sobol_control_native_orders").get()?.settled,1);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_charges WHERE settlement IS NOT NULL").get()?.n,2);
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!)),undefined);
    const settledGraph=f.tx(historicalOrgGraph(f.scope.branchId));
    assert.deepEqual(projectedUsage(holdCut),unpaid,"future settlement cannot change a historical cut");
    const charged=projectedUsage(settledGraph.at)!;
    assert.deepEqual(charged.map(u=>[u.inputTokens,u.outputTokens,u.amount.money?.minorUnits]),[[4,1,6],[3,2,7]]);
    assert.ok(charged.every(u=>u.modelId===selected&&u.runId===turn.runId&&u.turnAttempt===turn.attemptId&&
      u.sessionId===turn.sessionID&&u.goalId===row.order_id&&u.cachedInputTokens===null));
    const forecast=f.tx(forecastForOffice(settledGraph,receipt.commitSeq,{nowMs:charged[1]!.started}));
    assert.equal(forecast.goals[0]!.decision,"unknown");
    assert.equal(forecast.accounts[0]!.available.money!.minorUnits,487);
    assert.deepEqual(forecast.windows.map(w=>[w.requests,w.inputTokens,w.outputTokens]),Array(4).fill([2,7,3]));
    const detail=(readPoint:object)=>f.request("entity.get",{scope:f.scope,readPoint,args:{entityId:row.order_id}});
    const done=detail({mode:"live"}).data;
    assert.equal(done.entity.executionState,"completed");assert.equal(done.metrics.tokens,10);
    assert.equal(done.entity.runtimeId,turn.threadId);assert.equal(done.entity.nativeSessionId,turn.sessionID);
    assert.equal(done.links[0].ref,turn.threadId);
    f.db.prepare("UPDATE orchestration_v2_projection_run_attempts SET status='completed'").run();
    const graph=()=>f.tx(historicalOrgGraph(f.scope.branchId));
    assert.throws(()=>f.tx(requireOfficeHostQuiescence(graph())),/terminal native attempts/);
    f.tx(attachNativeWorkspace(turn.threadId,{tree:"e".repeat(40),results:[{name:"results/answer.txt",oid:"b".repeat(40)}]}));
    assert.equal(graph().nodes.get(String(row.workspace_key))?.state,"sealed");
    assert.ok([...graph().nodes.values()].some(v=>v.kind==="artifact" && v.refs[0]?.kind==="artifact" && v.refs[0]?.oid==="b".repeat(40)));
    f.tx(requireOfficeHostQuiescence(graph()));
    const before=detail({mode:"at",branchId:f.scope.branchId,commitSeq:receipt.commitSeq}).data;
    assert.equal(before.entity.nativeSessionId,null);assert.equal(before.metrics.tokens,null);
    const current=()=>({policyRevision:Number(f.db.prepare("SELECT policy FROM sobol_control_authority").get()?.policy),
      branchRevision:graph().at,activationGeneration:Number(f.db.prepare("SELECT generation FROM sobol_control_branches WHERE branch=?").get(f.scope.branchId)?.generation)});
    const pause=f.request("scope.pause",{scope:f.scope,requestId:randomUUID(),expected:current(),args:{reason:"Review the original attempt."}});
    assert.equal(pause.status,"succeeded");
    const next={scope:f.scope,requestId:randomUUID(),expected:current(),args:{reason:"Apply signed independent feedback."}};
    assert.equal(f.request("scope.resume",next).status,"rejected");
    const qualified={marker:"verified-test-marker",report:"canonical signed feedback",assets:[{name:"review.png",oid:"f".repeat(40),mediaType:"image/png"}]};
    const originalRepair={...next,requestId:randomUUID()};
    const resumed=f.request("scope.resume",originalRepair,{
      repair:function*(_g,_order,prior){return prior===turn.threadId?qualified:null;},
      plan:()=>({planVersion:2,planRef:{id:"plan",digest:"sha256:"+"0".repeat(64)},steps:[{id:"implement",status:"pending"}]}),
    });
    assert.equal(resumed.status,"accepted");
    const retry=f.db.prepare("SELECT * FROM sobol_control_native_orders WHERE previous_thread=?").get(turn.threadId)!;
    assert.equal(retry.order_id,row.order_id);assert.notEqual(retry.thread,row.thread);
    assert.equal(retry.tree_oid,"e".repeat(40));assert.equal(retry.repair_marker,qualified.marker);
    assert.equal(JSON.parse(String(retry.prompt)).repair.report,qualified.report);
    assert.equal(JSON.parse(String(retry.prompt)).plan.steps[0].id,"implement");
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_opening").get()?.n,1);
    // Cancel preparation before it can dispatch. Only a fresh intent with
    // the same retained rejection can take over the unique queue claim.
    const fresh=()=>({...next,requestId:randomUUID(),expected:current()});
    const retryWith=(input:typeof next,data=qualified)=>f.request("scope.resume",input,{
      repair:function*(_g,_order,prior){return prior===turn.threadId?data:null;},
    });
    assert.equal(f.request("scope.pause",fresh()).status,"succeeded");
    const cancelled=retryWith(originalRepair);
    assert.equal(cancelled.status,"failed");
    assert.equal(retryWith(fresh(),{...qualified,report:"changed"}).status,"rejected");
    const replacement=fresh(),issuedAgain=retryWith(replacement);
    assert.equal(issuedAgain.status,"accepted");
    assert.deepEqual(retryWith(replacement),issuedAgain);
    assert.deepEqual(retryWith(originalRepair),cancelled);
    const old=f.db.prepare("SELECT * FROM sobol_control_native_orders WHERE thread=?").get(String(retry.thread))!;
    assert.equal(old.repair_marker,null);
    assert.equal(old.repair_evidence,retry.repair_evidence);
    assert.equal(old.prompt,retry.prompt);
    const live=f.db.prepare("SELECT * FROM sobol_control_native_orders WHERE repair_marker=?").all(qualified.marker);
    assert.equal(live.length,1);
    assert.equal(live[0]!.activation,issuedAgain.operationId);
    // After preparation there can be an ambiguous send. Fail closed even
    // when the submission acknowledgement and attempt are still absent.
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1 WHERE activation=?").run(issuedAgain.operationId);
    assert.equal(f.request("scope.pause",fresh()).status,"succeeded");
    assert.equal(retryWith(fresh()).status,"rejected");
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_native_orders WHERE repair_marker=?").get(qualified.marker)?.n,1);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_charges").get()?.n,2);
  }finally{f.db.close();}
});

for(const outcome of ["refused","cancelled","partial"] as const)
test("trace closes only unstarted work when a ready activation stops: "+outcome,()=>{
  const f=fixture();
  try{
    const sibling=f.request("workOrder.create",{...f.resume(f.fund()),args:{
      title:"Second",description:"Separate assignment",priority:"normal",assigneeId:null,parentWorkOrderId:null,
      criteria:{kind:"draft",draft:{items:[{id:"check",description:"Report",verification:{kind:"test",instruction:"Read."},required:true}]}}}});
    const input=f.resume(sibling.branchRevision),accepted=f.request("scope.resume",input);
    assert.equal(accepted.status,"accepted");
    f.db.exec("UPDATE sobol_control_native_orders SET prepared=1");
    f.tx(releasePreparedActivation(accepted.operationId,catalog));
    const issued=f.request("scope.resume",input);
    const states=(cut:number)=>f.tx(orderObservationsAt(f.scope.branchId,cut));
    assert.equal(issued.phase,"ready");
    const original=states(issued.commitSeq);
    assert.equal(original.size,2);
    assert.ok([...original.values()].every(o=>o.state==="ready"));
    const {row,turn}=f.job(f.work.resultRef.id);
    if(outcome==="partial")f.tx(admitOfficeNativeTurn(turn));
    const activation=f.db.prepare("SELECT * FROM sobol_control_activations WHERE id=?").get(accepted.operationId)!;
    assert.equal(activation.status,"ready");
    if(outcome==="cancelled"){
      const pause=f.resume(f.tx(historicalOrgGraph(f.scope.branchId)).at);
      pause.expected.activationGeneration=Number(f.db.prepare("SELECT generation FROM sobol_control_branches WHERE branch=?").get(f.scope.branchId)!.generation);
      assert.equal(f.request("scope.pause",pause).status,"succeeded");
    }else f.tx(failPendingActivation(activation,"TEMPORARILY_UNAVAILABLE"));
    const receipt=f.request("scope.resume",input),latest=states(receipt.commitSeq);
    assert.equal(receipt.status,outcome==="partial"?"unknown":"failed");
    assert.equal(latest.size,2);
    for(const [key,previous] of original){
      const current=latest.get(key)!;
      assert.equal(current.thread,previous.thread);
      const started=outcome==="partial" && current.thread===row.thread;
      assert.equal(current.state,started?"running":outcome==="cancelled"?"paused":"failed");
      assert.ok(current.seq>previous.seq && current.seq<receipt.commitSeq);
    }
    assert.deepEqual(states(issued.commitSeq),original);
    assert.deepEqual(f.request("scope.resume",input),receipt);
    assert.deepEqual(states(Number.MAX_SAFE_INTEGER),latest);
  }finally{f.db.close();}
});

test("continuing a ready queue requires the pending profile, never a settled sibling's old profile",()=>{
  const alternate={instanceId:"other-instance",model:"local-catalog/lab-model-v43"};
  const alternateId=nativeSelectionId(alternate);
  const both=new Map(catalog).set(alternateId,alternate);
  const f=fixture(false,":memory:",both);
  try{
    const sibling=f.request("workOrder.create",{...f.resume(f.fund()),args:{
      title:"Second",description:"Another eligible profile",priority:"normal",assigneeId:null,parentWorkOrderId:null,
      criteria:{kind:"draft",draft:{items:[{id:"check",description:"Report",verification:{kind:"test",instruction:"Read."},required:true}]}}}});
    const receipt=f.request("scope.resume",f.resume(sibling.branchRevision),{
      preferred:function*(){return new Map([[sibling.resultRef.id,alternateId]]);}});
    assert.equal(receipt.status,"accepted");
    const rows=f.db.prepare("SELECT order_id,thread,model_id FROM sobol_control_native_orders ORDER BY thread").all();
    assert.equal(rows.length,2);
    const [first,second]=rows;
    assert.notEqual(first!.model_id,second!.model_id);
    const onlyFirst=new Map(both),onlySecond=new Map(both);
    onlyFirst.delete(String(second!.model_id));onlySecond.delete(String(first!.model_id));
    f.db.exec("UPDATE sobol_control_native_orders SET prepared=1");
    assert.throws(()=>f.tx(releasePreparedActivation(receipt.operationId,onlySecond)),/model is unavailable/);
    f.tx(releasePreparedActivation(receipt.operationId,both));
    const {row,turn:base}=f.job(String(first!.order_id));
    const turn={...base,model:String(row.model),providerInstanceId:String(row.instance)};
    f.tx(admitOfficeNativeTurn(turn));
    f.tx(chargeOfficeAttempt(String(row.order_id),turn.attemptId,"reserve"));
    assert.equal(f.tx(readActivation(receipt.operationId,onlySecond)),null);
    f.db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'completed',?)")
      .run(turn.threadId,turn.runId,JSON.stringify({userMessageId:turn.nativeMessageId}));
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,'completed',?)")
      .run(turn.threadId,turn.attemptId,JSON.stringify({turnTokenUsage:{
        usageScope:"main_agent",usageStatus:"complete",hasSubagents:false,inputTokens:4,outputTokens:1}}));
    assert.deepEqual(f.tx(settleOfficeNativeUsage(turn.threadId)),{operation:receipt.operationId,thread:second!.thread});
    assert.throws(()=>f.tx(readActivation(receipt.operationId,onlyFirst)),/model is unavailable/);
    const ready=f.tx(readActivation(receipt.operationId,onlySecond));
    assert.deepEqual(ready?.jobs.filter(j=>!j.settled).map(j=>j.thread),[second!.thread]);
    assert.throws(()=>f.tx(admitOfficeNativeTurn(turn)),/no current issued/);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_charges").get()?.n,1);
  }finally{f.db.close();}
});

test("the pending automatic sibling keeps its issued profile but must still satisfy the current forecast",()=>{
  const f=fixture(true);
  try{
    const graph=()=>f.tx(historicalOrgGraph(f.scope.branchId));
    const memberId=f.request("organization.get",{scope:f.scope,readPoint:{mode:"live"},args:{}}).data.advisorId;
    const modelId=nativeSelectionId(selection);
    const sibling=f.request("workOrder.create",{...f.resume(f.fund()),args:{
      title:"Peer",description:"Another goal",priority:"urgent",assigneeId:memberId,parentWorkOrderId:null,
      criteria:{kind:"draft",draft:{items:[{id:"check",description:"Result",verification:{kind:"test",instruction:"Verify."},required:true}]}}}});
    assert.equal(sibling.status,"succeeded");
    for(const mode of [{},{automatic:true}]){
      const {intent,automatic}=ownerProfileAction({...f.resume(graph().at),args:{entityId:memberId,modelId,...mode}});
      assert.equal(f.request("branch.configure",intent,{ownerProfile:true,automatic}).status,"succeeded");
    }
    const pick={modelId,memberId,expiresAtMs:Date.now()+60000,examDigest:"a".repeat(64)};
    const captured:Array<[string,string|null][]>=[];
    const preferred:RoutePlan=function*(_g,batch){
      captured.push([...batch]);
      return new Map([...batch.keys()].map(id=>[id,pick]));
    };
    const receipt=f.request("scope.resume",f.resume(graph().at),{preferred});
    assert.equal(receipt.status,"accepted");
    f.db.exec("UPDATE sobol_control_native_orders SET prepared=1");
    f.tx(releasePreparedActivation(receipt.operationId,catalog,undefined,undefined,preferred));
    const {jobs}=f.tx(readActivation(receipt.operationId,catalog,undefined,undefined,preferred))!;
    assert.equal(jobs.length,2);
    assert.ok(captured.length===3&&captured.every(batch=>batch.length===2&&batch.every(([,model])=>model===null)));
    const {row,turn}=f.job(String(jobs[0]!.order_id));
    f.tx(admitOfficeNativeTurn(turn));
    f.tx(chargeOfficeAttempt(String(row.order_id),turn.attemptId,"reserve"));
    f.db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'completed',?)")
      .run(turn.threadId,turn.runId,JSON.stringify({userMessageId:turn.nativeMessageId}));
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,'completed',?)")
      .run(turn.threadId,turn.attemptId,JSON.stringify({turnTokenUsage:{
        usageScope:"main_agent",usageStatus:"complete",hasSubagents:false,inputTokens:4,outputTokens:1}}));
    assert.deepEqual(f.tx(settleOfficeNativeUsage(turn.threadId)),{operation:receipt.operationId,thread:jobs[1]!.thread});
    const read=(route:RoutePlan)=>f.tx(readActivation(receipt.operationId,catalog,undefined,undefined,route));
    assert.throws(()=>read(function*(){return new Map();}),/current, measured/);
    assert.deepEqual(read(preferred)?.jobs.filter(j=>!j.settled).map(j=>j.thread),[jobs[1]!.thread]);
    assert.deepEqual(captured.at(-1),[[jobs[1]!.order_id,modelId]]);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_charges").get()?.n,1);
  }finally{f.db.close();}
});

function completionFixture(model=selection,verified=new Set<string>()){
  const dir=mkdtempSync(join(tmpdir(),"sobol-wake-")),filename=join(dir,"test.sqlite");
  const models=new Map([[nativeSelectionId(model),model]]);
  const f=fixture(false,filename,models,model);
  try{
    const sibling=f.request("workOrder.create",{...f.resume(f.fund()),args:{
      title:"Second",description:"Independent next item",priority:"normal",assigneeId:null,parentWorkOrderId:null,
      criteria:{kind:"draft",draft:{items:[{id:"check",description:"Report",verification:{kind:"test",instruction:"Read."},required:true}]}}}});
    const receipt=f.request("scope.resume",f.resume(sibling.branchRevision));
    const pending=f.db.prepare("SELECT thread,order_id FROM sobol_control_native_orders ORDER BY thread").all();
    assert.equal(pending.length,2);
    const {turn}=f.job(String(pending[0]!.order_id));
    f.db.exec("UPDATE sobol_control_native_orders SET prepared=1");
    f.tx(releasePreparedActivation(receipt.operationId,models));
    f.tx(admitOfficeNativeTurn(turn));
    f.db.prepare("INSERT INTO orchestration_v2_projection_threads VALUES (?,?,NULL,NULL)").run(turn.threadId,turn.providerThreadId);
    f.db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'running',?)").run(turn.threadId,turn.runId,JSON.stringify({activeAttemptId:turn.attemptId}));
    f.db.prepare("INSERT INTO orchestration_v2_projection_run_attempts VALUES (?,?,?,?,'running')").run(turn.threadId,turn.runId,turn.attemptId,turn.providerThreadId);
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?,?,'active',NULL,?,?)").run(turn.threadId,turn.providerThreadId,turn.t3ProviderSessionId!,
      JSON.stringify({providerInstanceId:turn.providerInstanceId,nativeThreadRef:{strength:"strong",nativeId:turn.sessionID}}));
    const issued=f.tx(issuePhysicalGrant(turn.threadId,turn.attemptId));
    const packet={kind:"office.model.reserve",rootSession:turn.sessionID,sessionID:turn.sessionID,model:turn.model,
      logicalID:randomUUID(),attemptID:randomUUID(),requestKind:"primary",maxInputTokens:16,maxOutputTokens:8,
      maxWallMs:10_000,bodyDigest:"c".repeat(64),turnAttempt:turn.attemptId,endpoint:"http://127.0.0.1:4387/v1/chat/completions"};
    assert.equal(f.tx(physicalAdmission(issued.bearer,packet)).allowed,true);
    const close={...packet,kind:"office.model.settle",inputTokens:4,outputTokens:1};
    return {dir,filename,f,receipt,pending,turn,issued,close,packet};
  }catch(error){f.db.close();rmSync(dir,{recursive:true,force:true});throw error;}
}

for(const fault of ["callback","outbox","still-running","unknown-cost","paused","replaced","claimed"])
test("native completion deadline while "+fault,async()=>{
  const {dir,filename,f,receipt,pending,turn,issued,close}=completionFixture();
  try{
    if(fault!=="unknown-cost")assert.equal(f.tx(physicalAdmission(issued.bearer,close)).allowed,true);
    if(fault==="paused"){
      const expected={policyRevision:1,activationGeneration:1,branchRevision:f.tx(historicalOrgGraph(f.scope.branchId)).at};
      assert.equal(f.request("scope.pause",{...f.resume(0),expected}).status,"succeeded");
    }
    if(fault==="replaced")f.db.exec("UPDATE sobol_control_branches SET generation=generation+1");
    const now=Date.now();
    f.db.exec(`CREATE TABLE orchestration_v2_effect_outbox(effect_id PRIMARY KEY,command_id,thread_id,effect_type,
        payload_json,status,attempt_count,available_at,created_at,updated_at);
        ALTER TABLE orchestration_v2_projection_runs ADD COLUMN completed_at TEXT`);
    const status=fault==="still-running"?"running":"completed";
    f.db.prepare("UPDATE orchestration_v2_projection_runs SET status=?,completed_at=?").run(status,new Date(now).toISOString());
    f.db.prepare("UPDATE orchestration_v2_projection_run_attempts SET status=?").run(status);
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,?,?)")
      .run(turn.threadId,turn.attemptId,status,JSON.stringify({turnTokenUsage:{usageScope:"main_agent",
        usageStatus:"complete",hasSubagents:false,inputTokens:4,outputTokens:1}}));
    if(fault==="outbox"||fault==="claimed"){
      assert.equal(f.tx(settleOfficeNativeUsage(turn.threadId))?.thread,pending[1]!.thread);
      if(fault==="claimed")f.db.prepare("INSERT INTO orchestration_v2_effect_outbox(effect_id,status) VALUES (?,'failed')")
        .run("sobol.activate.after."+turn.threadId);
    }
    const poll=(elapsed:number)=>Effect.runPromise(Effect.gen(function*(){
      const sql=yield* SqlClient.SqlClient, outbox=yield* EffectOutboxV2;
      yield* recoverOfficeCompletions(sql,outbox,now+elapsed);
    }).pipe(Effect.provide(outboxLayer),Effect.provide(NodeSqlite.layer({filename}))));
    const wakes=()=>f.db.prepare("SELECT effect_id,thread_id,command_id FROM orchestration_v2_effect_outbox WHERE effect_type='sobol.scope.activate'")
      .all().map(row=>({...row}));
    await poll(completionGraceMs-100);
    assert.deepEqual(wakes(),[]);
    await poll(completionGraceMs);await poll(completionGraceMs*2);
    const resumes=fault==="callback"||fault==="outbox";
    assert.deepEqual(wakes(),resumes?[{effect_id:"sobol.activate.after."+turn.threadId,
      thread_id:pending[1]!.thread,command_id:receipt.operationId}]:[]);
    if(resumes){
      assert.equal(f.tx(settleOfficeNativeUsage(turn.threadId)),undefined);
      assert.equal(f.db.prepare("SELECT count(*) n FROM orchestration_v2_effect_outbox WHERE effect_type='sobol.order.seal'").get()?.n,1);
    }
    assert.equal(f.db.prepare("SELECT count(*) n FROM sobol_control_charges").get()?.n,1);
    if(fault==="unknown-cost")assert.equal(f.db.prepare("SELECT settlement FROM sobol_control_charges").get()?.settlement,null);
  }finally{f.db.close();rmSync(dir,{recursive:true,force:true});}
});

for(const arrival of ["before","after","cancelled","paused","aggregate","conflict"])
test("one next-order wake only when terminal usage reconciles, provider settlement "+arrival,async()=>{
  const {dir,filename,f,receipt,pending,turn,issued,close}=completionFixture();
  try{
    if(arrival==="before")assert.equal(f.tx(physicalAdmission(issued.bearer,close)).allowed,true);
    if(arrival==="paused"){
      const expected={policyRevision:1,activationGeneration:1,branchRevision:f.tx(historicalOrgGraph(f.scope.branchId)).at};
      assert.equal(f.request("scope.pause",{...f.resume(0),expected}).status,"succeeded");
    }
    const aggregate=arrival==="aggregate" || arrival==="conflict";
    const status=aggregate?"completed":arrival==="cancelled"?"cancelled":"interrupted";
    f.db.prepare("UPDATE orchestration_v2_projection_runs SET status=?").run(status);
    f.db.prepare("UPDATE orchestration_v2_projection_run_attempts SET status=?").run(status);
    f.db.exec(`CREATE TABLE orchestration_v2_effect_outbox(effect_id PRIMARY KEY,command_id,thread_id,effect_type,
        payload_json,status,attempt_count,available_at,created_at,updated_at)`);
    const usage=aggregate?{turnTokenUsage:{usageScope:"main_agent",usageStatus:"complete",hasSubagents:false,
      inputTokens:arrival==="conflict"?5:4,outputTokens:1}}:{};
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,?,?)")
      .run(turn.threadId,turn.attemptId,status,JSON.stringify(usage));
    assert.deepEqual(f.tx(settleOfficeNativeUsage(turn.threadId)),arrival==="before"
      ? {thread:pending[1]!.thread,operation:receipt.operationId}:undefined);
    const closeAgain=Effect.gen(function*(){
      const sql=yield* SqlClient.SqlClient;
      return yield* admitNativePhysical(sql,"Bearer "+issued.bearer,close);
    });
    const sqlite=NodeSqlite.layer({filename});
    const lateWake=arrival==="after" || arrival==="cancelled" || arrival==="aggregate";
    if(aggregate)assert.equal(f.db.prepare("SELECT usage_problem FROM sobol_control_native_orders WHERE thread=?")
      .get(turn.threadId)?.usage_problem,"OUTCOME_UNKNOWN");
    if(lateWake){
      // Losing the queue must not silently commit a settlement without its wake.
      assert.equal((await Effect.runPromise(closeAgain.pipe(Effect.provide(sqlite)))).allowed,false);
      assert.equal(f.db.prepare("SELECT settlement FROM sobol_control_charges").get()?.settlement,null);
    }
    for(let i=0;i<2;i++){
      const reply=await Effect.runPromise(closeAgain.pipe(Effect.provide(outboxLayer),Effect.provide(sqlite)));
      assert.equal(reply.allowed,true);
      assert.ok(!("thread" in reply));
    }
    assert.equal(f.tx(settleOfficeNativeUsage(turn.threadId)),undefined);
    const graph=f.tx(historicalOrgGraph(f.scope.branchId));
    const cut=Number(f.db.prepare("SELECT MAX(seq) AS seq FROM sobol_control_commits").get()!.seq);
    const [key,observation]=[...f.tx(orderObservationsAt(graph.branch,cut))].find(([,o])=>o.thread===turn.threadId)!;
    assert.equal(observation.state,aggregate?"completed":"paused");
    const workOrderId=instanceId(graph.namespace,key);
    const trace=[{workOrderId,threadId:turn.threadId,modelId:observation.modelId,runId:turn.runId,
      attemptId:turn.attemptId,status:observation.state,evidence:observation.evidence}];
    const continuation=(mode:"OFF"|"FLAG_ONLY"|"ACTIVE",accepted=false)=>f.tx(officeSignals(graph,cut,trace,[],mode,
      accepted?{accepted:new Map([[key,{artifactKey:"reviewed",oid:"held",eventId:"accepted"}]]),rejected:new Set(),stale:new Set()}:undefined))
      .filter(s=>s.kind==="continuation").map(s=>[s.workOrderId,s.status]);
    const expectedFlag=!aggregate && arrival!=="paused"?[[workOrderId,"flagged"]]:[];
    assert.deepEqual(continuation("FLAG_ONLY"),expectedFlag);
    assert.deepEqual(continuation("ACTIVE"),expectedFlag);
    assert.deepEqual(continuation("ACTIVE",true),[]);
    assert.deepEqual(continuation("OFF"),[]);
    const wakes=f.db.prepare("SELECT effect_id,thread_id,command_id,effect_type FROM orchestration_v2_effect_outbox").all();
    assert.deepEqual(wakes.map(w=>({...w})),lateWake?[{effect_id:"sobol.activate.after."+turn.threadId,
      thread_id:pending[1]!.thread,command_id:receipt.operationId,effect_type:"sobol.scope.activate"}]:[]);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_native_orders WHERE settled=1").get()?.n,arrival==="conflict"?0:1);
    assert.equal(f.db.prepare("SELECT usage_problem FROM sobol_control_native_orders WHERE thread=?")
      .get(turn.threadId)?.usage_problem,arrival==="conflict"?"OUTCOME_UNKNOWN":null);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_charge_evidence WHERE action='settle'").get()?.n,1);
  }finally{f.db.close();rmSync(dir,{recursive:true,force:true});}
});

test("incomplete and over-budget historical turn telemetry preserves the outstanding pre-migration reservation",()=>{
  const f=fixture();
  try{
    const receipt=f.request("scope.resume",f.resume(f.fund())),{turn}=f.job();
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1").run();
    f.tx(releasePreparedActivation(receipt.operationId,catalog));
    f.tx(admitOfficeNativeTurn(turn));
    // A running turn from a pre-151 installation has its original turn-level reserve.
    f.tx(chargeOfficeAttempt(String(f.job().row.order_id),turn.attemptId,"reserve"));
    f.db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'completed',?)").run(turn.threadId,turn.runId,JSON.stringify({userMessageId:turn.nativeMessageId}));
    const telemetry=(status:string,tokens:number)=>JSON.stringify({turnTokenUsage:{usageScope:"main_agent",usageStatus:status,hasSubagents:false,inputTokens:tokens,outputTokens:1}});
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,'completed',?)").run(turn.threadId,turn.attemptId,telemetry("partial",16));
    f.tx(settleOfficeNativeUsage(turn.threadId));
    assert.equal(f.db.prepare("SELECT settled FROM sobol_control_native_orders").get()?.settled,0);
    f.db.prepare("UPDATE orchestration_v2_projection_provider_turns SET payload_json=?").run(telemetry("complete",750));
    f.tx(settleOfficeNativeUsage(turn.threadId));
    const job=f.db.prepare("SELECT attempt,settled,usage_problem FROM sobol_control_native_orders").get()!;
    assert.equal(job.attempt,turn.attemptId);assert.equal(job.settled,0);assert.ok(job.usage_problem);
    const wallet=f.db.prepare("SELECT hold,settlement FROM sobol_control_charges WHERE attempt=?").get(turn.attemptId)!;
    assert.equal(JSON.parse(String(wallet.hold)).tokens,500);assert.equal(wallet.settlement,null);
    assert.equal(f.db.prepare("SELECT status FROM orchestration_v2_projection_runs WHERE run_id=?").get(turn.runId)?.status,"completed");
    assert.equal(JSON.parse(String(f.db.prepare("SELECT body FROM sobol_control_native_observations ORDER BY seq DESC LIMIT 1").get()?.body)).tokens,751);
    // A completed local command can still carry measured model work outside its main agent.
    const normalized=normalizeClaudeTurnTokenUsage({subtype:"success",local_command:"/status",usage:{input_tokens:0,output_tokens:0}},
      true,"completed",[],{ledger:{inputTokens:34,outputTokens:10}});
    assert.equal(normalized.usageStatus,"complete");
    assert.equal(normalized.localCommand,true);
    const updateUsage=f.db.prepare("UPDATE orchestration_v2_projection_provider_turns SET payload_json=?");
    for(const invalid of [{...normalized,otherUsage:{inputTokens:-1,outputTokens:10}},{...normalized,localCommand:"true"}]){
      updateUsage.run(JSON.stringify({turnTokenUsage:invalid}));
      f.tx(settleOfficeNativeUsage(turn.threadId));
      assert.equal(f.db.prepare("SELECT settlement FROM sobol_control_charges WHERE attempt=?").get(turn.attemptId)?.settlement,null);
    }
    updateUsage.run(JSON.stringify({turnTokenUsage:normalized}));
    f.tx(settleOfficeNativeUsage(turn.threadId));
    const settled=f.db.prepare("SELECT settlement FROM sobol_control_charges WHERE attempt=?").get(turn.attemptId)!;
    assert.deepEqual(JSON.parse(String(settled.settlement)),[34,10]);
    assert.equal(f.db.prepare("SELECT settled FROM sobol_control_native_orders").get()?.settled,1);
  }finally{f.db.close();}
});

test("owner-scoped input import binds the exact paused order and preserves a retry",()=>{
  const f=fixture();
  try {
    const body={op:"control.stageInput",requestId:randomUUID(),scope:f.scope,
      expected:{branchRevision:f.work.branchRevision,activationGeneration:0,policyRevision:1},workOrderId:f.work.resultRef.id,
      files:[{path:"app.mjs",contentBase64:Buffer.from("export const x = 2;").toString("base64"),executable:false}]};
    const cmd=parseStageInput(body),snapshot={tree:"d".repeat(40),results:[{name:"app.mjs",oid:"e".repeat(40)}]};
    const first=f.tx(commitStageInput("owner",cmd,snapshot));
    assert.deepEqual(f.tx(commitStageInput("owner",cmd,snapshot)),first);
    assert.throws(()=>f.tx(commitStageInput("unregistered",cmd,snapshot)),/expired or revoked/);
    assert.throws(()=>parseStageInput({...body,files:[{...body.files[0],path:"../escape"}]}),/Invalid native input/);
    const g=f.tx(historicalOrgGraph(f.scope.branchId));
    assert.ok([...g.nodes.values()].some(e=>e.kind==="artifact"&&e.state==="input"&&e.refs[0]?.oid===snapshot.results[0]!.oid));
    const preview={runtime:"node",entry:"app.mjs",args:["/state/score.json","41073"],url:"http://127.0.0.1:41073/"};
    const enrolled={...body,purpose:"managed-work-plan",workerPreview:preview};
    assert.deepEqual(parseStageInput(enrolled).preview,preview);
    assert.notEqual(parseStageInput(enrolled).digest,cmd.digest);
    assert.throws(()=>f.tx(commitStageInput("owner",parseStageInput(enrolled),snapshot)),/another digest/);
    for(const url of ["http://localhost:41073/","http://127.0.0.1:80/","http://127.0.0.1:41073/?redirect=1","https://127.0.0.1:41073/"])
      assert.throws(()=>parseStageInput({...enrolled,workerPreview:{...preview,url}}),/worker.*loopback/);
    assert.throws(()=>parseStageInput({...enrolled,workerPreview:{...preview,entry:"not-staged.mjs"}}),/Invalid worker preview/);
    assert.throws(()=>parseStageInput({...enrolled,purpose:undefined}),/enrolled producer/);
  }finally{f.db.close();}
});

for(const stop of ["regular","completed","pause-work","pause-organization","legacy-pause","unpublished-cycle","retired"] as const)test(
  stop==="regular" ? "a regular native order cannot receive an advisor grant over a neighboring module" :
  "live canonical advisor keeps its exact grant after disjoint owner work, until "+stop,()=>{
  const assigned=stop!=="regular",f=fixture(assigned);
  try {
    for(const ddl of officeBranchSchema)f.db.exec(ddl);
    f.fund();
    const owner={channel:"office" as const,sessionId:"owner"};
    const live=(scope:Scope,args:object={})=>({scope,readPoint:{mode:"live"},args});
    const expected=(s:Scope)=>({branchRevision:f.tx(historicalOrgGraph(s.branchId)).at,
      policyRevision:Number(f.db.prepare("SELECT policy FROM sobol_control_authority").get()!.policy),
      activationGeneration:Number(f.db.prepare("SELECT generation FROM sobol_control_branches WHERE branch=?").get(s.branchId)!.generation)});
    const envelope=(s:Scope,args:object)=>({scope:s,requestId:randomUUID(),expected:expected(s),args});
    const advisor=f.request("organization.get",live(f.scope)).data.advisorId;
    const createModule=(name:string)=>f.request("structure.change",envelope(f.scope,{action:"create_module",
      parentId:f.request("organization.get",live(f.scope)).data.entities.find((e:{parentId:string|null})=>e.parentId===null).id,
      guardianId:advisor,name})).resultRef.id;
    const research={...f.scope,rootId:createModule("Research")},sibling={...f.scope,rootId:createModule("Product")};
    const funded=()=>[...f.tx(historicalOrgGraph(f.scope.branchId)).nodes.values()].find(e=>e.kind==="budget"&&e.state==="funded")!;
    const base=JSON.parse(funded().text!).officeBudget,graph=f.tx(historicalOrgGraph(f.scope.branchId));
    const stored=f.request("budget.allocate",envelope(f.scope,{sourceScope:f.scope,targetScope:research,sourceBudgetId:instanceId(graph.namespace,base.key),
      sourceBudgetRevision:base.revision,targetExpected:expected(research),amount:{tokens:50,money:null,wallTimeMs:null}}));
    assert.equal(stored.status,"succeeded");
    const readPoint=f.request("organization.get",live(research)).readPoint;
    const checkpoint=f.request("checkpoint.create",envelope(research,{fromReadPoint:{mode:"at",branchId:research.branchId,commitSeq:readPoint.commitSeq},
      continuation:"portable",label:"Authorized research module",closureRequired:true}));
    assert.equal(checkpoint.status,"succeeded");
    const newOrder=(module:Scope,title:string)=>{
      const created=f.request("workOrder.create",envelope(module,{title,description:"Independent main branch task",priority:"normal",
        assigneeId:null,parentWorkOrderId:null,criteria:{kind:"draft",draft:{items:[{id:"check",description:"Inspect",
          verification:{kind:"test",instruction:"Inspect a fixture."},required:true}]}}}));
      assert.equal(created.status,"succeeded");
      return {...f.scope,rootId:created.resultRef.id,extent:"self" as const};
    };
    const advance=(op:"scope.pause"|"scope.resume",at:Scope)=>f.request(op,envelope(at,{reason:"Independently selected owner work"}));
    const release=(receipt:{operationId:string;status:string})=>{
      assert.equal(receipt.status,"accepted");
      const prepared=f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1 WHERE activation=?").run(receipt.operationId);
      assert.equal(prepared.changes,1);
      f.tx(releasePreparedActivation(receipt.operationId,catalog));
    };
    const independentScope=newOrder(sibling,"Evaluate the main product");
    const ownScope={...f.scope,rootId:f.work.resultRef.id,extent:"self" as const};
    const warm=newOrder(sibling,"Initial product work");
    assert.equal(advance("scope.pause",independentScope).status,"succeeded");
    assert.equal(advance("scope.pause",ownScope).status,"succeeded");
    release(advance("scope.resume",f.scope));
    const first=f.job(warm.rootId).turn;
    f.tx(admitOfficeNativeTurn({...first,runId:"warm-run",attemptId:"warm-attempt",providerThreadId:"warm-provider-thread",
      sessionID:"warm-engine",mcpCredentialId:"warm-credential",t3ProviderSessionId:"warm-provider-session"}));
    const issuing=advance("scope.resume",ownScope),{turn}=f.job(ownScope.rootId);
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1").run();
    f.tx(releasePreparedActivation(issuing.operationId,catalog));
    f.tx(admitOfficeNativeTurn(turn));
    f.db.prepare("INSERT INTO orchestration_v2_projection_threads VALUES (?,?,NULL,NULL)").run(turn.threadId,turn.providerThreadId);
    f.db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'running',?)").run(turn.threadId,turn.runId,JSON.stringify({activeAttemptId:turn.attemptId}));
    f.db.prepare("INSERT INTO orchestration_v2_projection_run_attempts VALUES (?,?,?,?,'running')").run(turn.threadId,turn.runId,turn.attemptId,turn.providerThreadId);
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?,?,'active',NULL,?,?)").run(turn.threadId,turn.providerThreadId,turn.t3ProviderSessionId!,
      JSON.stringify({providerInstanceId:turn.providerInstanceId,nativeThreadRef:{strength:"strong",nativeId:turn.sessionID}}));
    const caller={channel:"mcp" as const,threadId:turn.threadId,providerInstanceId:turn.providerInstanceId,registryCredentialId:turn.mcpCredentialId!};
    const selector={threadId:turn.threadId,providerInstanceId:turn.providerInstanceId,providerSessionId:turn.t3ProviderSessionId};
    const provision=(op:string,s:Scope,permissions:string[])=>f.tx(provisionProgram("owner",{op,scope:s,requestId:randomUUID(),target:selector,
      expected:{policyRevision:expected(s).policyRevision},permissions},new Set(catalog.keys())));
    const command=(op:Parameters<typeof officeProgram>[1],args:unknown,who:typeof caller|typeof owner=caller)=>
      JSON.parse(JSON.stringify(f.tx(officeProgram(who,op,args,catalog))));
    const denied=(op:()=>unknown)=>assert.throws(op,(err:unknown)=>(err as {code?:string}).code==="FORBIDDEN");
    denied(()=>command("events.read",live(research)));
    denied(()=>provision("control.grant",f.scope,["sobol:read"]));
    denied(()=>provision("control.grant",research,[sobolOperation("result.transfer")!.neededPermission]));
    const rights=["sobol:history:read","sobol:read","sobol:branch:fork","sobol:budget:allocate"];
    if(!assigned){
      denied(()=>provision("control.grant",research,rights));
      release(advance("scope.resume",independentScope));
      assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!)),undefined);
      return;
    }
    provision("control.grant",research,rights);
    assert.ok(command("events.read",live(research)).data);
    denied(()=>command("events.read",live(sibling)));
    const fork={checkpointRef:{id:checkpoint.resultRef.id,digest:checkpoint.resultRef.digest},initialState:"paused",continuation:"portable"};
    const foreign=command("organization.create",{requestId:randomUUID(),expected:{policyRevision:expected(research).policyRevision},
      args:{name:"Independent organization",initialState:"paused",advisorDefinitionRef:{id:"other",digest:"sha256:"+"a".repeat(64)}}},owner);
    denied(()=>provision("control.grant",foreign.resultRef.scope,["sobol:read"]));
    const inherited=command("branch.fork",envelope(research,{...fork,name:"Owner sibling"}),owner).resultRef.scope;
    denied(()=>provision("control.grant",inherited,["sobol:read"]));
    const issued=command("branch.fork",envelope(research,{...fork,name:"Advisor experiment"}));
    assert.equal(issued.status,"succeeded");
    const child=issued.resultRef.scope;
    denied(()=>command("organization.get",live(child)));
    provision("control.grant",child,["sobol:read","sobol:control","sobol:budget:allocate","sobol:branch:configure",
      "sobol:model:select:"+nativeSelectionId(selection)]);
    assert.ok(command("organization.get",live(child)).data);
    denied(()=>command("scope.pause",envelope(child,{reason:"The owner did not authorize pause"})));
    assert.equal(command("branch.configure",envelope(child,{targetBranchId:child.branchId,modelId:nativeSelectionId(selection)})).status,"succeeded");
    const transfer={sourceScope:research,targetScope:child,sourceBudgetId:stored.resultRef.id,sourceBudgetRevision:1,
      targetExpected:expected(child),amount:{tokens:50,money:null,wallTimeMs:null}};
    denied(()=>command("budget.allocate",envelope(research,{...transfer,sourceBudgetId:instanceId(graph.namespace,base.key)})));
    assert.equal(command("budget.allocate",envelope(research,{...transfer,amount:{tokens:51,money:null,wallTimeMs:null}})).error.code,"INSUFFICIENT_BUDGET");
    assert.equal(command("budget.allocate",envelope(research,transfer)).status,"succeeded");
    provision("control.revoke",research,["sobol:branch:fork"]);
    denied(()=>command("organization.get",live(child)));
    provision("control.grant",research,["sobol:branch:fork"]);
    denied(()=>command("organization.get",live(child)));
    provision("control.grant",child,["sobol:read"]);
    assert.ok(command("organization.get",live(child)).data);
    const endedCut=command("organization.get",live(child)).readPoint;
    const readChild=()=>command("organization.get",{scope:child,readPoint:{mode:"at",branchId:child.branchId,commitSeq:endedCut.commitSeq},args:{}});
    assert.ok(readChild().data);
    if(stop==="unpublished-cycle"){
      const pendingBefore=expected(ownScope).activationGeneration;
      const key=parseInstanceId(ownScope.rootId)!.key;
      for(const op of ["pause","resume"] as const){
        const now=f.tx(historicalOrgGraph(f.scope.branchId));
        f.tx(orgProgram({op,branch:now.branch,request:randomUUID(),expected:now.at,root:key,scope:"self"}));
      }
      assert.equal(expected(ownScope).activationGeneration,pendingBefore);
      assert.equal(f.tx(orgAdmissionProgram(ownScope.rootId)).allowed,true);
      assert.throws(readChild,(e:unknown)=>(e as {code?:string}).code==="BINDING_STALE");
      assert.equal(f.tx(nativeOfficePhysicalActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!)),undefined);
      assert.equal(f.tx(nativeOwnerProvisioningActor(turn.threadId,turn.providerInstanceId,turn.t3ProviderSessionId!)),undefined);
      return;
    }
    release(advance("scope.resume",independentScope));
    assert.equal(f.tx(orgAdmissionProgram(independentScope.rootId)).allowed,true);
    assert.equal(f.tx(orgAdmissionProgram(ownScope.rootId)).allowed,true);
    assert.ok(readChild().data);
    const reviewer=newOrder(sibling,"Independent reviewer");
    assert.equal(advance("scope.pause",reviewer).status,"succeeded");
    assert.ok(readChild().data);
    release(advance("scope.resume",reviewer));
    assert.ok(readChild().data);
    const physical=f.tx(issuePhysicalGrant(turn.threadId,turn.attemptId));
    const reserve=()=>f.tx(physicalAdmission(physical.bearer,{kind:"office.model.reserve",attemptID:randomUUID(),logicalID:randomUUID(),
      sessionID:turn.sessionID,rootSession:turn.sessionID,model:turn.model,requestKind:"primary",bodyDigest:"a".repeat(64),
      endpoint:"http://127.0.0.1:4387/v1/chat/completions",turnAttempt:turn.attemptId,maxInputTokens:16,maxOutputTokens:8,maxWallMs:1000}));
    assert.equal(reserve().allowed,true);
    provision("control.revoke",research,["sobol:branch:fork"]);
    denied(readChild);
    provision("control.grant",research,["sobol:branch:fork"]);
    denied(readChild);
    provision("control.grant",child,["sobol:read"]);
    assert.ok(readChild().data);
    if(stop==="completed")f.db.prepare("UPDATE orchestration_v2_projection_runs SET status='completed' WHERE run_id=?").run(turn.runId);
    if(stop==="pause-work")assert.equal(advance("scope.pause",ownScope).status,"succeeded");
    if(stop==="pause-organization")assert.equal(advance("scope.pause",f.scope).status,"succeeded");
    if(stop==="legacy-pause"){
      const current=f.tx(historicalOrgGraph(f.scope.branchId));
      f.tx(orgProgram({op:"pause",branch:current.branch,request:randomUUID(),expected:current.at,root:parseInstanceId(reviewer.rootId)!.key,scope:"self"}));
      f.tx(publishNative(current.branch));
    }
    if(stop==="retired"){
      // Re-read a retained host fence; officeHostCutover.test exercises its full native creation and restart.
      f.db.prepare("INSERT INTO sobol_host_retirements VALUES(?,?,?,?,?,?,?)").run(f.scope.branchId,"retired-target","reservation",
        "manifest","seal","seal-digest","installation-owner");
    }
    const stale=(err:unknown)=>(err as {code?:string}).code==="BINDING_STALE";
    assert.throws(readChild,stale);
    f.db.exec("CREATE TABLE sobol_bindings(command_digest,generation,work_order_id,native_session_id,thread_id,provider_thread_id,run_id,attempt_id,provider_instance_id)");
    assert.throws(()=>provision("control.grant",child,["sobol:read"]),stale);
    try{assert.equal(reserve().allowed,false);}catch(error){assert.ok(stale(error));}
  } finally { f.db.close(); }
});

for(const phase of ["callback","late-payment","upgrade","missing-error"] as const)
test("OpenCode refusal reconciles only measured failure without retrying its work, "+phase,async()=>{
  const {dir,filename,f,receipt,pending,turn,issued,close,packet}=completionFixture({...selection,instanceId:"opencode"});
  try {
    const {db}=f;
    if(phase!=="late-payment"){
      assert.equal(f.tx(physicalAdmission(issued.bearer,close)).allowed,true);
      assert.throws(()=>f.tx(physicalAdmission(issued.bearer,{...packet,attemptID:randomUUID(),
        logicalID:randomUUID(),maxInputTokens:500})),/Insufficient available balance/);
    }
    const now=Date.now();
    db.exec(`
      CREATE TABLE orchestration_v2_effect_outbox(effect_id PRIMARY KEY,command_id,thread_id,effect_type,
        payload_json,status,attempt_count,available_at,created_at,updated_at);
      ALTER TABLE orchestration_v2_projection_runs ADD COLUMN completed_at TEXT;
      ALTER TABLE orchestration_v2_projection_provider_turns ADD COLUMN provider_thread_id TEXT;
      ALTER TABLE orchestration_v2_projection_provider_turns ADD COLUMN provider_turn_id TEXT;
      CREATE TABLE orchestration_v2_projection_turn_items(thread_id,run_id,provider_thread_id,provider_turn_id,type,status,payload_json);
      UPDATE orchestration_v2_projection_run_attempts SET status='failed'`);
    db.prepare("UPDATE orchestration_v2_projection_runs SET status='failed', completed_at=?").run(new Date(now).toISOString());
    db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES(?,?,'failed',?,?,'id')")
      .run(turn.threadId,turn.attemptId,JSON.stringify({turnTokenUsage:{usageScope:"main_agent",usageStatus:"partial",
        models:[turn.model],hasSubagents:false,inputTokens:4,outputTokens:1}}),turn.providerThreadId);
    const error=()=>db.prepare("INSERT INTO orchestration_v2_projection_turn_items VALUES(?,?,?,'id','error','failed',?)")
      .run(turn.threadId,turn.runId,turn.providerThreadId,JSON.stringify({failure:{
        class:"provider_error",message:"Native model admission: reserve was refused"}}));
    const interrupted=phase==="upgrade" || phase==="missing-error";
    if(!interrupted)error();
    const next={operation:receipt.operationId,thread:pending[1]!.thread};
    const settled=()=>db.prepare("SELECT settled FROM sobol_control_native_orders WHERE thread=?").get(turn.threadId)?.settled;
    assert.deepEqual(f.tx(settleOfficeNativeUsage(turn.threadId)),phase==="callback"?next:undefined);
    if(phase==="late-payment"){
      assert.equal(settled(),0);
      const wakes:unknown[]=[];
      const ack=()=>f.tx(physicalAdmission(issued.bearer,close,(_,wake)=>wakes.push(wake)));
      assert.equal(ack().allowed,true);assert.equal(ack().allowed,true);
      assert.deepEqual(wakes,[next]);
    }
    if(interrupted){
      // Earlier binaries retained the failure and its tree, then the owner paused.
      assert.equal(settled(),0);
      if(phase==="upgrade")error();
      const expected={policyRevision:1,activationGeneration:1,branchRevision:f.tx(historicalOrgGraph(f.scope.branchId)).at};
      assert.equal(f.request("scope.pause",{...f.resume(0),expected}).status,"succeeded");
      f.tx(attachNativeWorkspace(turn.threadId,{tree:"a".repeat(40),results:[]}));
      const poll=(elapsed:number)=>Effect.runPromise(Effect.gen(function*(){
        const sql=yield* SqlClient.SqlClient,outbox=yield* EffectOutboxV2;
        yield* recoverOfficeCompletions(sql,outbox,now+elapsed);
      }).pipe(Effect.provide(outboxLayer),Effect.provide(NodeSqlite.layer({filename}))));
      await poll(completionGraceMs-100);
      assert.equal(settled(),0);
      await poll(completionGraceMs);
      await poll(2*completionGraceMs);
      assert.equal(db.prepare("SELECT COUNT(*) AS n FROM orchestration_v2_effect_outbox").get()?.n,0);
      assert.equal(db.prepare("SELECT status FROM sobol_control_activations WHERE id=?").get(receipt.operationId)?.status,"cancelled");
    }
    assert.equal(settled(),phase==="missing-error"?0:1);
    assert.equal(f.tx(settleOfficeNativeUsage(turn.threadId)),undefined);
    const latest=db.prepare("SELECT body FROM sobol_control_native_observations WHERE thread=? ORDER BY seq DESC LIMIT 1").get(turn.threadId)!;
    const observed=JSON.parse(String(latest.body));
    assert.equal(observed.state,"failed");
    assert.equal(observed.tokens,phase==="missing-error"?null:5);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_charges").get()?.n,1);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_charge_evidence WHERE action='settle'").get()?.n,1);
  } finally {f.db.close();rmSync(dir,{recursive:true,force:true});}
});
test("a portable branch keeps historical native work inert and runs only the staged obligation",()=>{
  const f=fixture(false,":memory:",catalog,selection,new Set(["workspace-tree/"+"b".repeat(40),"artifact/"+"a".repeat(40)]));
  try{
    for(const ddl of officeBranchSchema)f.db.exec(ddl);
    const live=(scope:Scope)=>({scope,readPoint:{mode:"live"},args:{}});
    const expected=(s:Scope)=>({branchRevision:f.tx(historicalOrgGraph(s.branchId)).at,
      policyRevision:Number(f.db.prepare("SELECT policy FROM sobol_control_authority").get()!.policy),
      activationGeneration:Number(f.db.prepare("SELECT generation FROM sobol_control_branches WHERE branch=?").get(s.branchId)!.generation)});
    const envelope=(s:Scope,args:object)=>({scope:s,requestId:randomUUID(),expected:expected(s),args});
    f.fund();
    const source=()=>f.tx(historicalOrgGraph(f.scope.branchId));
    const key=(id:string)=>[...source().nodes.values()].find(e=>instanceId(source().namespace,e.key)===id)!.key;
    const previous=key(f.work.resultRef.id), first=randomUUID(), tree="b".repeat(40);
    f.tx(recordNativeOrderWorkspace(source(),previous,first,tree,[],true));
    f.tx(recordNativeOrderWorkspace(source(),previous,first));
    f.tx(recordNativeOrderWorkspace(source(),previous,first,tree));
    const pending=f.request("workOrder.create",envelope(f.scope,{title:"Pending",description:"Inspect a sealed input",
      priority:"normal",assigneeId:null,parentWorkOrderId:null,criteria:{kind:"draft",draft:{
        items:[{id:"check",description:"Inspect",verification:{kind:"test",instruction:"Read."},required:true}]}}}));
    const pendingKey=key(pending.resultRef.id);
    f.tx(recordNativeOrderWorkspace(source(),pendingKey,randomUUID(),tree,
      [{name:"input",oid:"a".repeat(40),digest:"sha256:"+"c".repeat(64),reviewInput:true}],true));
    const funded=[...source().nodes.values()].find(e=>e.kind==="budget"&&e.state==="funded")!;
    const budget=JSON.parse(funded.text!).officeBudget;
    const commitSeq=f.request("organization.get",live(f.scope)).readPoint.commitSeq;
    const point=f.request("checkpoint.create",envelope(f.scope,{fromReadPoint:{mode:"at",branchId:f.scope.branchId,commitSeq},
      continuation:"portable",label:"Resume pending work",closureRequired:true}));
    assert.equal(point.status,"succeeded",JSON.stringify(point.error));
    const fork=f.request("branch.fork",envelope(f.scope,{checkpointRef:{id:point.resultRef.id,digest:point.resultRef.digest},
      initialState:"paused",continuation:"portable",name:"Restored"}));
    assert.equal(fork.status,"succeeded",JSON.stringify(fork.error));
    const child=fork.resultRef.scope, graph=f.tx(historicalOrgGraph(child.branchId));
    const allocation=f.request("budget.allocate",envelope(f.scope,{sourceScope:f.scope,targetScope:child,
      sourceBudgetId:instanceId(source().namespace,budget.key),sourceBudgetRevision:budget.revision,
      targetExpected:expected(child),amount:{tokens:50,money:null,wallTimeMs:null}}));
    assert.equal(allocation.status,"succeeded",JSON.stringify(allocation.error));
    const result=f.request("scope.resume",envelope(child,{reason:"Only pending obligations"}));
    assert.equal(result.status,"accepted",JSON.stringify(result.error));
    const jobs=f.db.prepare("SELECT order_id,tree_oid FROM sobol_control_native_orders WHERE activation=?").all(result.operationId);
    assert.deepEqual(jobs.map(x=>x.order_id),[instanceId(graph.namespace,pendingKey)]);
    assert.equal(jobs[0]?.tree_oid,tree);
  }finally{f.db.close();}
});
