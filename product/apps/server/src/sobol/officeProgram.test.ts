import { openCodeProductTree } from "./nativeModelSelection.ts";
import {officeToolEventSchema} from "./officeToolEventSchema.ts";
import {nativeToolAdmission} from "./officeNativeTool.ts";
import {parseInstallationAssets,installationAssetOwner,retainInstallationAssets} from "./officeInstallationAssets.ts";
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {createHash,generateKeyPairSync,randomUUID,sign} from "node:crypto";
import {mkdtempSync,readFileSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {test} from "node:test";
import {sobolOperations,sobolOperationForTool,type SobolOperation} from "@t3tools/contracts/sobol-office";
import {orgSchema} from "./orgSchema.ts";
import {nativeHistorySchema} from "./officeNativeHistory.ts";
import {delegationProgram,delegationSchema} from "./delegation.ts";
import {provisionDelegation} from "./officeDelegation.ts";
import {officeDelegationSchema} from "./officeDelegationSchema.ts";
import {officeUsageSchema} from "./officeUsageSchema.ts";
import {officeBranchSchema} from "./officeBranchSchema.ts";
import {officeBudgetSchema} from "./officeBudgetSchema.ts";
import {chargeOfficeAttempt,officeBudgetReady,openOfficeBudget} from "./officeBudget.ts";
import {nativeSelectionId} from "./nativeModelSelection.ts";
import {provisionProgram} from "./officeProvision.ts";
import {officeAcceptanceSchema} from "./officeAcceptanceSchema.ts";
import {releasePreparedActivation} from "./officeActivation.ts";
import {admitOfficeNativeTurn,nativeOfficeActor} from "./officeNativeAdmission.ts";
import {issuePhysicalGrant,physicalAdmission} from "./officePhysicalAdmission.ts";
import {officePhysicalSchema} from "./officePhysicalSchema.ts";
import {officePhysicalPriceSchema} from "./officePhysicalPriceSchema.ts";
import {officeNativePlanSchema} from "./officeNativePlanSchema.ts";
import {nativeWorkPlan} from "./officeNativePlan.ts";
import {producerPlan} from "./officeManagedReview.ts";
import type {SobolTurn} from "./intent.ts";
import {officeActivationSchema} from "./officeActivationSchema.ts";
import {officeSchema} from "./officeSchema.ts";
import {observeOfficeFrames,readOfficeFrame} from "./officeStream.ts";
import {notifyOfficeCommit} from "./officeSignal.ts";
import {officeProgram} from "./officeProgram.ts";
import {bootstrapPermitSchema,provisionBootstrap} from "./officeBootstrapPermit.ts";
import {hash,type OfficeCaller} from "./officeAuthority.ts";
import {historicalOrgGraph,instanceId,officeFileKey,recordNativeOrderWorkspace,captureOrgNativeProgram,orgAdmissionProgram,orgTransaction,recordOrgDecisionProgram,runOrg} from "./orgTime.ts";

const owner:OfficeCaller={channel:"office",sessionId:"owner"};
const ownerMcp:OfficeCaller={channel:"mcp",sessionId:"owner"};
const rival:OfficeCaller={channel:"office",sessionId:"paired"};
const create=(name="Research")=>({requestId:randomUUID(),expected:{policyRevision:1},
  args:{name,advisorDefinitionRef:{id:"advisor-definition",digest:"sha256:"+"a".repeat(64)},initialState:"paused"}});
function install(path=":memory:"){
  const db=new DatabaseSync(path);
  db.exec("PRAGMA foreign_keys=ON");
  for(const statement of [...orgSchema,...officeSchema,...officeBranchSchema,...nativeHistorySchema,...officeBudgetSchema,...officeUsageSchema])db.exec(statement);
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES ('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL),
      ('paired','paired-client','["access:write"]','2100-01-01',NULL)`);
  return db;
}
// Same generator consumed by the Effect adapter on its active SQLite connection.
function call(db:DatabaseSync,actor:OfficeCaller,op:SobolOperation,input:unknown){
  db.exec("BEGIN");
  try{
    const result=runOrg(db,null,officeProgram(actor,op,input));
    db.exec("COMMIT");
    return JSON.parse(JSON.stringify(result));
  }catch(error){db.exec("ROLLBACK");throw error;}
}
const draft=(scope:unknown,revision:number)=>({
  requestId:randomUUID(),scope,expected:{policyRevision:1,branchRevision:revision,activationGeneration:0},
  args:{title:"Check evidence",description:"Compare the retained bytes.",criteria:{kind:"draft",draft:{
    items:[{id:"bytes",description:"Output digest verified",verification:{kind:"artifact",instruction:"Verify the digest."},required:true}]}},
    assigneeId:null,priority:"normal",parentWorkOrderId:null},
});
const live=(scope:unknown,args:object={})=>({scope,readPoint:{mode:"live"},args});
test("one bootstrap survives a lost acknowledgement, restart and a change of transport",()=>{
  const dir=mkdtempSync(join(tmpdir(),"sobol-office-")),path=join(dir,"statev2.sqlite");
  let db=install(path);
  try{
    const input=create(),created=call(db,owner,"organization.create",input),scope=created.resultRef.scope;
    assert.equal(created.status,"succeeded");assert.equal(created.branchRevision,3);
    db.close();db=new DatabaseSync(path);
    const same=call(db,ownerMcp,"organization.create",input);
    assert.deepEqual(same,created,"lost response returns the committed receipt");
    assert.equal(db.prepare("SELECT COUNT(*) n FROM sobol_org_branches").get()?.n,1);
    assert.equal(call(db,ownerMcp,"organization.create",{...input,args:{...input.args,name:"Other"}}).error.code,"IDEMPOTENCY_CONFLICT");
    assert.deepEqual(call(db,owner,"operation.get",live(scope,{requestId:input.requestId})).data.receipt,created);
    assert.throws(()=>call(db,rival,"organization.get",live(scope)),/Permission is unavailable/);
    db.prepare("UPDATE auth_sessions SET revoked_at='2030-01-01' WHERE session_id=?").run("owner");
    assert.throws(()=>call(db,ownerMcp,"organization.create",input),/expired or revoked/);
  }finally{db.close();rmSync(dir,{recursive:true,force:true});}
});
test("frozen org cut, native pause guard, operation log and CAS share one writer",()=>{
  const db=install();
  try{
    const created=call(db,owner,"organization.create",create()),scope=created.resultRef.scope;
    const first=call(db,owner,"organization.get",{...live(scope),page:{limit:1}});
    assert.equal(first.data.entities.length,1);
    assert.equal(first.page.hasMore,true);
    const input=draft(scope,created.branchRevision);
    const work=call(db,ownerMcp,"workOrder.create",input);
    assert.equal(work.status,"succeeded");assert.equal(work.branchRevision,5);
    assert.deepEqual(call(db,owner,"workOrder.create",input),work);
    assert.equal(runOrg(db,null,orgAdmissionProgram(work.resultRef.id)).reason,"paused");
    const stale=call(db,ownerMcp,"workOrder.create",{...input,requestId:randomUUID()});
    assert.equal(stale.status,"rejected","prior branch revision is rejected");
    assert.equal(stale.error.code,"STALE_REVISION");
    assert.equal(stale.branchRevision,5);assert.ok(stale.commitSeq>work.commitSeq);
    const current=call(db,owner,"workOrders.list",live(scope));
    assert.equal(current.data.items.length,1);assert.equal(current.data.items[0].id,work.resultRef.id);
    const past=call(db,ownerMcp,"organization.get",{scope,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:created.commitSeq},args:{}});
    assert.deepEqual(past.data.entities.map((e:{kind:string})=>e.kind).sort(),["matryoshka","organization"]);
    const second=call(db,owner,"organization.get",{...live(scope),page:{limit:1,cursor:first.page.nextCursor}});
    assert.equal(second.readPoint.commitSeq,first.readPoint.commitSeq);
    assert.equal(second.page.hasMore,false);
    assert.notEqual(second.data.entities[0].id,first.data.entities[0].id);
    const events=call(db,owner,"events.read",live(scope,{afterCommitSeq:created.commitSeq}));
    assert.deepEqual(events.data.events.map((e:{commitSeq:number})=>e.commitSeq),[work.commitSeq,stale.commitSeq]);
  }finally{db.close();}
});
test("a scoped timeline includes branch-wide events only while the selected root exists",()=>{
  const db=install();
  try{
    const creation=call(db,owner,"organization.create",create()),scope=creation.resultRef.scope;
    function pause(){
      const point=call(db,owner,"organization.get",live(scope)).readPoint;
      return call(db,owner,"scope.pause",{scope,requestId:randomUUID(),
        expected:{policyRevision:1,branchRevision:point.branchRevision,activationGeneration:0},args:{reason:"Retain branch-wide position"}});
    }
    const early=pause();
    const work=call(db,owner,"workOrder.create",draft(scope,early.branchRevision));
    const later=pause();
    assert.equal(early.status,"succeeded");assert.equal(work.status,"succeeded");assert.equal(later.status,"succeeded");
    const cut={mode:"at",branchId:scope.branchId,commitSeq:later.commitSeq};
    function positions(target:typeof scope){
      return call(db,owner,"events.read",{scope:target,readPoint:cut,args:{afterCommitSeq:creation.commitSeq}})
        .data.events.map((event:{commitSeq:number})=>event.commitSeq);
    }
    assert.deepEqual(positions(scope),[early.commitSeq,work.commitSeq,later.commitSeq]);
    for(const extent of ["self","subtree"]){
      const target={...scope,rootId:work.resultRef.id,extent};
      const seqs=positions(target);
      assert.deepEqual(seqs,[work.commitSeq,later.commitSeq]);
      for(const seq of seqs){
        const snapshot=call(db,owner,"organization.get",{scope:target,readPoint:{...cut,commitSeq:seq},args:{}});
        assert.equal(snapshot.readPoint.commitSeq,seq);
        assert.ok(snapshot.data.entities.some((row:{id:string})=>row.id===target.rootId));
      }
    }
  }finally{db.close();}
});
test("failure after entity writes cannot commit half a draft or acknowledgement",()=>{
  const db=install();
  try{
    const created=call(db,owner,"organization.create",create()),scope=created.resultRef.scope;
    db.exec("CREATE TRIGGER crash_before_ack BEFORE INSERT ON sobol_control_commits BEGIN SELECT RAISE(ABORT,'injected crash'); END");
    const input=draft(scope,3);
    assert.throws(()=>call(db,owner,"workOrder.create",input),/injected crash/);
    assert.equal(db.prepare("SELECT MAX(rev) AS rev FROM sobol_org_events").get()?.rev,3,"failed receipt rolls back the entity write");
    db.exec("DROP TRIGGER crash_before_ack");
    const result=call(db,owner,"workOrder.create",input);
    assert.equal(result.status,"succeeded");assert.equal(result.branchRevision,5);
  }finally{db.close();}
});

test("a native CLI transaction becomes a coherent fixed publication on the next read",()=>{
  const db=install();
  try{
    const c=call(db,owner,"organization.create",create()),scope=c.resultRef.scope;
    const before=call(db,owner,"organization.get",live(scope));
    const native=orgTransaction(db,{op:"resume",branch:scope.branchId,root:null,scope:"subtree",expected:3,request:"native-resume"});
    assert.equal(native.at,4);
    const after=call(db,owner,"organization.get",live(scope));
    assert.equal(after.readPoint.branchRevision,4);
    assert.ok(after.readPoint.commitSeq>before.readPoint.commitSeq);
    const event=call(db,owner,"events.read",live(scope,{afterCommitSeq:before.readPoint.commitSeq})).data.events;
    assert.equal(event.length,1);assert.equal(event[0].observation,"native");assert.equal(event[0].causationRequestId,null);
    const retained=call(db,owner,"organization.get",{scope,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:before.readPoint.commitSeq},args:{}});
    assert.equal(retained.readPoint.branchRevision,3);assert.equal(retained.data.entities[0].executionState,"paused");
    // Checkpointing changes visibility even with no graph revision advance.
    orgTransaction(db,{op:"checkpoint",branch:scope.branchId,root:null,scope:"subtree",expected:4,request:"native-cp"});
    const checkpoint=call(db,owner,"organization.get",live(scope));
    assert.equal(checkpoint.readPoint.branchRevision,4);assert.ok(checkpoint.readPoint.commitSeq>after.readPoint.commitSeq);
    assert.equal(call(db,owner,"organization.get",live(scope)).readPoint.commitSeq,checkpoint.readPoint.commitSeq);
  }finally{db.close();}
});

test("owner opening, delegated balances, unknown reservations and lossless settlement",()=>{
  const db=install();
  try{
    const created=call(db,owner,"organization.create",create()),scope=created.resultRef.scope;
    const order=call(db,owner,"workOrder.create",draft(scope,3));
    const opening={op:"control.fund",scope,requestId:randomUUID(),expected:{policyRevision:1,activationGeneration:0,branchRevision:5},
      authorizationRef:{id:"approved-test-envelope",digest:"sha256:"+"f".repeat(64)},
      amount:{money:{currency:"XTS",minorUnits:100},tokens:100,wallTimeMs:null},tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:4}};
    const native=<T>(program:Parameters<typeof runOrg<T>>[2]):T=>{
      db.exec("BEGIN IMMEDIATE");
      try{const result=runOrg<T>(db,null,program);db.exec("COMMIT");return result;}
      catch(e){db.exec("ROLLBACK");throw e;}
    };
    const fund=JSON.parse(JSON.stringify(native(openOfficeBudget("owner",opening))));
    assert.equal(fund.budgetRevision,1);
    assert.deepEqual(native(openOfficeBudget("owner",opening)),fund);
    const target={...scope,rootId:order.resultRef.id};
    const allocate=call(db,owner,"budget.allocate",{requestId:randomUUID(),scope,
      expected:{policyRevision:1,activationGeneration:0,branchRevision:fund.branchRevision},
      args:{sourceScope:scope,sourceBudgetId:fund.budgetId,sourceBudgetRevision:1,targetScope:target,
        targetExpected:{policyRevision:1,activationGeneration:0,branchRevision:fund.branchRevision},
        amount:{money:{currency:"XTS",minorUnits:100},tokens:100,wallTimeMs:null}}});
    assert.equal(allocate.status,"succeeded");
    const sibling = call(db,owner,"workOrder.create",draft(scope,allocate.branchRevision));
    assert.equal(sibling.status,"succeeded");
    const ready = (selected: typeof scope) => native(officeBudgetReady(native(historicalOrgGraph(scope.branchId)),selected));
    assert.equal(ready(scope),true,"the only spendable money is already assigned to the child");
    assert.equal(ready({...scope,extent:"self"}),false,"the parent cannot spend the child's envelope");
    assert.equal(ready({...scope,rootId:sibling.resultRef.id}),false,"the sibling cannot spend the child's envelope");
    const other = call(db,owner,"organization.create",create("Unfunded branch"));
    assert.equal(other.status,"succeeded");
    assert.equal(ready(other.resultRef.scope),false,"another branch cannot select this wallet");
    assert.throws(()=>native(chargeOfficeAttempt(sibling.resultRef.id,"sibling","reserve")),/exhausted/);
    native(chargeOfficeAttempt(order.resultRef.id,"first","reserve"));
    const hold=call(db,owner,"resources.get",live(target)).data.total;
    assert.equal(hold.reserved.minorUnits,100,"physical attempt reserves the exact amount");assert.equal(hold.spent.minorUnits,0);
    assert.equal(ready(scope),false,"an unacknowledged hold leaves no available money");
    assert.throws(()=>native(chargeOfficeAttempt(order.resultRef.id,"second","reserve")),/exhausted/);
    native(chargeOfficeAttempt(order.resultRef.id,"first","settle",17,5));
    native(chargeOfficeAttempt(order.resultRef.id,"first","settle",17,5));
    const settled=call(db,owner,"resources.get",live(target)).data.total;
    assert.equal(ready(scope),true,"settlement releases only the original unused remainder");
    assert.equal(ready({...scope,rootId:sibling.resultRef.id}),false);
    assert.equal(settled.spent.minorUnits,37);assert.equal(settled.tokens,22);assert.equal(settled.reserved.minorUnits,0);
    assert.equal(call(db,owner,"resources.get",live(scope)).data.groups.reduce((sum:number,v:{limit:{money:{minorUnits:number}}})=>sum+v.limit.money.minorUnits,0),100);
  }finally{db.close();}
});

test("decisions consume only open scoped requests and retain historical deferrals and immutable evidence",()=>{
  const db=install();
  try {
    const initial=call(db,owner,"organization.create",create()),scope=initial.resultRef.scope;
    const native=(op:string,args:Record<string,unknown>)=>orgTransaction(db,{op,branch:scope.branchId,request:randomUUID(),...args});
    let at=Number(native("resume",{root:null,scope:"subtree",expected:initial.branchRevision}).at);
    const put=(key:string,kind:string,parent:string,fields:Record<string,unknown>={})=>{
      const value=native("put",{expected:at,entity:{key,kind,parent,...fields}});
      at=Number(value.at);return value;
    };
    let generation=Number.MAX_SAFE_INTEGER;
    const record=(scope:unknown,id:string,decision:string,revision:number,evidenceRefs:unknown[]=[])=>({
      requestId:randomUUID(),scope,expected:{policyRevision:1,branchRevision:revision,activationGeneration:generation},
      args:{decisionRequestId:id,decision,evidenceRefs,rationale:"Verified the retained scope and evidence.",
        deferUntil:decision==="deferred"?"2095-10-01T00:00:00Z":null},
    });
    const left=put("left","organization",scope.organizationId);
    put("right","organization",scope.organizationId);
    put("request","obligation","left",{state:"needs-decision"});
    const artifact=put("evidence","artifact","left",{refs:[{kind:"evidence",oid:"1".repeat(40)}]});
    const foreign=put("foreign","artifact","right",{refs:[{kind:"evidence",oid:"2".repeat(40)}]});
    const scoped={...scope,rootId:left.id};
    const before=call(db,owner,"attention.list",live(scoped));
    assert.equal(before.data.items.length,1);
    const request=before.data.items[0];assert.equal(request.kind,"decision_request");
    const probe=call(db,owner,"decision.record",record(scoped,request.id,"deferred",at));
    assert.equal(probe.error.code,"GENERATION_CHANGED");generation=probe.error.current.activationGeneration;
    const fake=record(scoped,request.id,"approved",at,[{id:foreign.id,digest:"sha256:"+foreign.digest}]);
    assert.equal(call(db,ownerMcp,"decision.record",fake).error.code,"EVIDENCE_INVALID");
    assert.equal(call(db,owner,"decision.record",record(scoped,request.id,"approved",at,[{id:artifact.id,digest:"sha256:"+"e".repeat(64)}])).error.code,"EVIDENCE_INVALID");
    assert.throws(()=>call(db,rival,"decision.record",record(scoped,request.id,"approved",at)));
    const deferred=record(scoped,request.id,"deferred",at);
    const receipt=call(db,ownerMcp,"decision.record",deferred);
    assert.equal(receipt.resultRef.kind,"decision");assert.equal(receipt.branchRevision,at+1);
    const view=call(db,owner,"attention.list",live(scoped));
    assert.match(view.data.items[0].reason,/2095-10-01/);
    assert.equal(call(db,owner,"attention.list",live(scoped,{minimumSeverity:"critical"})).data.items.length,0);
    const accept=record(scoped,request.id,"approved",receipt.branchRevision,[{id:artifact.id,digest:"sha256:"+artifact.digest}]);
    const terminal=call(db,owner,"decision.record",accept);assert.equal(terminal.status,"succeeded");
    assert.deepEqual(call(db,ownerMcp,"decision.record",accept),terminal);
    assert.equal(call(db,owner,"attention.list",live(scoped)).data.items.length,0);
    const old=call(db,owner,"attention.list",{scope:scoped,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:before.readPoint.commitSeq},args:{}});
    assert.deepEqual(old.data.items,[request]);
    assert.equal(call(db,owner,"decision.record",record(scoped,request.id,"rejected",terminal.branchRevision)).error.code,"NOT_FOUND");
    assert.deepEqual(call(db,owner,"operation.get",live(scoped,{operationId:terminal.operationId})).data.receipt,terminal);
    at=terminal.branchRevision;
    const observed=put("unknown","effect","left",{state:"reconcile"});
    const effect=call(db,owner,"attention.list",live(scoped,{minimumSeverity:"critical"})).data.items[0];
    assert.equal(effect.suggestedOperation,"decision.record");
    generation=Number.MAX_SAFE_INTEGER;
    const updated=call(db,owner,"decision.record",record(scoped,effect.id,"deferred",at));
    assert.equal(updated.error.code,"GENERATION_CHANGED");generation=updated.error.current.activationGeneration;
    const unsupported=call(db,owner,"decision.record",record(scoped,effect.id,"approved",at,[{id:artifact.id,digest:"sha256:"+artifact.digest}]));
    assert.equal(unsupported.error.code,"EVIDENCE_INVALID");
    assert.deepEqual(call(db,owner,"attention.list",live(scoped,{minimumSeverity:"critical"})).data.items,[effect]);
    const observation=put("witness","artifact","left",{refs:[{kind:"evidence",oid:"3".repeat(40)}],
      text:JSON.stringify({format:"sobol.external-effect.observation.v1",effectOrigin:observed.id,
        effectDigest:"sha256:"+observed.digest,outcome:"applied"})});
    put("reviewcriteria","criteria","left",{refs:[{kind:"criteria",oid:"4".repeat(40)}]});
    // The downstream persistence seam accepts a verifier receipt digest. Full
    // signature/identity verification runs upstream in the native review lane.
    db.exec("BEGIN IMMEDIATE");
    const review=runOrg(db,null,recordOrgDecisionProgram({op:"accept",branch:scope.branchId,expected:at,
      request:randomUUID(),key:"review",result:"witness",criteria:"reviewcriteria",evidence:{kind:"evidence",oid:"5".repeat(40)}},"6".repeat(64)));
    db.exec("COMMIT");at=Number(review.at);
    generation=Number.MAX_SAFE_INTEGER;
    const latest=call(db,owner,"decision.record",record(scoped,effect.id,"deferred",at));
    assert.equal(latest.error.code,"GENERATION_CHANGED");generation=latest.error.current.activationGeneration;
    const settle=record(scoped,effect.id,"approved",at,[{id:observation.id,digest:"sha256:"+observation.digest},
      {id:review.id,digest:"sha256:"+review.digest}]);
    const settled=call(db,ownerMcp,"decision.record",settle);assert.equal(settled.status,"succeeded");
    assert.deepEqual(call(db,owner,"decision.record",settle),settled);
    assert.equal(call(db,owner,"attention.list",live(scoped,{minimumSeverity:"critical"})).data.items.length,0);
  } finally { db.close(); }
});

test("revoking an issued scope invalidates a live and a historical grant",()=>{
  const db=install();
  try{
    db.prepare("UPDATE auth_sessions SET subject=?,scopes=? WHERE session_id='paired'").run("mcp-client",'["orchestration:read","orchestration:operate"]');
    const c=call(db,owner,"organization.create",create()),scope=c.resultRef.scope;
    const req={op:"control.grant",requestId:randomUUID(),scope,expected:{policyRevision:1},
      target:{sessionId:"paired"},permissions:["sobol:read","sobol:history:read"]};
    const provision=(op:unknown)=>{
      db.exec("BEGIN");try{const ret=runOrg(db,null,provisionProgram("owner",op));db.exec("COMMIT");return JSON.parse(JSON.stringify(ret));}
      catch(e){db.exec("ROLLBACK");throw e;}
    };
    const grant=provision(req);
    assert.deepEqual(provision(req),grant);
    const asClient:OfficeCaller={channel:"mcp",sessionId:"paired"};
    const first=call(db,asClient,"organization.get",{...live(scope),page:{limit:1}});
    assert.equal(first.page.hasMore,true);
    provision({...req,op:"control.revoke",requestId:randomUUID(),expected:{policyRevision:grant.policyRevision}});
    assert.throws(()=>call(db,asClient,"organization.get",{...live(scope),page:{limit:1,cursor:first.page.nextCursor}}),/Permission is unavailable/);
    assert.throws(()=>call(db,asClient,"organization.get",{scope,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:c.commitSeq},args:{}}),/Permission is unavailable/);
  }finally{db.close();}
});

test("delegated action classes and child funding narrow the existing D1 escrow atomically",()=>{
  const db=install();
  try{
    db.exec("CREATE TABLE sobol_model_attempts(work_order_id TEXT,attempt_id TEXT PRIMARY KEY,state TEXT,generation INTEGER);CREATE TABLE sobol_tool_reservations(work_order_id TEXT,invocation_id TEXT PRIMARY KEY,action_digest TEXT,generation INTEGER)");
    for(const statement of [...delegationSchema,...officeDelegationSchema])db.exec(statement);
    const native=<T>(p:Parameters<typeof runOrg<T>>[2]):T=>{
      db.exec("BEGIN IMMEDIATE");try{const value=runOrg<T>(db,null,p);db.exec("COMMIT");return value;}catch(e){db.exec("ROLLBACK");throw e;}
    };
    const c=call(db,owner,"organization.create",create()),scope=c.resultRef.scope;
    const advisor=call(db,owner,"organization.get",live(scope)).data.advisorId;
    const cas=()=>{const b=call(db,owner,"branches.list",live(scope));return {branchRevision:b.readPoint.branchRevision,
      activationGeneration:b.data.items[0].activationGeneration,policyRevision:b.data.items[0].policyRevision};};
    const worker=call(db,owner,"structure.change",{requestId:randomUUID(),scope,expected:cas(),args:{action:"create_matryoshka",
      parentId:advisor,name:"Researcher",definitionRef:{id:"research",digest:"sha256:"+"2".repeat(64)}}}).resultRef.id;
    const d=draft(scope,cas().branchRevision);
    const parent=call(db,owner,"workOrder.create",{...d,args:{...d.args,assigneeId:advisor}}).resultRef.id;
    const parentKey=Buffer.from(parent.split(".").at(-1),"base64url").toString();
    const pScope={...scope,rootId:parent};
    const amount={money:{minorUnits:100,currency:"XTS"},tokens:100,wallTimeMs:null};
    native(openOfficeBudget("owner",{op:"control.fund",scope:pScope,requestId:randomUUID(),expected:cas(),
      authorizationRef:{id:"parent-escrow",digest:"sha256:"+"e".repeat(64)},amount,tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:1}}));
    orgTransaction(db,{op:"resume",branch:scope.branchId,scope:"subtree",root:null,request:"owner-live",expected:cas().branchRevision});
    const action="a".repeat(64);
    native(delegationProgram({op:"delegation.fund",branch:scope.branchId,request:"owner-native-root",expected:cas().branchRevision,
      order:parentKey,units:4,actions:[action]}));
    native(provisionDelegation("owner",{op:"control.delegationProfile",branchId:scope.branchId,requestId:randomUUID(),
      expectedPolicyRevision:1,parentWorkOrderId:parent,attemptUnits:2,actionClasses:{read:[],produce:[action]}}));
    const criteriaRef=call(db,owner,"workOrders.list",live(scope)).data.items[0].criteriaRef;
    const args={parentWorkOrderId:parent,assigneeId:worker,title:"Inspect result",description:"Read only",criteriaRef,
      bounds:{targetScope:{...scope,rootId:worker},budget:{money:{currency:"XTS",minorUnits:30},tokens:30,wallTimeMs:null},allowedActionClasses:["read"]}};
    const req={scope,requestId:randomUUID(),expected:cas(),args};
    const delegated=call(db,owner,"workOrder.delegate",req);
    assert.equal(delegated.status,"succeeded");assert.deepEqual(call(db,ownerMcp,"workOrder.delegate",req),delegated);
    const child=delegated.resultRef.id;
    const row=db.prepare("SELECT units,actions,parent_order FROM sobol_delegation_grants WHERE work_order=?").get(child);
    assert.equal(row?.units,2);assert.equal(row?.actions,"[]");assert.equal(row?.parent_order,parent);
    assert.equal(call(db,owner,"workOrders.list",live(scope)).data.items.find((w:{id:string})=>w.id===child).parentWorkOrderId,parent);
    const refused=call(db,owner,"workOrder.delegate",{...req,requestId:randomUUID(),expected:cas(),
      args:{...args,bounds:{...args.bounds,allowedActionClasses:["request_review"]}}});
    assert.equal(refused.error.code,"FORBIDDEN");
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_delegation_grants WHERE parent_order=?").get(parent)?.n,1);
  }finally{db.close();}
});

test("stream survives a native write between snapshot and catch-up, resumes once and detects invalid cursors",async()=>{
  const db=install();
  try{
    const created=call(db,owner,"organization.create",create()),scope=created.resultRef.scope;
    let injected=false;
    const input={scope,afterCommitSeq:created.commitSeq};
    const frames=observeOfficeFrames(input,async(selector,start,cursor)=>{
      const frame=runOrg(db,null,readOfficeFrame(owner,selector,start,cursor));
      if(!injected){
        injected=true;
        call(db,ownerMcp,"workOrder.create",draft(scope,created.branchRevision));
        notifyOfficeCommit();
      }
      return frame;
    });
    const initial=(await frames.next()).value;
    assert.equal(initial?.kind,"events");if(initial?.kind!=="events")throw Error("Missing initial events");
    assert.deepEqual(initial.events,[]);
    const delta=(await frames.next()).value;
    assert.equal(delta?.kind,"events");if(delta?.kind!=="events")throw Error("Missing stream delta");
    assert.equal(delta.events.length,1);assert.equal(delta.events[0]!.type,"workOrder.changed");
    await frames.return(undefined);
    const resume={scope,afterCommitSeq:delta.deliveredThroughCommitSeq,cursor:delta.cursor,grantEpoch:delta.grantEpoch,
      bindingEpoch:delta.bindingEpoch,serverEpoch:delta.serverEpoch};
    const frame=runOrg(db,null,readOfficeFrame(owner,resume,resume.afterCommitSeq,undefined));
    assert.equal(frame.reason,null);assert.deepEqual(frame.page.data.events,[]);
    assert.equal(runOrg(db,null,readOfficeFrame(owner,{...resume,cursor:"broken"},resume.afterCommitSeq,undefined)).reason,"expired");
    assert.equal(runOrg(db,null,readOfficeFrame(owner,{...resume,serverEpoch:randomUUID()},resume.afterCommitSeq,undefined)).reason,"epoch_changed");
    db.exec("UPDATE sobol_control_authority SET policy=policy+1");
    assert.equal(runOrg(db,null,readOfficeFrame(owner,resume,resume.afterCommitSeq,undefined)).reason,"policy_changed");
    db.prepare("UPDATE auth_sessions SET revoked_at='2030-01-01' WHERE session_id=?").run("owner");
    assert.throws(()=>runOrg(db,null,readOfficeFrame(owner,resume,resume.afterCommitSeq,undefined)),/expired or revoked/);
  }finally{db.close();}
});

test("an explicitly deactivated worker stays idle at its desk on a paused branch", () => {
  const db = install();
  try {
    const created = call(db, owner, "organization.create", create());
    const scope = created.resultRef.scope;
    const state = call(db, owner, "organization.get", live(scope)).data;
    const parent = state.entities.find((entry: { kind: string }) => entry.kind === "organization").id;
    const add = call(db, owner, "structure.change", {
      scope, requestId: randomUUID(),
      expected: { branchRevision: created.branchRevision, policyRevision: 1, activationGeneration: 0 },
      args: { action: "create_matryoshka", parentId: parent, name: "Archivist",
              definitionRef: { id: "archivist", digest: "sha256:" + "b".repeat(64) } },
    });
    const worker = add.resultRef.id;
    const deactivate = call(db, owner, "structure.change", {
      scope, requestId: randomUUID(),
      expected: { branchRevision: add.branchRevision, policyRevision: 1, activationGeneration: 0 },
      args: { action: "deactivate", entityId: worker, reason: "Retain the inactive desk." },
    });
    assert.equal(deactivate.status, "succeeded");
    const desk = { ...scope, rootId: worker, extent: "self" };
    const result = call(db, owner, "organization.get", live(desk)).data.entities;
    assert.deepEqual(result.map((e: { id: string }) => e.id), [worker]);
    assert.equal(result[0].executionState, "idle");
    assert.equal(result[0].activeWorkOrderId, null);
    assert.equal(call(db, owner, "organization.get", live(desk, { includeInactive: false })).data.entities.length, 0);
    const before = { ...live(desk), readPoint: { mode: "at", branchId: scope.branchId, commitSeq: add.commitSeq } };
    assert.equal(call(db, owner, "organization.get", before).data.entities[0].executionState, "paused");
    assert.equal(call(db, owner, "entity.get", live(scope, { entityId: state.advisorId })).data.entity.executionState, "paused");
    assert.equal(call(db, owner, "branches.list", live(scope)).data.items[0].executionState, "paused");
  } finally {
    db.close();
  }
});

test("reassigning a draft changes its actual native home, preserves its logical parent and retains every pause fence",()=>{
  const db=install();
  try{
    const c=call(db,owner,"organization.create",create()),scope=c.resultRef.scope;
    const cas=()=>{const r=call(db,owner,"branches.list",live(scope));return {branchRevision:r.readPoint.branchRevision,policyRevision:1,activationGeneration:r.data.items[0].activationGeneration};};
    const edit=(op:SobolOperation,args:unknown)=>call(db,owner,op,{requestId:randomUUID(),scope,expected:cas(),args});
    const before=call(db,owner,"organization.get",live(scope)).data;
    const advisor=before.advisorId,org=before.entities.find((e:{kind:string})=>e.kind==="organization").id;
    const worker=edit("structure.change",{action:"create_matryoshka",parentId:org,name:"Reviewer",definitionRef:{id:"reviewer",digest:"sha256:"+"b".repeat(64)}}).resultRef.id;
    const parent=edit("workOrder.create",draft(scope,3).args).resultRef.id;
    const child=edit("workOrder.create",{...draft(scope,3).args,parentWorkOrderId:parent}).resultRef.id;
    assert.equal(edit("workOrder.assign",{workOrderId:child,assigneeId:worker}).status,"succeeded");
    const home=call(db,owner,"entity.get",live(scope,{entityId:child})).data;
    assert.equal(home.entity.parentId,worker);assert.equal(home.workOrder.parentWorkOrderId,parent);assert.equal(home.workOrder.assigneeId,worker);
    assert.equal(call(db,owner,"scope.pause",{requestId:randomUUID(),scope:{...scope,rootId:worker},expected:cas(),args:{reason:"Hold this team"}}).status,"succeeded");
    const denied=edit("workOrder.assign",{workOrderId:child,assigneeId:advisor});
    assert.equal(denied.error.code,"PAUSED");assert.equal(call(db,owner,"entity.get",live(scope,{entityId:child})).data.entity.parentId,worker);
  }finally{db.close();}
});

test("an organization wallet pays a specific worker and preserves its true charge on every fixed cut",()=>{
  const db=install();
  try{
    const c=call(db,owner,"organization.create",create()),scope=c.resultRef.scope;
    const advisor=call(db,owner,"organization.get",live(scope)).data.advisorId;
    const work=call(db,owner,"workOrder.create",{...draft(scope,3),args:{...draft(scope,3).args,assigneeId:advisor}});
    const tx=<T>(p:Parameters<typeof runOrg<T>>[2]):T=>{
      db.exec("BEGIN IMMEDIATE");try{const value=runOrg<T>(db,null,p);db.exec("COMMIT");return value;}catch(e){db.exec("ROLLBACK");throw e;}
    };
    tx(openOfficeBudget("owner",{op:"control.fund",scope,expected:{policyRevision:1,activationGeneration:0,branchRevision:work.branchRevision},
      requestId:randomUUID(),authorizationRef:{id:"root-wallet",digest:"sha256:"+"3".repeat(64)},amount:{money:{currency:"XTS",minorUnits:100},tokens:50,wallTimeMs:null},
      tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:2}}));
    tx(chargeOfficeAttempt(work.resultRef.id,"order-attribution","reserve"));
    const pending=call(db,owner,"resources.get",live(scope,{groupBy:"matryoshka"}));
    assert.equal(pending.data.groups[0].subjectId,advisor);assert.equal(pending.data.groups[0].metrics.reserved.minorUnits,100);
    assert.equal(pending.data.groups[0].limit,null);
    tx(chargeOfficeAttempt(work.resultRef.id,"order-attribution","settle",3,4));
    const orderScope={...scope,rootId:work.resultRef.id,extent:"self"};
    const orders=call(db,owner,"resources.get",live(scope,{groupBy:"workOrder"}));
    assert.equal(orders.data.groups[0].subjectId,work.resultRef.id);assert.equal(orders.data.groups[0].metrics.spent.minorUnits,11);
    assert.equal(orders.data.total.spent.minorUnits,11);assert.equal(orders.data.total.tokens,7);
    assert.equal(call(db,owner,"resources.get",live(orderScope,{groupBy:"organization"})).data.total.spent.minorUnits,11);
    const retained=call(db,owner,"resources.get",{scope,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:pending.readPoint.commitSeq},args:{groupBy:"workOrder"}});
    assert.equal(retained.data.groups[0].metrics.spent.minorUnits,0);assert.equal(retained.data.total.reserved.minorUnits,100);
    assert.throws(()=>db.exec("UPDATE sobol_control_charge_evidence SET amount='{}'"),/immutable scoped usage evidence/);
  }finally{db.close();}
});

test("owner selection grants require an exact native instance and model, survive acknowledgement loss and revoke offline",()=>{
  const db=install();
  try{
    db.prepare("UPDATE auth_sessions SET subject=?,scopes=? WHERE session_id='paired'").run("mcp-client",'["orchestration:read","orchestration:operate"]');
    const created=call(db,owner,"organization.create",create()),scope=created.resultRef.scope;
    const selected=nativeSelectionId({instanceId:"dispatch-a",model:"runtime/model-1"}),other=nativeSelectionId({instanceId:"dispatch-b",model:"runtime/model-1"});
    const req={op:"control.grant",requestId:randomUUID(),scope,expected:{policyRevision:1},target:{sessionId:"paired"},permissions:["sobol:model:select:"+selected]};
    function provision(cmd:unknown,catalog:ReadonlySet<string>){
      db.exec("BEGIN IMMEDIATE");try{const out=runOrg(db,null,provisionProgram("owner",cmd,catalog));db.exec("COMMIT");return JSON.parse(JSON.stringify(out));}
      catch(e){db.exec("ROLLBACK");throw e;}
    }
    assert.throws(()=>provision(req,new Set([other])),/selected native model is unavailable/);
    assert.throws(()=>provision({...req,permissions:["sobol:model:select:runtime/model-1"]},new Set([selected])),/Invalid explicit/);
    const first=provision(req,new Set([selected,other]));
    assert.deepEqual(provision(req,new Set()),first);
    assert.equal(db.prepare("SELECT COUNT(*) AS count FROM sobol_control_grants WHERE permission=?").get("sobol:model:select:"+selected)?.count,1);
    provision({...req,op:"control.revoke",requestId:randomUUID(),expected:{policyRevision:first.policyRevision}},new Set());
    assert.equal(db.prepare("SELECT COUNT(*) AS count FROM sobol_control_grants WHERE permission=?").get("sobol:model:select:"+selected)?.count,0);
  }finally{db.close();}
});

test("an Office self read projects the exact captured native plan, stable steps and earlier generations",()=>{
  const db=install();
  try{
    const c=call(db,owner,"organization.create",create()),scope=c.resultRef.scope;
    const w=call(db,owner,"workOrder.create",draft(scope,3)),work=w.resultRef.id;
    const self={...scope,rootId:work,extent:"self"};
    db.exec("CREATE TABLE sobol_model_attempts(work_order_id,generation,attempt_id,state); CREATE TABLE sobol_tool_reservations(work_order_id,generation,invocation_id); CREATE TABLE sobol_plan_versions(work_order_id,generation,revision,digest); CREATE TABLE sobol_plan_blobs(digest,body)");
    function record(generation:number,revision:number,text:string){
      const body=JSON.stringify({steps:[{text,verify:"Read the test output"}]}),digest=createHash("sha256").update(body).digest("hex");
      db.exec("BEGIN IMMEDIATE");
      try{db.prepare("INSERT INTO sobol_plan_blobs VALUES (?,?)").run(digest,body);
        db.prepare("INSERT INTO sobol_plan_versions VALUES (?,?,?,?)").run(work,generation,revision,digest);
        runOrg(db,null,captureOrgNativeProgram(work));db.exec("COMMIT");}
      catch(e){db.exec("ROLLBACK");throw e;}
      return "sha256:"+digest;
    }
    const firstDigest=record(1,2,"Run first model's checks"),initial=call(db,owner,"plan.get",live(self,{workOrderId:work}));
    assert.equal(initial.data.planVersion,2);assert.equal(initial.data.planRef.digest,firstDigest);
    assert.equal(initial.data.steps[0].text,"Run first model's checks");
    const secondDigest=record(2,1,"Run fresh generation");
    const changed=call(db,owner,"plan.get",live(self,{workOrderId:work}));
    assert.equal(changed.data.planVersion,1);assert.equal(changed.data.planRef.digest,secondDigest);
    assert.notEqual(initial.data.steps[0].id,changed.data.steps[0].id);
    const old=call(db,owner,"plan.get",{scope:self,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:initial.readPoint.commitSeq},args:{workOrderId:work}});
    assert.deepEqual(old.data,initial.data);
    assert.deepEqual(call(db,owner,"workOrders.list",live(self)).data.items[0].planRef,changed.data.planRef);
  }finally{db.close();}
});

test("every frozen Office and native MCP operation reaches its registered handler with a canonical request",()=>{
  const vectors=process.env.SOBOL_OFFICE_REQUEST_VECTORS ?? new URL("../../../../../platform/greenfield/qualification/handoff2/contracts/fixtures/requests.valid.json",import.meta.url);
  const records=JSON.parse(readFileSync(vectors,"utf8")) as {
    payload:{operation:SobolOperation;input:Record<string,unknown>}
  }[];
  const golden=new Map(records.map(r=>[r.payload.operation,r.payload.input]));
  assert.equal(golden.size,36);
  const db=install();
  try{
    // Migrations 144/150 attach the immutable signed-review triggers to the
    // native T3 event table created by migration 001 on an installed instance.
    db.exec(`CREATE TABLE orchestration_events(
      sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, aggregate_kind TEXT NOT NULL,
      stream_id TEXT NOT NULL, stream_version INTEGER NOT NULL, event_type TEXT NOT NULL, occurred_at TEXT NOT NULL,
      command_id TEXT, causation_event_id TEXT, correlation_id TEXT, actor_kind TEXT NOT NULL,
      payload_json TEXT NOT NULL, metadata_json TEXT NOT NULL, application_event_version INTEGER NOT NULL DEFAULT 1,
      UNIQUE(aggregate_kind,stream_id,stream_version))`);
    for(const statement of [...officeActivationSchema,...officeAcceptanceSchema])db.exec(statement);
    const c=call(db,owner,"organization.create",create()),scope=c.resultRef.scope;
    const order=call(db,owner,"workOrder.create",draft(scope,c.branchRevision)).resultRef.id;
    const cut=call(db,owner,"organization.get",live(scope)).readPoint;
    const fixed={mode:"at",branchId:scope.branchId,commitSeq:cut.commitSeq};
    const caps=call(db,owner,"capabilities.get",live(scope)).data;
    assert.deepEqual(new Set([...caps.availableOperations,...caps.disabledOperations.map((x:{operation:string})=>x.operation)]),new Set(golden.keys()));
    for(const spec of sobolOperations){
      const op=spec.operation;
      assert.equal(sobolOperationForTool(spec.mcpName),op);
      // Give each probe the same actual SQLite revision and authority.
      db.exec("SAVEPOINT route_probe");
      try{
        const example=golden.get(op)!;
        const input=JSON.parse(JSON.stringify(example).replaceAll("org-demo",scope.organizationId).replaceAll("branch-main",scope.branchId));
        if(op!=="organization.create")input.scope=scope;
        if(spec.kind==="query"){
          input.readPoint=op==="compare"?fixed:{mode:"live"};
          if(op==="compare")input.args={left:{scope,readPoint:fixed},right:{scope,readPoint:fixed},dimensions:["structure"]};
          if(op==="entity.get")input.args={entityId:order};
          if(op==="plan.get")input.args={workOrderId:order};
          if(op==="events.read")input.args={afterCommitSeq:0};
          if(op==="operation.get")input.args={operationId:c.operationId};
        }else{
          input.requestId=randomUUID();
          input.expected=op==="organization.create"?{policyRevision:1}:{policyRevision:1,branchRevision:cut.branchRevision,activationGeneration:0};
          if(op==="workOrder.create")input.args=draft(scope,cut.branchRevision).args;
          if(op==="budget.allocate"||op==="budget.adjust")input.args.sourceScope=scope;
          if(op==="checkpoint.create")input.args.fromReadPoint=fixed;
          if(op==="branch.configure")input.args.targetBranchId=scope.branchId;
          if(op==="workOrder.delegate")input.args.bounds.targetScope={...input.args.bounds.targetScope,branchId:scope.branchId,organizationId:scope.organizationId};
          if(op==="result.transfer"){
            input.args.source.scope={...input.args.source.scope,branchId:"comparison-source"};
            input.args.source.readPoint={...input.args.source.readPoint,branchId:"comparison-source"};
          }
        }
        const result=runOrg(db,null,officeProgram(owner,op,input)) as {error?:{code:string;detail:string}|null;data?:unknown;status?:string};
        assert.doesNotMatch(result.error?.detail??"",/No qualified handler|Unknown operation/i,op);
        if(spec.kind==="query" && op!=="acceptance.get"&&op!=="artifact.get")assert.ok(result.data,op+": "+JSON.stringify(result.error));
        else assert.ok(result.data||result.status||result.error,op);
      }finally{db.exec("ROLLBACK TO route_probe");db.exec("RELEASE route_probe");}
    }
    const [member]=call(db,owner,"organization.get",live(scope)).data.entities.filter((e:{kind:string})=>e.kind==="matryoshka");
    const task=call(db,owner,"workOrder.create",{...draft(scope,cut.branchRevision),args:{...draft(scope,cut.branchRevision).args,assigneeId:member.id}});
    orgTransaction(db,{op:"resume",branch:scope.branchId,root:null,scope:"subtree",expected:task.branchRevision,request:"office-qualification-release"});
    const after=call(db,owner,"branches.list",live(scope)),branch=after.data.items.find((row:{id:string})=>row.id===scope.branchId);
    const paused=call(db,owner,"scope.pause",{scope:{...scope,rootId:member.id,extent:"self"},requestId:randomUUID(),
      expected:{branchRevision:after.readPoint.branchRevision,activationGeneration:branch.activationGeneration,policyRevision:branch.policyRevision},args:{reason:"Pause this worker"}});
    assert.equal(paused.status,"succeeded");
    assert.equal(runOrg(db,null,orgAdmissionProgram(task.resultRef.id)).reason,"paused");
    assert.equal(call(db,owner,"entity.get",live(scope,{entityId:task.resultRef.id})).data.entity.executionState,"paused");
  }finally{db.close();}
});

test("a scoped MCP observer sees another principal's committed work without its private receipt or sibling details",()=>{
  const db=install();
  try{
    db.prepare("UPDATE auth_sessions SET subject=?,scopes=? WHERE session_id='paired'").run("mcp-client",'["orchestration:read"]');
    const c=call(db,owner,"organization.create",create()),scope=c.resultRef.scope;
    const org=call(db,owner,"organization.get",live(scope)).data;
    const own={...scope,rootId:org.advisorId},reader:OfficeCaller={channel:"mcp",sessionId:"paired"};
    db.exec("BEGIN IMMEDIATE");
    const grant=runOrg(db,null,provisionProgram("owner",{op:"control.grant",requestId:randomUUID(),scope:own,
      expected:{policyRevision:1},target:{sessionId:"paired"},permissions:["sobol:history:read","sobol:read"]})) as {policyRevision:number;commitSeq:number};
    db.exec("COMMIT");
    const input=draft(scope,c.branchRevision);
    const visible=call(db,owner,"workOrder.create",{...input,expected:{...input.expected,policyRevision:grant.policyRevision},args:{...input.args,assigneeId:org.advisorId}});
    const hidden=call(db,owner,"workOrder.create",{...input,requestId:randomUUID(),expected:{...input.expected,
      branchRevision:visible.branchRevision,policyRevision:grant.policyRevision}});
    const feed=call(db,reader,"events.read",live(own,{afterCommitSeq:grant.commitSeq}));
    assert.equal(feed.data.deliveredThroughCommitSeq,hidden.commitSeq);
    assert.deepEqual(feed.data.events.map((e:{commitSeq:number})=>e.commitSeq),[visible.commitSeq]);
    const event=feed.data.events[0];
    assert.equal(event.subjectId,visible.resultRef.id);assert.equal(event.audit.actorRef,null);
    assert.equal(event.causationRequestId,null);assert.deepEqual(event.changedRefs,[]);
    assert.equal(call(db,reader,"operation.get",live(own,{operationId:visible.operationId})).error.code,"NOT_FOUND");
  }finally{db.close();}
});

test("generated fork budgets conserve holdings across allocations, retries and physical settlement", async (t)=>{
  const {officeActivationSchema}=await import("./officeActivationSchema.ts");
  const total=2000;
  const amount=(units:number)=>({money:{currency:"XTS",minorUnits:units},tokens:null,wallTimeMs:null});
  const seeds=[4387,8017,9001,42539];
  for(const seed of seeds) {
    let random=seed;
    const pick=(n:number)=>{random=(Math.imul(random,1664525)+1013904223)>>>0;return Math.floor(random/0x100000000*n);};
    const counts={adjusted:0,refused:0,reserved:0,settled:0,retried:0,unfundedResume:0};
    for(let schedule=0;schedule<8;schedule++){
      const db=install();
      const tx=<T>(program:Parameters<typeof runOrg<T>>[2]):T=>{
        db.exec("BEGIN IMMEDIATE");
        try{const result=runOrg(db,null,program);db.exec("COMMIT");return result;}
        catch(error){db.exec("ROLLBACK");throw error;}
      };
      try{
        for(const ddl of officeActivationSchema)db.exec(ddl);
        const initial=call(db,owner,"organization.create",create());
        type TestScope={organizationId:string;branchId:string;rootId:string|null;extent:"subtree"|"self"};
        const parent:TestScope=initial.resultRef.scope;
        const cas=(s:TestScope)=>{
          const read=call(db,owner,"branches.list",live(s));
          const branch=read.data.items.find((b:{id:string})=>b.id===s.branchId);
          return {policyRevision:branch.policyRevision,branchRevision:read.readPoint.branchRevision,activationGeneration:branch.activationGeneration};
        };
        const issue=(s:TestScope,op:SobolOperation,args:object):ReturnType<typeof call>=>call(db,owner,op,{scope:s,requestId:randomUUID(),expected:cas(s),args});
        const order=call(db,owner,"workOrder.create",draft(parent,initial.branchRevision));
        const pos=call(db,owner,"organization.get",live(parent)).readPoint;
        const checkpoint=issue(parent,"checkpoint.create",{fromReadPoint:{mode:"at",branchId:parent.branchId,commitSeq:pos.commitSeq},
          continuation:"portable",closureRequired:true,label:"Before funding"});
        assert.equal(checkpoint.status,"succeeded");
        const fork=issue(parent,"branch.fork",{checkpointRef:{id:checkpoint.resultRef.id,digest:checkpoint.resultRef.digest},
          name:"Experiment",initialState:"paused",continuation:"portable"});
        assert.equal(fork.status,"succeeded");
        const child:TestScope=fork.resultRef.scope;
        const blocked=issue(child,"scope.resume",{reason:"Resume before receipt of a child allocation"});
        assert.equal(blocked.error.code,"INSUFFICIENT_BUDGET");
        assert.equal(db.prepare("SELECT COUNT(*) n FROM sobol_control_native_orders").get()?.n,0);
        counts.unfundedResume++;
        const fund=JSON.parse(JSON.stringify(tx(openOfficeBudget("owner",{op:"control.fund",scope:parent,requestId:randomUUID(),
          expected:cas(parent),authorizationRef:{id:"funding-envelope",digest:"sha256:"+"a".repeat(64)},amount:amount(total),
          tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:1}}))));
        const opening=200+pick(total-400);
        const allocation=issue(parent,"budget.allocate",{sourceScope:parent,sourceBudgetId:fund.budgetId,sourceBudgetRevision:1,
          targetScope:child,targetExpected:cas(child),amount:amount(opening)});
        assert.equal(allocation.status,"succeeded");
        const childOrder=call(db,owner,"workOrders.list",live(child)).data.items[0].id;
        type Wallet={limit:number;spent:number;hold:number;revision:number;attempt:string|null};
        const wallets:Wallet[]=[{limit:total-opening,spent:0,hold:0,revision:2,attempt:null},
          {limit:opening,spent:0,hold:0,revision:1,attempt:null}];
        const scopes=[parent,child],orders=[order.resultRef.id,childOrder];
        for(let step=0;step<32;step++){
          const where=`seed=${seed} schedule=${schedule} step=${step}`;
          const side=pick(2),wallet=wallets[side]!,op=pick(3);
          if(op===0){
            const requested=1+pick(total-1),stale=pick(5)===0;
            const args={sourceScope:parent,sourceBudgetId:fund.budgetId,sourceBudgetRevision:wallets[0]!.revision-(stale?1:0),
              targetScope:child,targetExpected:cas(child),targetBudgetId:allocation.resultRef.id,
              targetBudgetRevision:wallets[1]!.revision,newLimit:amount(requested)};
            const cmd={scope:parent,requestId:randomUUID(),expected:cas(parent),args};
            const answer=call(db,owner,"budget.adjust",cmd);
            const enough=requested>=wallets[1]!.spent+wallets[1]!.hold && total-requested>=wallets[0]!.spent+wallets[0]!.hold;
            assert.equal(answer.status, !stale&&enough?"succeeded":"rejected",where);
            assert.deepEqual(call(db,ownerMcp,"budget.adjust",cmd),answer,where);
            counts.retried++;
            if(!stale&&enough){
              wallets[0]!.limit=total-requested;wallets[1]!.limit=requested;
              wallets[0]!.revision++;wallets[1]!.revision++;counts.adjusted++;
            }else counts.refused++;
          }else if(wallet.attempt===null){
            if(wallet.limit>wallet.spent){
              const attempt=`funding-${schedule}-${step}-${side}`;
              tx(chargeOfficeAttempt(orders[side],attempt,"reserve"));
              wallet.hold=wallet.limit-wallet.spent;wallet.attempt=attempt;wallet.revision++;counts.reserved++;
            }
          }else{
            const used=1+pick(Math.min(30,wallet.hold));
            tx(chargeOfficeAttempt(orders[side],wallet.attempt,"settle",used,0));
            tx(chargeOfficeAttempt(orders[side],wallet.attempt,"settle",used,0));
            wallet.spent+=used;wallet.hold=0;wallet.attempt=null;wallet.revision++;counts.settled++;counts.retried++;
          }
          let totalLimits=0;
          for(let i=0;i<2;i++){
            const actual=call(db,owner,"resources.get",live(scopes[i],{groupBy:"organization"})).data;
            const limit:number=actual.groups.reduce((n:number,g:{limit:{money:{minorUnits:number}}|null})=>n+(g.limit?.money.minorUnits??0),0);
            assert.deepEqual([limit,actual.total.spent.minorUnits,actual.total.reserved.minorUnits],
              [wallets[i]!.limit,wallets[i]!.spent,wallets[i]!.hold],where);
            totalLimits+=limit;
          }
          assert.equal(totalLimits,total,where);
        }
      }finally{db.close();}
    }
    assert.ok(Object.values(counts).every(n=>n>0),JSON.stringify({seed,counts}));
    t.diagnostic(JSON.stringify({seed,schedules:8,steps:256,counts}));
  }
});
test("a bound module keeper delegates from its own order with a narrowed escrow and current assignment",()=>{
  const directory=mkdtempSync(join(tmpdir(),"sobol-tool-persistence-"));
  const path=join(directory,"native.sqlite");
  let db=install(path);
  try {
    db.exec(`CREATE TABLE sobol_model_attempts(work_order_id TEXT,attempt_id TEXT PRIMARY KEY,state TEXT,generation INTEGER);
      CREATE TABLE sobol_tool_reservations(work_order_id TEXT,invocation_id TEXT PRIMARY KEY,action_digest TEXT,generation INTEGER);
      CREATE TABLE sobol_bindings(command_digest,generation,work_order_id,native_session_id,thread_id,provider_thread_id,run_id,attempt_id,provider_instance_id);
      CREATE TABLE orchestration_v2_projection_threads(thread_id,active_provider_thread_id,archived_at,deleted_at);
      CREATE TABLE orchestration_v2_projection_runs(run_id,thread_id,status,payload_json);
      CREATE TABLE orchestration_v2_projection_run_attempts(run_id,attempt_id,thread_id,provider_thread_id,status);
      CREATE TABLE orchestration_v2_projection_provider_threads(provider_thread_id,thread_id,status,owner_node_id,provider_session_id,payload_json);
      INSERT INTO orchestration_v2_projection_threads VALUES('thread','pt',NULL,NULL);
      INSERT INTO orchestration_v2_projection_runs VALUES('run','thread','running','{"activeAttemptId":"attempt"}');
      INSERT INTO orchestration_v2_projection_run_attempts VALUES('run','attempt','thread','pt','running');
      INSERT INTO orchestration_v2_projection_provider_threads VALUES('pt','thread','active',NULL,'ps','{"providerInstanceId":"engine","nativeThreadRef":{"strength":"strong","nativeId":"native"}}');`);
    for(const statement of [...delegationSchema,...officeDelegationSchema])db.exec(statement);
    const scope=call(db,owner,"organization.create",create()).resultRef.scope;
    const cas=()=>{
      const result=call(db,owner,"branches.list",live(scope));
      const branch=result.data.items.find((item:{id:string})=>item.id===scope.branchId);
      return {branchRevision:result.readPoint.branchRevision,activationGeneration:branch.activationGeneration,policyRevision:branch.policyRevision};
    };
    const structure=(args:object)=>call(db,owner,"structure.change",{scope,expected:cas(),requestId:randomUUID(),args}).resultRef.id;
    const org=call(db,owner,"organization.get",live(scope)).data;
    const root=org.entities.find((e:{parentId:string|null})=>e.parentId===null).id;
    const module=(name:string)=>structure({action:"create_module",parentId:root,guardianId:org.advisorId,name});
    const member=(parentId:string,name:string)=>structure({action:"create_matryoshka",parentId,name,definitionRef:{id:name,digest:"sha256:"+"1".repeat(64)}});
    const product=module("Product"),research=module("Research"),keeper=member(product,"Keeper");
    const builder=member(product,"Builder"),other=member(research,"Researcher");
    structure({action:"assign_role",entityId:keeper,role:"guardian"});
    const parent=call(db,owner,"workOrder.create",{...draft(scope,cas().branchRevision),args:{...draft(scope,0).args,assigneeId:keeper}}).resultRef.id;
    const parentScope={...scope,rootId:parent},key=(id:string)=>Buffer.from(id.split(".").at(-1)!,"base64url").toString();
    const criteriaRef=call(db,owner,"workOrders.list",live(scope)).data.items[0].criteriaRef;
    const tx=<T>(p:Parameters<typeof runOrg<T>>[2])=>{
      db.exec("BEGIN IMMEDIATE");try{const x=runOrg<T>(db,null,p);db.exec("COMMIT");return x;}catch(e){db.exec("ROLLBACK");throw e;}
    };
    const amount=(n:number)=>({money:{minorUnits:n,currency:"XTS"},tokens:n,wallTimeMs:null});
    tx(openOfficeBudget("owner",{op:"control.fund",scope:parentScope,requestId:randomUUID(),expected:cas(),
      authorizationRef:{id:"owner-budget",digest:"sha256:"+"e".repeat(64)},amount:amount(100),tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:1}}));
    const action=createHash("sha256").update(JSON.stringify(["shell","cat app.mjs"])).digest("hex");
    const deliver=createHash("sha256").update(JSON.stringify(["write_result","report.txt"])).digest("hex");
    tx(delegationProgram({op:"delegation.fund",branch:scope.branchId,request:"owner-native-root",expected:cas().branchRevision,order:key(parent),units:16,actions:[action,deliver]}));
    tx(provisionDelegation("owner",{op:"control.delegationProfile",branchId:scope.branchId,requestId:randomUUID(),
      expectedPolicyRevision:cas().policyRevision,parentWorkOrderId:parent,attemptUnits:12,actionClasses:{produce:[action,deliver]}}));
    assert.equal(runOrg(db,null,orgAdmissionProgram(parent)).allowed,false);
    orgTransaction(db,{op:"resume",branch:scope.branchId,scope:"subtree",root:null,request:"owner-live",expected:cas().branchRevision});
    db.prepare("INSERT INTO sobol_bindings VALUES ('binding',1,?,'native','thread','pt','run','attempt','engine')").run(parent);
    const selector={threadId:"thread",providerSessionId:"ps",providerInstanceId:"engine"};
    const actor:OfficeCaller={channel:"mcp",...selector,nativeSessionId:"native",generation:1,workOrderId:parent};
    const request=(assigneeId:string)=>({scope:parentScope,requestId:randomUUID(),expected:cas(),args:{
      title:"Build tally",description:"Use the bounded producer tools",assigneeId,parentWorkOrderId:parent,criteriaRef,
      bounds:{targetScope:{...scope,rootId:assigneeId},budget:amount(30),allowedActionClasses:["produce"]}}});
    assert.throws(()=>call(db,actor,"workOrder.delegate",request(builder)),/Permission is unavailable/);
    tx(provisionProgram("owner",{op:"control.grant",requestId:randomUUID(),scope:parentScope,expected:{policyRevision:cas().policyRevision},target:selector,permissions:["sobol:work:delegate"]}));
    assert.equal(call(db,actor,"workOrder.delegate",request(builder)).error.code,"FORBIDDEN");
    structure({action:"set_guardian",moduleRootId:product,guardianId:keeper});
    assert.equal(call(db,actor,"workOrder.delegate",request(other)).error.code,"SCOPE_MISMATCH");
    const req=request(builder),success=call(db,actor,"workOrder.delegate",req);
    assert.equal(success.status,"succeeded",JSON.stringify(success));
    assert.deepEqual(call(db,actor,"workOrder.delegate",req),success);
    const child=success.resultRef.id;
    const inspect=(id:string)=>runOrg(db,null,delegationProgram({op:"delegation.inspect",branch:scope.branchId,order:key(id)}));
    assert.equal(inspect(parent).available,4);
    assert.equal(inspect(child).units,12);
    assert.equal(inspect(child).parentOrderId,parent);
    assert.equal(inspect(child).admissible,true);
    assert.equal(db.prepare("SELECT count(*) AS n FROM sobol_delegation_grants WHERE parent_order=?").get(parent)?.n,1);
    const limit=(rootId:string)=>call(db,owner,"resources.get",live({...scope,rootId})).data.groups.reduce(
      (sum:number,row:{limit:{money:{minorUnits:number}}})=>sum+row.limit.money.minorUnits,0);
    assert.equal(limit(parent),70);
    assert.equal(limit(child),30);
    for(const statement of officeActivationSchema)db.exec(statement);
    db.exec("CREATE TABLE projection_projects(project_id,workspace_root,default_model_selection_json,archived_at,deleted_at)");
    const selection={instanceId:"engine",model:"local/fixture"};
    db.prepare("INSERT INTO projection_projects VALUES ('project','/workspace',?,NULL,NULL)").run(JSON.stringify(selection));
    const catalog=new Map([[nativeSelectionId(selection),selection]]);
    const childScope={...scope,rootId:child};
    const plan=(version:number|null)=>call(db,owner,"plan.set",{scope:childScope,expected:cas(),requestId:randomUUID(),args:{
      workOrderId:child,basedOnPlanVersion:version,steps:[{id:"build",text:"Build the tally",verify:"Grade two real browser clients"}]}});
    assert.equal(plan(null).status,"succeeded");
    const pinned=call(db,owner,"workOrder.assign",{scope,expected:cas(),requestId:randomUUID(),args:{workOrderId:child,assigneeId:other}});
    assert.equal(pinned.error.code,"FORBIDDEN");
    const pause=call(db,owner,"scope.pause",{scope:childScope,expected:cas(),requestId:randomUUID(),args:{reason:"Prepare only the delegated child"}});
    assert.equal(pause.status,"succeeded");
    const issued=JSON.parse(JSON.stringify(tx(officeProgram(owner,"scope.resume",{scope:childScope,expected:cas(),
      requestId:randomUUID(),args:{reason:"Issue one physically managed child"}},catalog,new Set(),"/workspace"))));
    assert.equal(issued.status,"accepted");
    const job=db.prepare("SELECT thread,message FROM sobol_control_native_orders WHERE order_id=?").get(child)!;
    db.prepare("UPDATE sobol_control_native_orders SET prepared=1 WHERE thread=?").run(job.thread!);
    tx(releasePreparedActivation(issued.operationId,catalog));
    const turn:SobolTurn={mcpCredentialId:"child-credential",mcpFingerprint:"b".repeat(64),t3ProviderSessionId:"child-provider-session",
      nativeMessageId:String(job.message),threadId:String(job.thread),runId:"child-run",
      attemptId:"run-attempt:run:run%3Athread%3Afixture%3Aordinal%3A1:attempt:1",
      providerThreadId:"child-provider",providerInstanceId:selection.instanceId,model:selection.model,
      driver:"opencode",sessionID:"child-native",catalogSelectionAvailable:true,physicalAdmissionSupported:true};
    const guardian=(guardianId:string)=>structure({action:"set_guardian",moduleRootId:product,guardianId});
    guardian(org.advisorId);
    assert.equal(inspect(child).admissible,false);
    assert.throws(()=>tx(admitOfficeNativeTurn(turn)),/native delegation is no longer authorized/);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_charges WHERE attempt=?").get(turn.attemptId)?.n,0);
    guardian(keeper);
    assert.equal(tx(admitOfficeNativeTurn(turn)),true);
    assert.equal(plan(1).error.code,"BINDING_STALE");
    db.prepare("INSERT INTO orchestration_v2_projection_threads VALUES (?,?,NULL,NULL)").run(turn.threadId,turn.providerThreadId);
    db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,'running',?)").run(turn.runId,turn.threadId,JSON.stringify({activeAttemptId:turn.attemptId}));
    db.prepare("INSERT INTO orchestration_v2_projection_run_attempts VALUES (?,?,?,?,'running')").run(turn.runId,turn.attemptId,turn.threadId,turn.providerThreadId);
    db.prepare("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?,?,'active',NULL,?,?)").run(turn.providerThreadId,turn.threadId,turn.t3ProviderSessionId!,
      JSON.stringify({providerInstanceId:turn.providerInstanceId,nativeThreadRef:{strength:"strong",nativeId:turn.sessionID}}));
    const boundActor=()=>tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!));
    assert.equal(boundActor()?.workOrder,child);
    for(const statement of [...officePhysicalSchema,...officePhysicalPriceSchema,...officeNativePlanSchema])db.exec(statement);
    db.exec("SAVEPOINT no_plan");
    const ordinary=runOrg(db,null,issuePhysicalGrant(turn.threadId,turn.attemptId));
    const identity={rootSession:turn.sessionID,sessionID:turn.sessionID,model:turn.model,turnAttempt:turn.attemptId};
    const capture=(context:string)=>tx(nativeWorkPlan(grant.bearer,{...identity,kind:"office.plan.capture",context}));
    assert.equal(ordinary.managedWorkPlan,undefined);
    assert.deepEqual(runOrg(db,null,nativeWorkPlan(ordinary.bearer,{...identity,kind:"office.plan.capture",context:"ordinary"})),{allowed:true,enabled:false});
    db.exec("ROLLBACK TO no_plan; RELEASE no_plan");
    // Supply the same immutable staged-input record and issued prompt as the owner import.
    const input={path:"incoming/spec.md",oid:"2".repeat(40),digest:"sha256:"+"9".repeat(64)};
    db.prepare("INSERT INTO sobol_control_input_imports VALUES(?,?,?)").run(randomUUID(),"1".repeat(64),JSON.stringify({
      purpose:"managed-work-plan",workOrderId:child,reviewInputPath:input.path,inputs:[input]}));
    db.prepare("UPDATE sobol_control_native_orders SET prompt=json_set(prompt,'$.reviewInput',json(?)) WHERE thread=?")
      .run(JSON.stringify(input),turn.threadId);
    const grant=tx(issuePhysicalGrant(turn.threadId,turn.attemptId));
    assert.equal(grant.managedWorkPlan,true);
    const first=capture("assistant-one");
    assert.equal(first.allowed && "requiresPlan" in first && first.requiresPlan,true);
    if(!("revision" in first))throw new Error("No native plan capture");
    const planBody={steps:[{text:"Produce both files",verify:"Run two browser clients"}]};
    const sha=createHash("sha256").update(JSON.stringify(planBody)).digest("hex");
    const record={...identity,kind:"office.plan.record",context:"assistant-one",callID:"invoke-one",plan:planBody,
      expectedRevision:first.revision,expectedDigest:first.digest};
    const admitted=(body:Record<string,unknown>)=>tx(nativeWorkPlan(grant.bearer,body));
    assert.deepEqual(admitted({...record,sessionID:"another-session"}),{allowed:false});
    assert.deepEqual(admitted(record),{allowed:false});
    const physical=(ctx:string,revision:number|null|undefined,digest:string|null|undefined)=>({...identity,kind:"office.model.reserve",
      attemptID:randomUUID(),logicalID:randomUUID(),bodyDigest:"3".repeat(64),endpoint:"http://127.0.0.1:34111/v1/chat/completions",
      requestKind:"primary",maxInputTokens:1,maxOutputTokens:1,maxWallMs:1000,planContext:{context:ctx,revision,digest}});
    const post1=physical("assistant-one",Number(first.revision),first.digest);
    assert.equal(tx(physicalAdmission(grant.bearer,post1)).allowed,true);
    const settled=(p:typeof post1)=>tx(physicalAdmission(grant.bearer,{...p,kind:"office.model.settle",inputTokens:1,outputTokens:1}));
    assert.equal(settled(post1).allowed,true);
    const receipt=admitted(record);
    assert.deepEqual(receipt,{allowed:true,enabled:true,context:record.context,callID:record.callID,revision:2,digest:sha});
    assert.deepEqual(admitted({...record,kind:"office.plan.receipt"}),receipt);
    assert.deepEqual(admitted(record),receipt);
    assert.deepEqual(admitted({...record,plan:{steps:[{text:"different",verify:"no"}]}}),{allowed:false});
    const next=capture("assistant-two");
    assert.equal("requiresPlan" in next && next.requiresPlan,false);
    const post2=physical("assistant-two",2,sha);
    assert.throws(()=>tx(physicalAdmission(grant.bearer,{...post2,planContext:{...post2.planContext,digest:"0".repeat(64)}})),/captured plan/);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_charges WHERE attempt=?").get(post2.attemptID)?.n,0);
    assert.equal(tx(physicalAdmission(grant.bearer,post2)).allowed,true);
    const graph=tx(historicalOrgGraph(scope.branchId));
    const nativeJob=db.prepare("SELECT * FROM sobol_control_native_orders WHERE thread=?").get(turn.threadId)!;
    const read=()=>tx(producerPlan(graph,graph.nodes.get(key(child))!,nativeJob,null));
    assert.throws(read,/settled physical request/);
    assert.equal(settled(post2).allowed,true);
    assert.deepEqual(read(),{revision:2,steps:planBody.steps,digest:"sha256:"+sha});
    assert.deepEqual(call(db,owner,"plan.get",live(childScope,{workOrderId:child})).data.planRef.digest,"sha256:"+sha);

    db.exec(`CREATE TABLE orchestration_events(
      sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, aggregate_kind TEXT NOT NULL,
      stream_id TEXT NOT NULL, stream_version INTEGER NOT NULL, event_type TEXT NOT NULL, occurred_at TEXT NOT NULL,
      command_id TEXT, causation_event_id TEXT, correlation_id TEXT, actor_kind TEXT NOT NULL,
      payload_json TEXT NOT NULL, metadata_json TEXT NOT NULL, application_event_version INTEGER NOT NULL DEFAULT 1,
      UNIQUE(aggregate_kind,stream_id,stream_version))`);
    const tool=(command:string,invocation:string,kind="office.tool.check",extra:Record<string,unknown>={}):{allowed:boolean;phase?:string;error?:string}=>
      tx(nativeToolAdmission(grant.bearer,{...identity,kind,context:"assistant-two",invocation,tool:"shell",input:{command},...extra}));
    assert.deepEqual(tool("cat app.mjs","old-post","office.tool.check",{context:"assistant-one"}),{allowed:false});
    assert.deepEqual(tool("cat app.mjs","wrong-actor","office.tool.check",{sessionID:"other"}),{allowed:false});
    assert.equal(tool("cat app.mjs","real-call").phase,"checked");
    const deny=tool("echo forbidden","refused-call");
    assert.equal(deny.error,"tool_forbidden");
    assert.deepEqual(tool("echo forbidden","refused-call"),deny);
    assert.deepEqual(tool("cat app.mjs","refused-call","office.tool.reserve"),{allowed:false});
    assert.equal(tool("cat app.mjs","real-call","office.tool.reserve").phase,"reserved");
    assert.deepEqual(tool("cat app.mjs","real-call","office.tool.reserve"),{allowed:false});
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM orchestration_events WHERE aggregate_kind='sobol-managed-tool'").get()?.n,2);
    // Both historical native receipts predate migration 157.
    for(const statement of officeToolEventSchema)db.exec(statement);
    db.close();db=new DatabaseSync(path);db.exec("PRAGMA foreign_keys=ON; PRAGMA recursive_triggers=OFF");
    const saved=db.prepare("SELECT * FROM orchestration_events WHERE aggregate_kind='sobol-managed-tool' ORDER BY sequence").all();
    assert.equal(saved.length,2);
    for(const ev of saved)assert.equal(JSON.parse(String(ev.metadata_json)).openCodeProductTree,openCodeProductTree);
    const normal=db.prepare(`INSERT INTO orchestration_events(
      event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,actor_kind,payload_json,metadata_json
      ) VALUES('other','thread','normal',1,'updated','now','server','{}','{}')`).run().lastInsertRowid;
    for(const ev of saved){
      assert.throws(()=>db.prepare("DELETE FROM orchestration_events WHERE sequence=?").run(ev.sequence!),/immutable managed tool receipt/);
      assert.throws(()=>db.prepare("UPDATE orchestration_events SET payload_json='{}' WHERE event_id=?").run(ev.event_id!),/immutable managed tool receipt/);
      for(const [seq,id,kind,ver] of [[ev.sequence!,"new","thread",2],[null,ev.event_id!,"thread",2],[null,"new","sobol-managed-tool",ev.stream_version!]] as const){
        assert.throws(()=>db.prepare(`INSERT OR REPLACE INTO orchestration_events
          (sequence,event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,actor_kind,payload_json,metadata_json)
          VALUES(?,?,?,?,?,'replace','now','server','{}','{}')`).run(seq,id,kind,ev.stream_id!,ver),/immutable managed tool receipt/);
      }
      assert.throws(()=>db.prepare("UPDATE OR REPLACE orchestration_events SET event_id=? WHERE sequence=?").run(ev.event_id!,normal),/immutable managed tool receipt/);
    }
    assert.equal(db.prepare("UPDATE orchestration_events SET payload_json='{}' WHERE sequence=?").run(normal).changes,1);
    assert.equal(db.prepare("DELETE FROM orchestration_events WHERE sequence=?").run(normal).changes,1);
    assert.deepEqual(db.prepare("SELECT * FROM orchestration_events WHERE aggregate_kind='sobol-managed-tool' ORDER BY sequence").all(),saved);
    assert.deepEqual(tool("cat app.mjs","real-call","office.tool.reserve"),{allowed:false});
    assert.deepEqual(tool("echo forbidden","refused-call"),deny);
    assert.equal(tool("cat app.mjs","new-call","office.tool.reserve").phase,"reserved");
    assert.equal(tool("echo forbidden","new-refusal").error,"tool_forbidden");
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM orchestration_events WHERE aggregate_kind='sobol-managed-tool'").get()?.n,4);
    const result=(filename:string)=>tool("","deliver","office.tool.reserve",{tool:"write_result",input:{filename}});
    assert.deepEqual(result("../report.txt"),{allowed:false});
    assert.equal(result("report.txt").phase,"reserved");
    assert.deepEqual(result("report.txt"),{allowed:false});
    assert.equal(tool("","input","office.tool.check",{tool:"read_workspace",input:{filename:"report.txt"}}).error,"tool_forbidden");
    assert.equal(tool("cat app.mjs","later-revoked").phase,"checked");
    guardian(org.advisorId);
    assert.throws(()=>tool("cat app.mjs","later-revoked","office.tool.reserve"),/Stale managed producer/);
    assert.equal(boundActor(),undefined);
    assert.equal(tx(nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId!,true)),undefined);
    guardian(keeper);
    const requestWork=call(db,owner,"workOrder.create",{scope,expected:cas(),requestId:randomUUID(),args:{
      ...draft(scope,0).args,assigneeId:keeper,parentWorkOrderId:parent,criteria:{kind:"ref",ref:criteriaRef}}}).resultRef.id;
    const ownScope={...scope,rootId:requestWork};
    const native={channel:"mcp" as const,threadId:"thread",providerInstanceId:"engine",registryCredentialId:"keeper-credential"};
    const point=cas();
    db.prepare(`INSERT INTO sobol_control_activations(id,branch,org,root,extent,request,caller,principal,policy,generation,revision,status)
      VALUES('keeper-a',?,?,?,'subtree','keeper-r',?,'installation-owner',?,?,?,'running')`).run(
      scope.branchId,scope.organizationId,key(requestWork),JSON.stringify(owner),point.policyRevision,point.activationGeneration-1,point.branchRevision);
    db.prepare(`INSERT INTO sobol_control_native_orders(thread,activation,order_id,order_key,project,model_id,workspace_key,instance,model,title,prompt,
      create_id,dispatch_id,message,run,attempt,provider_thread,provider_session,native_session,prepared,submitted,settled,credential_id,mcp_policy)
      VALUES('thread','keeper-a',?,?,'project','registered','keeper-ws','engine','local/fixture','Request review','{}','kc','kd','km',
      'run','attempt','pt','ps','native',1,1,0,'keeper-credential',?)`).run(requestWork,key(requestWork),point.policyRevision);
    tx(provisionProgram("owner",{op:"control.grant",requestId:randomUUID(),scope:ownScope,expected:{policyRevision:cas().policyRevision},
      target:selector,permissions:["sobol:acceptance:request"]}));
    assert.throws(()=>tx(provisionProgram("owner",{op:"control.grant",requestId:randomUUID(),scope:childScope,
      expected:{policyRevision:cas().policyRevision},target:selector,permissions:["sobol:acceptance:request"]})),/subtree/);
    for(const statement of officeAcceptanceSchema.filter(s=>!s.includes("ON orchestration_events")))db.exec(statement);
    const dir=mkdtempSync(join(tmpdir(),"keeper-request-")),old=process.env.SOBOL_ORG_GIT_DIR;
    try{
      execFileSync("git",["init","-q","--bare",dir]);process.env.SOBOL_ORG_GIT_DIR=dir;
      const content="the actual child result",path="results/app.mjs";
      const oid=execFileSync("git",["--git-dir",dir,"hash-object","-w","--stdin"],{input:content}).toString().trim();
      const tree=execFileSync("git",["--git-dir",dir,"mktree"],{input:""}).toString().trim();
      const previous=tx(historicalOrgGraph(scope.branchId)),workspace=db.prepare("SELECT workspace_key FROM sobol_control_native_orders WHERE thread=?").get(job.thread!)!;
      tx(recordNativeOrderWorkspace(previous,key(child),String(workspace.workspace_key),tree,[{name:path,oid}]));
      const artifactKey=officeFileKey(key(child),path,oid),artifactRef={id:instanceId(previous.namespace,artifactKey),digest:"sha256:"+createHash("sha256").update(content).digest("hex")};
      const requestReview=(args={producerWorkOrderId:child,artifactRef,criteriaRef})=>({scope:ownScope,requestId:randomUUID(),expected:cas(),args});
      const publish=(input:ReturnType<typeof requestReview>)=>call(db,native,"acceptance.request",input);
      assert.equal(publish(requestReview()).error.code,"EVIDENCE_INVALID");
      db.prepare("UPDATE sobol_control_native_orders SET prepared=1,submitted=1,settled=1,sealed_tree=? WHERE thread=?").run(tree,job.thread!);
      db.prepare("UPDATE orchestration_v2_projection_runs SET status='completed' WHERE run_id=?").run(turn.runId);
      db.prepare("UPDATE orchestration_v2_projection_run_attempts SET status='completed' WHERE attempt_id=?").run(turn.attemptId);
      db.prepare("INSERT INTO sobol_control_native_results VALUES(?,?,?,?)").run(job.thread!,artifactKey,path,oid);
      const wrong=requestReview();wrong.args.artifactRef={...artifactRef,digest:"sha256:"+"0".repeat(64)};
      assert.equal(publish(wrong).error.code,"ARTIFACT_CHANGED");
      guardian(org.advisorId);assert.equal(publish(requestReview()).error.code,"FORBIDDEN");
      guardian(keeper);
      const cmd=requestReview(),succeeded=publish(cmd);
      assert.equal(succeeded.status,"succeeded",JSON.stringify(succeeded));
      assert.equal(succeeded.audit.actorRef,"native:thread");
      assert.deepEqual(publish(cmd),succeeded);
      assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_office_review_requests WHERE producer_origin=?").get(child)?.n,1);
    }finally{
      if(old===undefined)delete process.env.SOBOL_ORG_GIT_DIR;else process.env.SOBOL_ORG_GIT_DIR=old;
      rmSync(dir,{recursive:true,force:true});
    }

  } finally { db.close(); rmSync(directory,{recursive:true,force:true}); }
});

test("MC-28 owner bootstrap permit is for one registered writable client and one canonical intent",()=>{
  const db=install();
  try {
    for(const q of bootstrapPermitSchema)db.exec(q);
    for(const [id,scope] of [["delegate","orchestration:operate"],["other","orchestration:operate"],["observer","orchestration:read"]] as const)
      db.prepare("INSERT INTO auth_sessions VALUES(?, 'mcp-client', ?, '2100-01-01',NULL)").run(id,JSON.stringify([scope]));
    const caller={channel:"mcp" as const,sessionId:"delegate"};
    const first=create("Isolated paused instance");
    const invoke=(input=first,subject:OfficeCaller=caller)=>call(db,subject,"organization.create",input);
    const grant=(input=first,subject="delegate",session="owner",op="control.approveBootstrap")=>{
      db.exec("BEGIN IMMEDIATE");
      try { const out=runOrg(db,null,provisionBootstrap(session,{op,targetSessionId:subject,input}));
        db.exec("COMMIT");return out; }
      catch(e){db.exec("ROLLBACK");throw e;}
    };
    assert.throws(()=>invoke(),/approval/);
    assert.throws(()=>grant(first,"delegate","paired"),/owner approval/);
    assert.throws(()=>grant(first,"owner"),/native MCP client/);
    assert.throws(()=>grant(first,"observer"),/native MCP client/);
    assert.throws(()=>grant({...first,expected:{policyRevision:999}}),/policy changed/);
    const granted=grant();
    assert.deepEqual(grant(),granted);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_branches").get()?.n,0);
    assert.throws(()=>invoke(first,{channel:"mcp",sessionId:"other"}),/current approval/);
    assert.throws(()=>invoke(first,{channel:"office",sessionId:"delegate"}),/current approval/);
    assert.throws(()=>invoke({...first,args:{...first.args,name:"Substitute"}}),/intent differs/);
    assert.throws(()=>grant(first,"other"),/different recipient/);
    const cancelled=create("Denied after revocation");
    grant(cancelled);grant(cancelled,"delegate","owner","control.revokeBootstrap");
    assert.throws(()=>invoke(cancelled),/current approval/);
    const ended=create("Denied after credential revocation");
    grant(ended,"other");db.prepare("UPDATE auth_sessions SET revoked_at='2026-11-30' WHERE session_id='other'").run();
    assert.throws(()=>invoke(ended,{channel:"mcp",sessionId:"other"}),/expired or revoked/);
    const allowed=invoke();
    assert.equal(allowed.status,"succeeded");assert.equal(allowed.audit.channel,"mcp");
    assert.equal(allowed.audit.actorRef,"session:"+hash("delegate"));
    assert.deepEqual(invoke(),allowed);
    assert.deepEqual(invoke(first,owner),allowed);
    assert.equal(db.prepare("SELECT creator FROM sobol_control_branches WHERE branch=?").get(allowed.resultRef.scope.branchId)?.creator,"installation-owner");
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_branches").get()?.n,1);
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_grants").get()?.n,0);
    const graph=runOrg(db,null,historicalOrgGraph(allowed.resultRef.scope.branchId));
    assert.equal(graph.fences.size,1);
    assert.equal([...graph.nodes.values()].filter(n=>n.kind==="budget").length,0);
    assert.throws(()=>call(db,caller,"organization.get",live(allowed.resultRef.scope)),/Permission is unavailable/);
    assert.throws(()=>invoke(create("Second unapproved organization")),/approval/);
    assert.throws(()=>db.prepare("UPDATE sobol_control_bootstrap_permits SET operation=NULL WHERE request=?").run(first.requestId),/immutable/);
    grant(first,"delegate","owner","control.revokeBootstrap");
    assert.throws(()=>invoke(),/current approval/);
    assert.deepEqual(invoke(first,owner),allowed);
  } finally {db.close();}
});

test("the installation owner imports immutable native Git bytes before the first organization",async()=>{
  const db=install(),dir=mkdtempSync(join(tmpdir(),"sobol-pre-org-input-"));
  try{
    const counts=()=>["sobol_control_branches","sobol_control_commits","sobol_control_grants"].map(table=>
      db.prepare("SELECT count(*) AS n FROM "+table).get()?.n);
    assert.deepEqual(counts(),[0,0,0]);
    assert.throws(()=>runOrg(db,null,installationAssetOwner("paired")),/requires the owner/);
    runOrg(db,null,installationAssetOwner("owner"));
    const file={path:"nested/input",contentBase64:Buffer.from("original bytes").toString("base64"),executable:false};
    const body={op:"control.importAssets",files:[file]};
    assert.throws(()=>parseInstallationAssets({...body,scope:{}}),/nonempty/);
    assert.throws(()=>parseInstallationAssets({...body,files:[{...file,path:"../outside"}]}),/Invalid native input/);
    const files=parseInstallationAssets(body);
    execFileSync("git",["init","-q","--bare",dir]);
    const receipt=await retainInstallationAssets(files,dir);
    assert.equal(execFileSync("git",["--git-dir",dir,"rev-parse","refs/sobol/assets/"+receipt.tree]).toString().trim(),receipt.tree);
    assert.deepEqual(execFileSync("git",["--git-dir",dir,"show",receipt.tree+":"+file.path]),Buffer.from("original bytes"));
    assert.deepEqual(await retainInstallationAssets(files,dir),receipt);
    assert.deepEqual(counts(),[0,0,0]);
  }finally{db.close();rmSync(dir,{recursive:true,force:true});}
});


test("a bootstrap pinned to a Git advisor definition verifies its digest and signature without granting its profile",async()=>{
  const db=install(),dir=mkdtempSync(join(tmpdir(),"sobol-advisor-definition-")),old=process.env.SOBOL_ORG_GIT_DIR;
  try {
    execFileSync("git",["init","-q","--bare",dir]);process.env.SOBOL_ORG_GIT_DIR=dir;
    const {privateKey,publicKey}=generateKeyPairSync("ed25519");
    const body={authorityProfile:"Proposed study and inspection",role:"advisor",schema:"sobol.advisor-definition.v1"};
    const doc={body,spki:publicKey.export({format:"der",type:"spki"}).toString("base64"),
      signature:sign(null,Buffer.from(JSON.stringify(body)),privateKey).toString("base64")};
    async function persist(envelope:typeof doc){
      const bytes=Buffer.from(JSON.stringify(envelope));
      const files=parseInstallationAssets({op:"control.importAssets",files:[
        {path:"advisor.json",executable:false,contentBase64:bytes.toString("base64")}]});
      const saved=await retainInstallationAssets(files,dir);
      const {oid,digest}=saved.inputs[0]!;
      return {id:"sobol.definition.git."+oid,digest};
    }
    const ref=await persist(doc);
    const attempt=(definition:typeof ref,caller=owner)=>{
      const x=create();return call(db,caller,"organization.create",{...x,args:{...x.args,advisorDefinitionRef:definition}});
    };
    assert.throws(()=>attempt(ref,rival),/Installation owner|current approval/);
    assert.equal(attempt({...ref,digest:"sha256:"+"0".repeat(64)}).error.code,"EVIDENCE_INVALID");
    const changed=await persist({...doc,body:{...body,authorityProfile:"Change the original signed profile"}});
    assert.equal(attempt(changed).error.code,"EVIDENCE_INVALID");
    assert.equal(db.prepare("SELECT count(*) AS n FROM sobol_control_branches").get()?.n,0);
    const accepted=attempt(ref);assert.equal(accepted.status,"succeeded");
    const scope=accepted.resultRef.scope,graph=runOrg(db,null,historicalOrgGraph(scope.branchId));
    const advisor=[...graph.nodes.values()].find(e=>e.kind==="matryoshka")!;
    assert.deepEqual(advisor.refs,[{kind:"advisor-definition",oid:ref.id.split(".").at(-1)}]);
    assert.deepEqual(JSON.parse(advisor.text!).officeV1.definitionRef,ref);
    assert.equal(db.prepare("SELECT count(*) AS n FROM sobol_control_grants").get()?.n,0);
  } finally {
    if(old===undefined)delete process.env.SOBOL_ORG_GIT_DIR; else process.env.SOBOL_ORG_GIT_DIR=old;
    db.close();rmSync(dir,{recursive:true,force:true});
  }
});
