import { provisionProgram } from "./officeProvision.ts";
import { sobolOperation } from "@t3tools/contracts/sobol-office";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { orgSchema } from "./orgSchema.ts";
import { officeSchema } from "./officeSchema.ts";
import { nativeHistorySchema } from "./officeNativeHistory.ts";
import { officeActivationSchema } from "./officeActivationSchema.ts";
import { officeBudgetSchema } from "./officeBudgetSchema.ts";
import { officeRestoreSchema } from "./officeRestoreSchema.ts";
import { requireOfficeHostQuiescence } from "./officeHostAuthority.ts";
import { officeHostSchema } from "./officeHostSchema.ts";
import { commitStageInput, parseStageInput } from "./officeInputProgram.ts";
import { officeAccounts,openOfficeBudget,transferBudget } from "./officeBudget.ts";
import { officeProgram } from "./officeProgram.ts";
import { historicalOrgGraph, instanceId, nativeWorkState, recordNativeWorkState, retainHistoricalOfficePoint, orgAdmissionProgram, orgProgram, runOrg } from "./orgTime.ts";
import { eligibleUnboundOrder, releasePreparedActivation } from "./officeActivation.ts";
import { admitOfficeNativeTurn, nativeOfficeActor, settleOfficeNativeUsage, attachNativeWorkspace } from "./officeNativeAdmission.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import type { Program } from "./officeAuthority.ts";
import type { SobolTurn } from "./intent.ts";

const selection={instanceId:"test-instance",model:"local-catalog/lab-model-v42"};
const catalog=new Map([[nativeSelectionId(selection),selection]]);
function fixture(){
  const db=new DatabaseSync(":memory:");
  for(const statement of [...orgSchema,...officeSchema,...nativeHistorySchema,...officeActivationSchema,...officeBudgetSchema,...officeRestoreSchema,...officeHostSchema])db.exec(statement);
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES ('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL);
    CREATE TABLE projection_projects(project_id TEXT,workspace_root TEXT,default_model_selection_json TEXT,archived_at TEXT,deleted_at TEXT);
    CREATE TABLE orchestration_v2_projection_threads(thread_id TEXT,active_provider_thread_id TEXT,deleted_at TEXT,archived_at TEXT);
    CREATE TABLE orchestration_v2_projection_runs(thread_id TEXT,run_id TEXT,status TEXT,payload_json TEXT);
    CREATE TABLE orchestration_v2_projection_run_attempts(thread_id TEXT,run_id TEXT,attempt_id TEXT,provider_thread_id TEXT,status TEXT);
    CREATE TABLE orchestration_v2_projection_provider_threads(thread_id TEXT,provider_thread_id TEXT,status TEXT,owner_node_id TEXT,provider_session_id TEXT,payload_json TEXT);
    CREATE TABLE orchestration_v2_projection_provider_turns(thread_id TEXT,run_attempt_id TEXT,status TEXT,payload_json TEXT)`);
  db.prepare("INSERT INTO projection_projects VALUES ('project','/workspace',?,NULL,NULL)").run(JSON.stringify(selection));
  function tx<T>(p:Program<T>):T{
    db.exec("BEGIN IMMEDIATE");
    try{const result=runOrg(db,null,p);db.exec("COMMIT");return result;}
    catch(error){db.exec("ROLLBACK");throw error;}
  }
  const request=(operation:Parameters<typeof officeProgram>[1],input:unknown,evidence:Parameters<typeof officeProgram>[6]={})=>
    JSON.parse(JSON.stringify(tx(officeProgram({channel:"office",sessionId:"owner"},operation,input,catalog,new Set(),"/workspace",evidence))));
  const org=request("organization.create",{requestId:randomUUID(),expected:{policyRevision:1},args:{name:"Activation",initialState:"paused",
    advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)}}});
  const scope=org.resultRef.scope;
  const expected=(branchRevision:number)=>({branchRevision,activationGeneration:0,policyRevision:1});
  const work=request("workOrder.create",{scope,requestId:randomUUID(),expected:expected(org.branchRevision),args:{
    title:"Verify",description:"Publish a verified file",priority:"normal",assigneeId:null,parentWorkOrderId:null,criteria:{kind:"draft",draft:{
      items:[{id:"digest",description:"File has expected digest",verification:{kind:"test",instruction:"Hash it."},required:true}]}}}});
  const resume=(rev:number)=>({scope,requestId:randomUUID(),expected:expected(rev),args:{reason:"Begin assigned work."}});
  function fund(){
    return JSON.parse(JSON.stringify(tx(openOfficeBudget("owner",{op:"control.fund",scope,requestId:randomUUID(),
      expected:expected(work.branchRevision),authorizationRef:{id:"owner-opening",digest:"sha256:"+"c".repeat(64)},
      amount:{money:null,tokens:500,wallTimeMs:null},tariff:{inputTokenMinorUnits:0,outputTokenMinorUnits:0}})))).branchRevision as number;
  }
  function job(){
    const row=db.prepare("SELECT * FROM sobol_control_native_orders LIMIT 1").get()!;
    const turn:SobolTurn={mcpCredentialId:"registry-credential",mcpFingerprint:"a".repeat(64),t3ProviderSessionId:"projected-provider-session",
      nativeMessageId:String(row.message),threadId:String(row.thread),attemptId:"actual-attempt",runId:"actual-run",
      providerThreadId:"actual-provider-thread",providerInstanceId:selection.instanceId,model:selection.model,
      driver:"opencode",sessionID:"actual-native-session",catalogSelectionAvailable:true};
    return {row,turn};
  }
  return {db,tx,request,scope,work,resume,fund,job};
}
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
test("native identity, grant, physical reservation, receipt and terminal usage share a writer",()=>{
  const f=fixture();
  try{
    const input=f.resume(f.fund()), receipt=f.request("scope.resume",input), {row,turn}=f.job();
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1").run();
    f.tx(releasePreparedActivation(receipt.operationId,catalog));
    assert.equal(f.request("scope.resume",input).phase,"ready");
    for(const wrong of [{model:"another"},{nativeMessageId:"wrong"},{catalogSelectionAvailable:false},{mcpCredentialId:undefined}])
      assert.throws(()=>f.tx(admitOfficeNativeTurn({...turn,...wrong})),/no current issued/);
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_charges").get()?.n,0);
    f.tx(admitOfficeNativeTurn(turn));
    assert.equal(f.request("scope.resume",input).status,"succeeded");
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
    assert.equal(f.db.prepare("SELECT settlement FROM sobol_control_charges WHERE attempt=?").get(turn.attemptId)?.settlement,null);
    f.db.prepare("UPDATE orchestration_v2_projection_runs SET status='completed'").run();
    f.tx(settleOfficeNativeUsage(turn.threadId));
    assert.equal(f.db.prepare("SELECT settled FROM sobol_control_native_orders").get()?.settled,0);
    f.db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,'completed',?)").run(turn.threadId,turn.attemptId,JSON.stringify({tokenUsage:{inputTokens:2,outputTokens:1},turnTokenUsage:{usageScope:"main_agent",usageStatus:"complete",hasSubagents:false,inputTokens:7,outputTokens:3}}));
    f.tx(settleOfficeNativeUsage(turn.threadId));f.tx(settleOfficeNativeUsage(turn.threadId));
    assert.equal(f.db.prepare("SELECT settlement FROM sobol_control_charges WHERE attempt=?").get(turn.attemptId)?.settlement,"[7,3]");
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!)),undefined);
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
    const resumed=f.request("scope.resume",{...next,requestId:randomUUID()},{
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
  }finally{f.db.close();}
});

test("incomplete and over-budget native telemetry preserve the physical attempt and its full reservation",()=>{
  const f=fixture();
  try{
    const receipt=f.request("scope.resume",f.resume(f.fund())),{turn}=f.job();
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1").run();
    f.tx(releasePreparedActivation(receipt.operationId,catalog));
    f.tx(admitOfficeNativeTurn(turn));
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
  }finally{f.db.close();}
});

test("a cold host only issues explicitly pending inherited orders",()=>{
  const f=fixture(),other=fixture();
  try{
    const source=f.scope.branchId;
    const g=()=>f.tx(historicalOrgGraph(source));
    const first=[...g().nodes.values()].find(n=>n.kind==="order")!;
    assert.equal(nativeWorkState(g(),first.key),"pending");
    const second=f.request("workOrder.create",{scope:f.scope,requestId:randomUUID(),
      expected:{branchRevision:g().at,activationGeneration:0,policyRevision:1},args:{
        title:"Independent follow-up",description:"Read retained obligations",priority:"normal",assigneeId:null,parentWorkOrderId:null,
        criteria:{kind:"draft",draft:{items:[{id:"verify",description:"Verify retained state",verification:{kind:"test",instruction:"Read the retained record."},required:true}]}}}});
    assert.equal(second.status,"succeeded");
    f.tx(recordNativeWorkState(g(),first.key,"admitted","old-attempt"));
    f.tx(recordNativeWorkState(g(),first.key,"terminal","old-attempt","f".repeat(40)));
    const point=f.tx(retainHistoricalOfficePoint(g(),null,"subtree"));
    const bundle=f.tx(orgProgram({op:"export",checkpoint:point.checkpoint}));
    other.tx(orgProgram({op:"restore",branch:"separate-host",request:"restore-without-source-row",snapshot:bundle}));
    const cold=other.tx(historicalOrgGraph("separate-host"));
    const orders=[...cold.nodes.values()].filter(n=>n.kind==="order");
    assert.equal(other.db.prepare("SELECT count(*) n FROM sobol_control_native_orders").get()?.n,0);
    assert.equal(orders.filter(n=>eligibleUnboundOrder(cold,n)).length,1);
    assert.equal(nativeWorkState(cold,first.key),"terminal");assert.equal(eligibleUnboundOrder(cold,cold.nodes.get(first.key)!),false);
    assert.equal(orders.filter(n=>eligibleUnboundOrder(cold,n))[0]!.origin,second.resultRef.id);
  }finally{f.db.close();other.db.close();}
});

test("reopening a partially paused branch runs only its previously funded pending order",()=>{
  const f=fixture();
  try{
    f.fund();
    const graph=()=>f.tx(historicalOrgGraph(f.scope.branchId));
    const current=()=>({policyRevision:1,branchRevision:graph().at,activationGeneration:Number(f.db.prepare("SELECT generation FROM sobol_control_branches WHERE branch=?").get(f.scope.branchId)?.generation)});
    const cmd=(op:"scope.pause"|"scope.resume",scope:typeof f.scope)=>f.request(op,{scope,requestId:randomUUID(),expected:current(),args:{reason:"Controlled scoped transition"}});
    const second=f.request("workOrder.create",{scope:f.scope,requestId:randomUUID(),expected:current(),args:{title:"Second task",description:"Finish the reserved work.",priority:"normal",assigneeId:null,parentWorkOrderId:null,
      criteria:{kind:"draft",draft:{items:[{id:"ok",description:"Provide reply",verification:{kind:"test",instruction:"Verify reply."},required:true}]}}}});
    const firstScope={...f.scope,rootId:f.work.resultRef.id,extent:"self"},secondScope={...f.scope,rootId:second.resultRef.id,extent:"self"};
    for(const s of [firstScope,secondScope]){
      const g=graph(),[parent]=officeAccounts(g).filter(a=>a.source===null);
      assert.ok(parent);
      f.tx(transferBudget({owner:true,write:true,principal:"installation-owner",epoch:0},g,f.scope,{
        sourceScope:f.scope,sourceBudgetId:instanceId(g.namespace,parent.key),sourceBudgetRevision:parent.revision,
        targetScope:s,targetExpected:current(),amount:{money:null,tokens:150,wallTimeMs:null}},1));
    }
    assert.equal(cmd("scope.pause",secondScope).status,"succeeded");
    const issued=cmd("scope.resume",f.scope);
    assert.equal(issued.status,"accepted");
    const {turn,row}=f.job();assert.equal(row.order_id,firstScope.rootId);
    assert.equal(f.db.prepare("SELECT count(*) n FROM sobol_control_native_orders").get()?.n,1);
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1").run();
    f.tx(releasePreparedActivation(issued.operationId,catalog));
    f.tx(admitOfficeNativeTurn(turn));
    assert.equal(cmd("scope.pause",f.scope).status,"succeeded");
    f.db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'interrupted',?)").run(turn.threadId,turn.runId,JSON.stringify({userMessageId:turn.nativeMessageId}));
    f.db.prepare("INSERT INTO orchestration_v2_projection_run_attempts VALUES (?,?,?,?,'interrupted')").run(turn.threadId,turn.runId,turn.attemptId,turn.providerThreadId);
    f.tx(settleOfficeNativeUsage(turn.threadId));
    f.tx(attachNativeWorkspace(turn.threadId,{tree:"c".repeat(40),results:[]}));
    const opened=cmd("scope.resume",f.scope);
    assert.equal(opened.status,"succeeded");assert.equal(opened.phase,"ready");
    assert.equal(f.tx(orgAdmissionProgram(secondScope.rootId)).allowed,false);
    const issuedNext=cmd("scope.resume",secondScope);
    assert.equal(issuedNext.status,"accepted");
    const fresh=f.db.prepare("SELECT * FROM sobol_control_native_orders WHERE order_id=?").get(secondScope.rootId)!;
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1 WHERE thread=?").run(fresh.thread);
    f.tx(releasePreparedActivation(issuedNext.operationId,catalog));
    const secondTurn={...turn,threadId:String(fresh.thread),nativeMessageId:String(fresh.message),runId:"fresh-run",attemptId:"fresh-attempt",
      providerThreadId:"fresh-provider-thread",sessionID:"fresh-engine",mcpCredentialId:"fresh-credential"};
    assert.throws(()=>f.tx(admitOfficeNativeTurn(turn)),/no current issued/);
    f.tx(admitOfficeNativeTurn(secondTurn));
    const charges=f.db.prepare("SELECT account,hold,settlement FROM sobol_control_charges").all();
    assert.equal(charges.length,2);assert.notEqual(charges[0]!.account,charges[1]!.account);
    assert.ok(charges.every(c=>c.settlement===null && JSON.parse(String(c.hold)).tokens===150));
    assert.equal(f.db.prepare("SELECT COUNT(*) n FROM sobol_control_opening").get()?.n,1);
  }finally{f.db.close();}
});
