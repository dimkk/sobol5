import { bootstrapPermitSchema } from "./officeBootstrapPermit.ts";
import { provisionEffectPermit } from "./officeEffectPermit.ts";
import assert from "node:assert/strict";
// File-backed SQLite and the independent key in this test must outlive the simulated restart.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { generateKeyPairSync, randomUUID, sign } from "node:crypto";
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import test from "node:test";
import { orgSchema } from "./orgSchema.ts";
import { officeSchema } from "./officeSchema.ts";
import { nativeHistorySchema, publishNative } from "./officeNativeHistory.ts";
import { officeProgram } from "./officeProgram.ts";
import { provisionProgram } from "./officeProvision.ts";
import { openOfficeBudget } from "./officeBudget.ts";
import { officeBudgetSchema } from "./officeBudgetSchema.ts";
import { officeBranchSchema } from "./officeBranchSchema.ts";
import { officeRestoreSchema } from "./officeRestoreSchema.ts";
import { officeHostSchema } from "./officeHostSchema.ts";
import { observeOfficeNativeTool } from "./officeNativeEffects.ts";
import { ownerCutover } from "./officeHostAuthority.ts";
import { orgTransaction, historicalOrgGraph, orgAdmissionProgram, instanceId, runOrg, type OrgQuery, type OrgRow } from "./orgTime.ts";
import { hash } from "./officeAuthority.ts";
import { canonical as signedCanonical } from "./reviewProof.ts";

const call=<T>(db:DatabaseSync, program:Generator<OrgQuery,T,OrgRow[]>)=>{
  db.exec("BEGIN IMMEDIATE");
  try { const value=runOrg(db,null,program);db.exec("COMMIT");return value; }
  catch(error){db.exec("ROLLBACK");throw error;}
};
function install(path:string) {
  const db=new DatabaseSync(path);
  db.exec("PRAGMA foreign_keys=ON");
  for(const query of [...orgSchema,...officeSchema,...officeBranchSchema,...nativeHistorySchema,...officeRestoreSchema,...officeHostSchema,...officeBudgetSchema,...bootstrapPermitSchema])db.exec(query);
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES ('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL),
      ('paired','paired-client','["access:write"]','2100-01-01',NULL)`);
  return db;
}
const whole=(organizationId:string,branchId:string)=>({organizationId,branchId,rootId:null,extent:"subtree" as const});
const invoke=(db:DatabaseSync,input:unknown,session="owner")=>JSON.parse(JSON.stringify(call(db,ownerCutover(session,input))));
const status=(db:DatabaseSync,scope:ReturnType<typeof whole>)=>invoke(db,{op:"cutover.status",scope});
const stamp=(db:DatabaseSync,scope:ReturnType<typeof whole>)=>{
  const r=status(db,scope);
  return {branchRevision:r.branchRevision,activationGeneration:r.generation,policyRevision:r.policyRevision};
};
function command(db:DatabaseSync, branch:string, op:string, args:object={}) {
  return orgTransaction(db,{op,branch,...(op==="init"?{}:{request:randomUUID()}),...args});
}
function appendControl(db:DatabaseSync,branch:string,rev:number,op:string) {
  const operation=randomUUID();
  db.prepare(`INSERT INTO sobol_control_commits(branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,0,1,'2030-01-01T00:00:00Z','installation-owner',?,?,'retained',?,NULL,'operation.changed')`).run(branch,rev,randomUUID(),operation,op);
  return operation;
}

for(const execution of ["clean","unknown","mcp"]) test(execution==="mcp" ? "one signed restore decision can be delivered over MCP without any pre-cutover grants" : execution==="unknown" ? "a drained source retains its uncertain outcome while a restarted receiver awaits evidence" : "receiver-bound retirement survives restart; a second clean host and old source cannot consume it",()=>{
  const unknown=execution!=="clean";
  const dir=mkdtempSync(join(tmpdir(),"sobol-cutover-")),sourcePath=join(dir,"a.sqlite"),targetPath=join(dir,"b.sqlite");
  let a=install(sourcePath),b=install(targetPath);const c=install(join(dir,"c.sqlite"));
  try {
    const branch="source",org="org",local=whole(org,branch);
    command(a,branch,"init");
    a.prepare("INSERT INTO sobol_control_branches(branch,org,name,creator) VALUES(?,?,?,?)").run(branch,org,"Source","installation-owner");
    command(a,branch,"put",{expected:0,entity:{key:org,kind:"organization",parent:null}});
    command(a,branch,"put",{expected:1,entity:{key:"job",kind:"order",parent:org}});
    if(unknown) {
      const source=runOrg(a,null,historicalOrgGraph(branch));
      const input="perform declared external test operation";
      const actionDigest="sha256:"+hash(["command_execution",input]);
      a.exec(`CREATE TABLE sobol_control_declared_effects(order_id TEXT,token TEXT,action_digest TEXT,origin_commit TEXT);
        CREATE TABLE sobol_control_activations(id TEXT PRIMARY KEY,branch TEXT,generation INT,status TEXT);
        CREATE TABLE sobol_control_native_orders(thread TEXT PRIMARY KEY,activation TEXT,order_id TEXT,order_key TEXT,run TEXT,attempt TEXT,
          provider_thread TEXT,submitted INT,settled INT,sealed_tree TEXT);
        CREATE TABLE orchestration_v2_projection_runs(run_id TEXT PRIMARY KEY,status TEXT);
        CREATE TABLE orchestration_v2_projection_run_attempts(attempt_id TEXT PRIMARY KEY,run_id TEXT,status TEXT);
        INSERT INTO sobol_control_activations VALUES('act','source',0,'running');
        INSERT INTO orchestration_v2_projection_runs VALUES('native-run','completed');
        INSERT INTO orchestration_v2_projection_run_attempts VALUES('native-attempt','native-run','completed')`);
      const order=instanceId(source.namespace,"job");
      a.prepare("INSERT INTO sobol_control_native_orders VALUES(?,?,?,?,'native-run','native-attempt','bound-provider-thread',1,1,?)")
        .run("thread","act",order,"job","a".repeat(40));
      a.prepare("INSERT INTO sobol_control_declared_effects VALUES(?,?,?,?)").run(order,"7dcf1030-cb0b-4d8b-9aa8-ea3d5cece709",actionDigest,"retained-input");
      const item={type:"command_execution" as const,status:"failed" as const,threadId:"thread",id:"native-item",runId:"native-run",
        providerThreadId:"bound-provider-thread",nativeItemRef:{nativeId:"native-tool-id"},input};
      call(a,observeOfficeNativeTool("thread",{...item,providerThreadId:undefined}));
      call(a,observeOfficeNativeTool("thread",{...item,input:"some other input"}));
      call(a,observeOfficeNativeTool("thread",{...item,providerThreadId:"different-provider-thread"}));
      call(a,observeOfficeNativeTool("thread",{...item,status:"pending"}));
      assert.equal(runOrg(a,null,historicalOrgGraph(branch)).at,2);
      call(a,observeOfficeNativeTool("thread",item));call(a,observeOfficeNativeTool("thread",{...item,status:"completed"}));
      assert.equal(runOrg(a,null,historicalOrgGraph(branch)).at,3);
    }
    command(a,branch,"pause",{expected:unknown?3:2,scope:"subtree",root:null});
    call(a,publishNative(branch));
    if(unknown){
      const checkpoint=()=>call(a,officeProgram({channel:"office",sessionId:"owner"},"checkpoint.create",{
        scope:local,requestId:randomUUID(),expected:stamp(a,local),args:{label:"Drain before transfer",continuation:"portable",
          closureRequired:true,fromReadPoint:{mode:"at",branchId:branch,
            commitSeq:a.prepare("SELECT MAX(seq) seq FROM sobol_control_commits").get()!.seq}}})) as
            {status:string;resultRef?:{id:string;digest:string};error?:{code:string}};
      a.exec("UPDATE sobol_control_native_orders SET settled=0");
      assert.equal(checkpoint().error?.code,"EXTERNAL_EFFECT_UNRESOLVED");
      a.exec("UPDATE sobol_control_native_orders SET settled=1");
      const issued=checkpoint();
      assert.equal(issued.status,"succeeded",JSON.stringify(issued));
      const saved=a.prepare("SELECT descriptor FROM sobol_control_points WHERE id=?").get(issued.resultRef!.id)!;
      assert.equal(JSON.parse(String(saved.descriptor)).closure.externalEffects,"unresolved");
      const fork=call(a,officeProgram({channel:"office",sessionId:"owner"},"branch.fork",{
        scope:local,requestId:randomUUID(),expected:stamp(a,local),args:{
          checkpointRef:{id:issued.resultRef!.id,digest:issued.resultRef!.digest},
          name:"Cannot repeat",initialState:"paused",continuation:"portable"}})) as {error?:{code:string}};
      assert.equal(fork.error?.code,"EXTERNAL_EFFECT_UNRESOLVED");
    }
    const targetRequest={op:"cutover.target",requestId:randomUUID()};
    const target=invoke(b,targetRequest);assert.deepEqual(invoke(b,targetRequest),target);
    assert.throws(()=>invoke(b,{op:"cutover.target",requestId:randomUUID()},"paired"),/Installation owner/);
    const native=command(a,branch,"checkpoint",{expected:unknown?4:3,scope:"subtree",root:null});
    const snapshot=orgTransaction(a,{op:"export",checkpoint:native.checkpoint});
    const sourceGraph=runOrg(a,null,historicalOrgGraph(branch));
    const nativeDigest=String(native.checkpoint),checkpointId="checkpoint-one",pointDigest="sha256:"+hash(["point",nativeDigest]);
    const manifestDigest="sha256:"+hash(["manifest",nativeDigest,pointDigest]);
    const sourceSeq=Number(a.prepare("SELECT MAX(seq) seq FROM sobol_control_commits").get()!.seq);
    // 145 is the only writer of this provenance in the product. Its own
    // transport suite covers physical assets and independent manifest checks.
    a.prepare("INSERT INTO sobol_control_points VALUES(?,?,?,?,?,?,?,?,?,?,?)").run(checkpointId,branch,null,"subtree",sourceSeq,sourceGraph.at,nativeDigest,pointDigest,"whole","{}",appendControl(a,branch,sourceGraph.at,"checkpoint.create"));
    a.prepare("INSERT INTO sobol_control_exports VALUES(?,?,?,?)").run(manifestDigest,branch,checkpointId,appendControl(a,branch,sourceGraph.at,"state.export"));
    const dest=whole("dest","recovered");
    function restored(db:DatabaseSync){
      command(db,dest.branchId,"restore",{snapshot});
      db.prepare("INSERT INTO sobol_control_branches(branch,org,name,creator) VALUES(?,?,?,?)").run(dest.branchId,dest.organizationId,"Recovered","installation-owner");
      command(db,dest.branchId,"pause",{expected:0,scope:"subtree",root:null});
      const authority=a.prepare("SELECT id FROM sobol_control_authority").get()!.id;
      assert.ok(typeof authority==="string");
      db.prepare("INSERT INTO sobol_control_restores VALUES(?,?,?,?,?,?,?,?,?,?,?)").run(dest.branchId,authority,org,branch,sourceGraph.namespace,sourceSeq,sourceGraph.at,checkpointId,pointDigest,nativeDigest,manifestDigest);
    }
    restored(b);restored(c);
    assert.equal(status(b,dest).phase,"restore-awaiting-cutover");
    assert.throws(()=>command(b,dest.branchId,"resume",{expected:1,root:null,scope:"subtree"}),/host authority fenced/);
    const retire={op:"cutover.retire",scope:local,expected:stamp(a,local),target,manifestDigest};
    assert.throws(()=>invoke(a,{...retire,expected:{...retire.expected,activationGeneration:999}}),/generation changed/);
    assert.throws(()=>invoke(a,{...retire,manifestDigest:"sha256:"+"a".repeat(64)}),/whole-organization checkpoint/);
    const job=instanceId(sourceGraph.namespace,"job");
    a.exec("CREATE TABLE sobol_model_attempts(work_order_id TEXT,state TEXT)");
    a.prepare("INSERT INTO sobol_model_attempts VALUES(?,'unknown')").run(job);
    assert.throws(()=>invoke(a,retire),/settled reservations/);
    a.prepare("UPDATE sobol_model_attempts SET state='settled' WHERE work_order_id=?").run(job);
    const receipt=invoke(a,retire);assert.deepEqual(invoke(a,retire),receipt);
    if(unknown) {
      const graph=()=>runOrg(b,null,historicalOrgGraph(dest.branchId));
      const key=[...graph().nodes.values()].find(e=>e.kind==="effect")!.key;
      const retained=graph().nodes.get(key)!;
      assert.equal(sourceGraph.nodes.get(key)!.state,"unknown");
      assert.equal(retained.origin,sourceGraph.nodes.get(key)!.origin);
      assert.equal(retained.state,"reconcile");
      assert.deepEqual((snapshot.entities as {key:string;state:string}[]).find(e=>e.key===key)?.state,"unknown");
      const activate=()=>invoke(b,{op:"cutover.activate",scope:dest,expected:stamp(b,dest),
        seal:receipt.seal,expectedSealDigest:receipt.sealDigest});
      assert.throws(activate,/Witnessed reconciliation/);
      assert.throws(()=>command(b,dest.branchId,"reconcile",{expected:graph().at,key,state:"settled",
        refs:[{kind:"evidence",oid:"b".repeat(40)}]}),/verified effect decision/);
      const incoming=instanceId(graph().namespace,"job");
      assert.equal(runOrg(b,null,orgAdmissionProgram(incoming)).reason,"restore-not-activated");
      a.close();b.close();a=new DatabaseSync(sourcePath);b=new DatabaseSync(targetPath);
      assert.deepEqual(invoke(a,retire),receipt);
      assert.equal(status(a,local).phase,"source-retired");
      assert.equal(runOrg(a,null,orgAdmissionProgram(job)).reason,"source-retired");
      assert.throws(()=>command(a,branch,"resume",{expected:sourceGraph.at,scope:"subtree",root:null}),/host authority fenced/);
      assert.equal(status(b,dest).phase,"restore-awaiting-cutover");
      assert.deepEqual(graph().nodes.get(key),retained);
      assert.throws(activate,/Witnessed reconciliation/);
      assert.equal(runOrg(b,null,orgAdmissionProgram(incoming)).reason,"restore-not-activated");
      const oldTrust=process.env.SOBOL_VERIFIER_PUBLIC_KEY;
      const signer=generateKeyPairSync("ed25519"),wrong=generateKeyPairSync("ed25519");
      const publicPath=join(dir,"independent-public.pem");
      const signingPem=signer.publicKey.export({type:"spki",format:"pem"}).toString();
      const otherPem=generateKeyPairSync("ed25519").publicKey.export({type:"spki",format:"pem"}).toString();
      writeFileSync(publicPath,otherPem+signingPem);
      process.env.SOBOL_VERIFIER_PUBLIC_KEY=publicPath;
      try{
        const external=JSON.parse(retained.text!);
        const body={schemaVersion:"sobol.external-effect.receipt.v1",receiverAuthority:status(b,dest).authority,
          manifestDigest,effectOrigin:retained.origin,effectDigest:"sha256:"+hash(retained),
          operationId:external.operationId,actionDigest:external.actionDigest,outcome:"applied",physicalCalls:1,uniqueEffects:1,
          ledgerDigest:"sha256:"+hash(["independent-witness",external.operationId,1])};
        const payload=(value:object, signingKey=signer.privateKey)=>({op:"control.effectEvidence",scope:dest,
          expected:stamp(b,dest),observation:{body:value,signature:sign(null,Buffer.from(signedCanonical(value)),signingKey).toString("base64")}});
        assert.throws(()=>invoke(b,payload(body,wrong.privateKey)),/independently signed/);
        assert.throws(()=>invoke(b,payload({...body,physicalCalls:2})),/independently signed/);
        assert.throws(()=>invoke(b,payload({...body,operationId:randomUUID()})),/independently signed/);
        assert.throws(()=>invoke(c,payload(body)),/independently signed/);
        assert.throws(()=>invoke(b,payload(body),"paired"),/Installation owner/);
        writeFileSync(publicPath,signingPem+signingPem);
        assert.throws(()=>invoke(b,payload(body)),/independently signed/);
        writeFileSync(publicPath,otherPem+signingPem);
        const registration=payload(body);
        const receipt=invoke(b,registration);
        assert.deepEqual(invoke(b,registration),receipt);
        assert.throws(activate,/Witnessed reconciliation/);
        const args={decisionRequestId:receipt.decisionRequestId,decision:"approved",evidenceRefs:[receipt.evidenceRef],
          rationale:"Reconciled against the independent external ledger.",deferUntil:null};
        const request={scope:dest,requestId:randomUUID(),expected:stamp(b,dest),args};
        const settle=(input:unknown)=>JSON.parse(JSON.stringify(call(b,officeProgram({channel:"office",sessionId:"owner"},"decision.record",input))));
        if(execution==="mcp"){
          b.exec(`INSERT INTO auth_sessions VALUES
            ('receiver','mcp-client','["orchestration:operate"]','2100-01-01',NULL),
            ('other','mcp-client','["orchestration:operate"]','2100-01-01',NULL),
            ('read','mcp-client','["orchestration:read"]','2100-01-01',NULL)`);
          const delivery=(input:unknown,sessionId="receiver",channel:"office"|"mcp"="mcp")=>
            JSON.parse(JSON.stringify(call(b,officeProgram({channel,sessionId},"decision.record",input))));
          const countersign=(input:unknown,session="owner",targetSessionId="receiver",op="control.approveEffectDecision")=>
            call(b,provisionEffectPermit(session,{op,input,targetSessionId}));
          const getters=(requestId:string,sessionId="receiver")=>JSON.parse(JSON.stringify(call(b,
            officeProgram({channel:"mcp",sessionId},"operation.get",{scope:dest,args:{requestId},readPoint:{mode:"live"}}))));
          const noGrants=()=>assert.equal(b.prepare("SELECT count(*) AS n FROM sobol_control_grants WHERE branch=?").get(dest.branchId)!.n,0);
          const noRead=()=>assert.throws(()=>call(b,officeProgram({channel:"mcp",sessionId:"receiver"},"resources.get",
            {scope:dest,args:{},readPoint:{mode:"live"}})),/Permission/);
          const generic=()=>call(b,provisionProgram("owner",{op:"control.grant",target:{sessionId:"receiver"},scope:dest,
            requestId:randomUUID(),expected:{policyRevision:stamp(b,dest).policyRevision},
            permissions:["sobol:read","sobol:decision:record"]}));
          assert.throws(generic,/restore-not-activated/);
          assert.throws(()=>delivery(request),/approval/);
          assert.throws(()=>countersign(request,"paired"),/approval/);
          assert.throws(()=>countersign(request,"owner","read"),/approval/);
          assert.throws(()=>countersign({...request,args:{...args,decision:"rejected"}}),/approval/);
          assert.throws(()=>countersign({...request,args:{...args,evidenceRefs:[]}}),/approval/);
          assert.throws(()=>countersign({...request,args:{...args,evidenceRefs:[{...receipt.evidenceRef,digest:"sha256:"+"0".repeat(64)}]}}),/approval/);
          assert.throws(()=>countersign({...request,args:{...args,decisionRequestId:"other"}}));
          assert.throws(()=>countersign({...request,expected:{...request.expected,policyRevision:99}}),/coordinates/);
          const revoked={...request,requestId:randomUUID()};
          countersign(revoked);
          countersign(revoked,"owner","receiver","control.revokeEffectDecision");
          assert.throws(()=>delivery(revoked),/approval/);
          const approval=countersign(request);
          assert.deepEqual(countersign(request),approval);
          assert.throws(()=>countersign(request,"owner","other"),/different/);
          assert.throws(()=>getters(request.requestId),/approval/);
          b.exec("UPDATE auth_sessions SET revoked_at='2025-01-01' WHERE session_id='receiver'");
          assert.throws(()=>delivery(request),/expired or revoked/);
          b.exec("UPDATE auth_sessions SET revoked_at=NULL WHERE session_id='receiver'");
          assert.throws(()=>delivery(request,"other"),/approval/);
          assert.throws(()=>delivery({...request,scope:{...request.scope,extent:"self",rootId:incoming}}),/approval/);
          assert.throws(()=>delivery({...request,expected:{...request.expected,activationGeneration:99}}),/Different intent/);
          assert.throws(()=>delivery({...request,args:{...args,decision:"rejected"}}),/Different intent/);
          assert.throws(()=>delivery(request,"receiver","office"),/Permission/);
          assert.throws(()=>delivery({...request,requestId:randomUUID()}),/approval/);
          assert.throws(()=>delivery({...request,args:{...args,rationale:"Not the approved text."}}),/Different intent/);
          writeFileSync(publicPath,otherPem);
          assert.throws(()=>delivery(request),/independently signed/);
          writeFileSync(publicPath,otherPem+signingPem);
          noRead();noGrants();assert.throws(generic,/restore-not-activated/);
          assert.throws(activate,/Witnessed reconciliation/);
          const result=delivery(request);
          assert.equal(result.status,"succeeded");
          assert.equal(result.audit.channel,"mcp");
          assert.equal(result.audit.actorRef,"session:"+hash("receiver"));
          assert.deepEqual(delivery(request),result);
          assert.deepEqual(getters(request.requestId).data.receipt,result);
          assert.throws(()=>getters(randomUUID()),/approval/);
          assert.throws(()=>call(b,officeProgram({channel:"mcp",sessionId:"receiver"},"operation.get",
            {scope:dest,args:{operationId:result.operationId},readPoint:{mode:"live"}})),/approval/);
          assert.throws(()=>getters(request.requestId,"other"),/approval/);
          noRead();noGrants();assert.throws(generic,/restore-not-activated/);
          assert.equal(status(b,dest).phase,"restore-awaiting-cutover");
          assert.equal(runOrg(b,null,orgAdmissionProgram(incoming)).reason,"restore-not-activated");
        }else{
          const result=settle(request);
          assert.equal(result.status,"succeeded",JSON.stringify(result));assert.deepEqual(settle(request),result);
        }
        assert.equal(graph().nodes.get(key)!.state,"settled");
        assert.equal(graph().nodes.get(key)!.origin,retained.origin);
        assert.equal(activate().phase,"paused");
        if(execution==="mcp")assert.throws(()=>call(b,officeProgram({channel:"mcp",sessionId:"receiver"},
          "decision.record",request)),/Permission/);
        assert.equal(runOrg(b,null,orgAdmissionProgram(incoming)).reason,"paused");
        assert.equal(runOrg(a,null,orgAdmissionProgram(job)).reason,"source-retired");
        assert.equal([...graph().nodes.values()].filter(e=>e.kind==="effect").length,1);
      } finally {
        if(oldTrust===undefined)delete process.env.SOBOL_VERIFIER_PUBLIC_KEY;else process.env.SOBOL_VERIFIER_PUBLIC_KEY=oldTrust;
      }
      return;
    }
    const budgetScope=whole(dest.organizationId,"receiving-base");
    command(b,budgetScope.branchId,"init");
    b.prepare("INSERT INTO sobol_control_branches(branch,org,name,creator) VALUES(?,?,?,'installation-owner')").run(budgetScope.branchId,dest.organizationId,"Receiving owner root");
    command(b,budgetScope.branchId,"put",{expected:0,entity:{key:dest.organizationId,kind:"organization",parent:null}});
    const scopeStamp=stamp(b,budgetScope);
    const opening=call(b,openOfficeBudget("owner",{op:"control.fund",scope:budgetScope,expected:scopeStamp,
      requestId:randomUUID(),authorizationRef:{id:"receiver-funding",digest:"sha256:"+"c".repeat(64)},amount:{money:null,tokens:100,wallTimeMs:null},
      tariff:{inputTokenMinorUnits:0,outputTokenMinorUnits:0}})) as {budgetId:string;budgetRevision:number};
    const allocation=()=>({scope:budgetScope,expected:stamp(b,budgetScope),requestId:randomUUID(),args:{
      sourceScope:budgetScope,sourceBudgetId:opening.budgetId,sourceBudgetRevision:opening.budgetRevision,
      targetScope:dest,targetExpected:stamp(b,dest),amount:{money:null,tokens:25,wallTimeMs:null}}});
    const owner={channel:"office",sessionId:"owner"} as const;
    const allocate=(input:ReturnType<typeof allocation>)=>JSON.parse(JSON.stringify(call(b,officeProgram(owner,"budget.allocate",input))));
    assert.equal(allocate(allocation()).error.code,"SCOPE_MISMATCH");
    const currentB=stamp(b,dest);
    const activate={op:"cutover.activate",scope:dest,expected:currentB,seal:receipt.seal,expectedSealDigest:receipt.sealDigest};
    assert.throws(()=>invoke(b,{...activate,expectedSealDigest:"sha256:"+"f".repeat(64)}),/digest does not match/);
    assert.throws(()=>invoke(c,{...activate,expected:stamp(c,dest)}),/different installation/);
    assert.throws(()=>invoke(b,activate,"paired"),/Installation owner/);
    const ok=invoke(b,activate);assert.equal(ok.phase,"paused");assert.ok(ok.generation>currentB.activationGeneration);
    assert.deepEqual(invoke(b,activate),ok);
    assert.equal(status(b,dest).phase,"receiver-authorized");
    assert.equal(b.prepare("SELECT count(*) n FROM sobol_control_grants").get()!.n,0);
    // A grant on both roots authorizes ordinary allocation, but cannot turn
    // the receiver's MCP observer into the owner of the imported lineage.
    b.exec(`INSERT INTO auth_sessions VALUES
      ('receiver-observer','mcp-client','["orchestration:read","orchestration:operate"]','2100-01-01',NULL)`);
    const observer={channel:"mcp",sessionId:"receiver-observer"} as const;
    for(const scope of [budgetScope,dest]){
      call(b,provisionProgram("owner",{op:"control.grant",requestId:randomUUID(),
        target:{sessionId:observer.sessionId},scope,expected:{policyRevision:stamp(b,scope).policyRevision},
        permissions:["sobol:budget:allocate"]}));
    }
    const denied=JSON.parse(JSON.stringify(call(b,officeProgram(observer,"budget.allocate",allocation()))));
    assert.equal(denied.error.code,"SCOPE_MISMATCH");
    const transfer=allocation(),funded=allocate(transfer);
    assert.equal(funded.status,"succeeded");assert.deepEqual(allocate(transfer),funded);
    const remaining=(scope:typeof dest)=>{
      const graph=runOrg(b,null,historicalOrgGraph(scope.branchId));
      return [...graph.nodes.values()].filter(e=>e.kind==="budget" && e.state==="funded").map(e=>JSON.parse(e.text!).officeBudget.limit.tokens);
    };
    assert.deepEqual(remaining(budgetScope),[75]);assert.deepEqual(remaining(dest),[25]);
    const bg=runOrg(b,null,historicalOrgGraph(dest.branchId)),receiverJob=instanceId(bg.namespace,"job");
    assert.equal(runOrg(b,null,orgAdmissionProgram(receiverJob)).reason,"paused");
    command(b,dest.branchId,"resume",{expected:bg.at,scope:"subtree",root:null});
    assert.equal(runOrg(b,null,orgAdmissionProgram(receiverJob)).allowed,true);
    a.close();b.close();a=new DatabaseSync(sourcePath);b=new DatabaseSync(targetPath);
    assert.equal(status(a,local).phase,"source-retired");assert.equal(status(a,local).sealDigest,receipt.sealDigest);
    assert.equal(status(b,dest).phase,"receiver-authorized");
    assert.equal(runOrg(a,null,orgAdmissionProgram(job)).reason,"source-retired");
    assert.throws(()=>command(a,branch,"resume",{expected:sourceGraph.at,scope:"subtree",root:null}),/host authority fenced/);
    assert.throws(()=>a.prepare("INSERT INTO sobol_control_grants VALUES('old',?,'','sobol:control',0)").run(branch),/host authority fenced/);
    const cTarget=invoke(c,{op:"cutover.target",requestId:randomUUID()});
    assert.throws(()=>invoke(a,{...retire,expected:stamp(a,local),target:cTarget}),/permanently retired/);
    assert.deepEqual(invoke(a,retire),receipt);
    assert.throws(()=>a.prepare("DELETE FROM sobol_host_retirements WHERE branch=?").run(branch),/immutable host authority/);
  } finally {a.close();b.close();c.close();rmSync(dir,{recursive:true,force:true});}
});
