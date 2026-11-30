import assert from "node:assert/strict";
import {randomUUID} from "node:crypto";
import {mkdtempSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {test} from "node:test";
import type {SobolOperation} from "@t3tools/contracts/sobol-office";
import {orgSchema} from "./orgSchema.ts";
import {nativeHistorySchema} from "./officeNativeHistory.ts";
import {officeBudgetSchema} from "./officeBudgetSchema.ts";
import {chargeOfficeAttempt,openOfficeBudget} from "./officeBudget.ts";
import {officeSchema} from "./officeSchema.ts";
import {officeProgram} from "./officeProgram.ts";
import {type OfficeCaller} from "./officeAuthority.ts";
import {orgAdmissionProgram,orgTransaction,recordOrgDecisionProgram,runOrg} from "./orgTime.ts";

const owner:OfficeCaller={channel:"office",sessionId:"owner"};
const ownerMcp:OfficeCaller={channel:"mcp",sessionId:"owner"};
const rival:OfficeCaller={channel:"office",sessionId:"paired"};
const create=(name="Research")=>({requestId:randomUUID(),expected:{policyRevision:1},
  args:{name,advisorDefinitionRef:{id:"advisor-definition",digest:"sha256:"+"a".repeat(64)},initialState:"paused"}});
function install(path=":memory:"){
  const db=new DatabaseSync(path);
  db.exec("PRAGMA foreign_keys=ON");
  for(const statement of [...orgSchema,...officeSchema,...nativeHistorySchema,...officeBudgetSchema])db.exec(statement);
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
    assert.deepEqual(same,created);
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
test("failure after entity writes cannot commit half a draft or acknowledgement",()=>{
  const db=install();
  try{
    const created=call(db,owner,"organization.create",create()),scope=created.resultRef.scope;
    db.exec("CREATE TRIGGER crash_before_ack BEFORE INSERT ON sobol_control_commits BEGIN SELECT RAISE(ABORT,'injected crash'); END");
    const input=draft(scope,3);
    assert.throws(()=>call(db,owner,"workOrder.create",input),/injected crash/);
    assert.equal(db.prepare("SELECT MAX(rev) AS rev FROM sobol_org_events").get()?.rev,3);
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
        amount:{money:{currency:"XTS",minorUnits:50},tokens:40,wallTimeMs:null}}});
    assert.equal(allocate.status,"succeeded");
    native(chargeOfficeAttempt(order.resultRef.id,"first","reserve"));
    const hold=call(db,owner,"resources.get",live(target)).data.total;
    assert.equal(hold.reserved.minorUnits,50);assert.equal(hold.spent.minorUnits,0);
    assert.throws(()=>native(chargeOfficeAttempt(order.resultRef.id,"second","reserve")),/exhausted/);
    native(chargeOfficeAttempt(order.resultRef.id,"first","settle",17,5));
    native(chargeOfficeAttempt(order.resultRef.id,"first","settle",17,5));
    const settled=call(db,owner,"resources.get",live(target)).data.total;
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
