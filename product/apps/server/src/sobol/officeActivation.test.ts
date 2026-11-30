import { provisionProgram } from "./officeProvision.ts";
import { sobolOperation } from "@t3tools/contracts/sobol-office";
import assert from "node:assert/strict";
import { newOfficeId } from "./officePlatform.ts";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { orgSchema } from "./orgSchema.ts";
import { officeBranchSchema } from "./officeBranchSchema.ts";
import { officeSchema } from "./officeSchema.ts";
import { nativeHistorySchema } from "./officeNativeHistory.ts";
import { officeActivationSchema } from "./officeActivationSchema.ts";
import { officeBudgetSchema } from "./officeBudgetSchema.ts";
import { officeRestoreSchema } from "./officeRestoreSchema.ts";
import { requireOfficeHostQuiescence } from "./officeHostAuthority.ts";
import { officeHostSchema } from "./officeHostSchema.ts";
import { commitStageInput, parseStageInput } from "./officeInputProgram.ts";
import { openOfficeBudget } from "./officeBudget.ts";
import { officeProgram } from "./officeProgram.ts";
import { historicalOrgGraph, orgAdmissionProgram, runOrg } from "./orgTime.ts";
import { releasePreparedActivation } from "./officeActivation.ts";
import { admitOfficeNativeTurn, nativeOfficeActor, settleOfficeNativeUsage, attachNativeWorkspace } from "./officeNativeAdmission.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import type { Program, Scope } from "./officeAuthority.ts";
import type { SobolTurn } from "./intent.ts";

const selection={instanceId:"test-instance",model:"local-catalog/lab-model-v42"};
const catalog=new Map([[nativeSelectionId(selection),selection]]);
function fixture(forAdvisor=false){
  const db=new DatabaseSync(":memory:");
  for(const statement of [...orgSchema,...officeSchema,...nativeHistorySchema,...officeActivationSchema,...officeBranchSchema,...officeBudgetSchema,...officeRestoreSchema,...officeHostSchema])db.exec(statement);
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
  const org=request("organization.create",{requestId:newOfficeId(),expected:{policyRevision:1},args:{name:"Activation",initialState:"paused",
    advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)}}});
  const scope=org.resultRef.scope;
  const expected=(branchRevision:number)=>({branchRevision,activationGeneration:0,policyRevision:1});
  const topology=forAdvisor?request("organization.get",{scope,readPoint:{mode:"live"},args:{}}).data:undefined;
  const research=topology?request("structure.change",{scope,requestId:newOfficeId(),expected:expected(org.branchRevision),
    args:{action:"create_module",parentId:topology.entities.find((e:{kind:string})=>e.kind==="organization").id,guardianId:topology.advisorId,name:"Research"}}):undefined;
  const work=request("workOrder.create",{scope,requestId:newOfficeId(),expected:expected(research?.branchRevision??org.branchRevision),args:{
    title:"Verify",description:"Publish a verified file",priority:"normal",assigneeId:topology?.advisorId??null,parentWorkOrderId:null,criteria:{kind:"draft",draft:{
      items:[{id:"digest",description:"File has expected digest",verification:{kind:"test",instruction:"Hash it."},required:true}]}}}});
  const resume=(rev:number)=>({scope,requestId:newOfficeId(),expected:expected(rev),args:{reason:"Begin assigned work."}});
  function fund(){
    return JSON.parse(JSON.stringify(tx(openOfficeBudget("owner",{op:"control.fund",scope,requestId:newOfficeId(),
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
  return {db,tx,request,scope,work,resume,fund,job,research};
}
function projectRunningTurn(db:DatabaseSync,turn:SobolTurn){
  db.prepare("INSERT INTO orchestration_v2_projection_threads VALUES (?,?,NULL,NULL)").run(turn.threadId,turn.providerThreadId);
  db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'running',?)").run(turn.threadId,turn.runId,JSON.stringify({activeAttemptId:turn.attemptId,userMessageId:turn.nativeMessageId}));
  db.prepare("INSERT INTO orchestration_v2_projection_run_attempts VALUES (?,?,?,?,'running')").run(turn.threadId,turn.runId,turn.attemptId,turn.providerThreadId);
  db.prepare("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?,?,'active',NULL,?,?)").run(turn.threadId,turn.providerThreadId,turn.t3ProviderSessionId!,
      JSON.stringify({providerInstanceId:turn.providerInstanceId,nativeThreadRef:{strength:"strong",nativeId:turn.sessionID}}));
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
    const paused=f.request("scope.pause",{...input,requestId:newOfficeId(),args:{reason:"Pause preparation."}});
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
    projectRunningTurn(f.db,turn);
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.t3ProviderSessionId!)),undefined);
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!))?.workOrder,row.order_id);
    const target={threadId:turn.threadId,providerInstanceId:turn.providerInstanceId,providerSessionId:turn.t3ProviderSessionId};
    const scope={...f.scope,rootId:row.order_id,extent:"subtree"},permission=sobolOperation("entity.get")!.neededPermission;
    const grant={op:"control.grant",requestId:newOfficeId(),scope,expected:{policyRevision:1},target,permissions:[permission]};
    assert.throws(()=>f.tx(provisionProgram("owner",{...grant,requestId:newOfficeId(),scope:f.scope})),/Grant exceeds/);
    const raised=JSON.parse(JSON.stringify(f.tx(provisionProgram("owner",grant))));
    assert.ok(raised.policyRevision>1);
    const caller={channel:"mcp" as const,threadId:turn.threadId,providerInstanceId:turn.providerInstanceId,registryCredentialId:turn.mcpCredentialId!};
    assert.ok(f.tx(officeProgram(caller,"entity.get",{scope,readPoint:{mode:"live"},args:{entityId:row.order_id}})));
    f.db.prepare("INSERT INTO sobol_control_grants(principal,branch,root,permission,epoch) VALUES(?,?,?,?,0)").run("different-principal",f.scope.branchId,"",permission);
    assert.equal(f.tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!)),undefined);
    f.tx(provisionProgram("owner",{...grant,op:"control.revoke",requestId:newOfficeId(),expected:{policyRevision:raised.policyRevision+1}}));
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
    const pause=f.request("scope.pause",{scope:f.scope,requestId:newOfficeId(),expected:current(),args:{reason:"Review the original attempt."}});
    assert.equal(pause.status,"succeeded");
    const next={scope:f.scope,requestId:newOfficeId(),expected:current(),args:{reason:"Apply signed independent feedback."}};
    assert.equal(f.request("scope.resume",next).status,"rejected");
    const qualified={marker:"verified-test-marker",report:"canonical signed feedback",assets:[{name:"review.png",oid:"f".repeat(40),mediaType:"image/png"}]};
    const resumed=f.request("scope.resume",{...next,requestId:newOfficeId()},{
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
    const body={op:"control.stageInput",requestId:newOfficeId(),scope:f.scope,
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

test("the installation advisor needs separate scoped owner grants for research and its own published fork",()=>{
  const f=fixture(true);
  try{
    const resume=f.request("scope.resume",f.resume(f.fund())),{turn}=f.job();
    f.db.prepare("UPDATE sobol_control_native_orders SET prepared=1").run();
    f.tx(releasePreparedActivation(resume.operationId,catalog));
    f.tx(admitOfficeNativeTurn(turn));
    projectRunningTurn(f.db,turn);
    const caller={channel:"mcp" as const,threadId:turn.threadId,providerInstanceId:turn.providerInstanceId,registryCredentialId:turn.mcpCredentialId!};
    const target={threadId:turn.threadId,providerInstanceId:turn.providerInstanceId,providerSessionId:turn.t3ProviderSessionId!};
    const research={...f.scope,rootId:f.research.resultRef.id};
    const grant=(scope:Scope,permissions:string[],op="control.grant")=>f.tx(provisionProgram("owner",{op,requestId:newOfficeId(),scope,
      expected:{policyRevision:Number(f.db.prepare("SELECT policy FROM sobol_control_authority").get()!.policy)},target,permissions}));
    const read=(scope:Scope)=>({scope,readPoint:{mode:"live"},args:{}});
    const request=(op:Parameters<typeof officeProgram>[1],input:unknown)=>JSON.parse(JSON.stringify(f.tx(officeProgram(caller,op,input,catalog))));
    const write=(scope:Scope,args:unknown)=>{
      const head=f.request("branches.list",read(scope)),branch=head.data.items.find((b:{id:string})=>b.id===scope.branchId);
      return {scope,requestId:newOfficeId(),args,expected:{branchRevision:head.readPoint.branchRevision,policyRevision:branch.policyRevision,activationGeneration:branch.activationGeneration}};
    };
    assert.throws(()=>grant(f.scope,["sobol:history:read"]),/Grant exceeds/);
    assert.throws(()=>grant(research,["sobol:control"]),/Grant exceeds/);
    grant(research,["sobol:read","sobol:history:read","sobol:branch:fork","sobol:budget:allocate"]);
    assert.ok(request("organization.get",read(research)).data);
    assert.throws(()=>request("organization.get",read(f.scope)),/Permission is unavailable/);
    const from={mode:"at",branchId:research.branchId,commitSeq:request("organization.get",read(research)).readPoint.commitSeq};
    const cp=f.request("checkpoint.create",write(research,{fromReadPoint:from,continuation:"portable",label:"Research",closureRequired:true}));
    assert.equal(cp.status,"succeeded",JSON.stringify(cp));
    const fork={name:"Research experiment",checkpointRef:{id:cp.resultRef.id,digest:cp.resultRef.digest},initialState:"paused",continuation:"portable"};
    const child=request("branch.fork",write(research,fork));assert.equal(child.status,"succeeded",JSON.stringify(child));
    const dst=child.resultRef.scope;
    assert.throws(()=>request("organization.get",read(dst)),/Permission is unavailable/);
    grant(dst,["sobol:read","sobol:history:read","sobol:branch:configure","sobol:budget:allocate","sobol:control"]);
    assert.ok(request("organization.get",read(dst)).data);
    const other=f.request("branch.fork",write(research,fork));assert.equal(other.status,"succeeded",JSON.stringify(other));
    assert.throws(()=>grant(other.resultRef.scope,["sobol:read"]),/Grant exceeds/);
    grant(research,["sobol:branch:fork"],"control.revoke");
    assert.throws(()=>request("organization.get",read(dst)),/Permission is unavailable/);
  }finally{f.db.close();}
});
