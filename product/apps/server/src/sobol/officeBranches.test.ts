import assert from "node:assert/strict";
import { newOfficeId } from "./officePlatform.ts";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { parseSobolOutput, type SobolOperation } from "@t3tools/contracts/sobol-office";
import { hash } from "./officeAuthority.ts";
import { officeBranchSchema } from "./officeBranchSchema.ts";
import { nativeHistorySchema } from "./officeNativeHistory.ts";
import {chargeOfficeAttempt,openOfficeBudget} from "./officeBudget.ts";
import {officeBudgetSchema} from "./officeBudgetSchema.ts";
import {provisionProgram} from "./officeProvision.ts";
import {type OfficeCaller,type Program,type Scope} from "./officeAuthority.ts";
import { officeSchema } from "./officeSchema.ts";
import { orgSchema } from "./orgSchema.ts";
import { runOrg } from "./orgTime.ts";
import { officeProgram } from "./officeProgram.ts";

test("a fixed cut forks into a paused unfunded branch, and a lost acknowledgement cannot create another child", () => {
  const db = new DatabaseSync(":memory:");
  try {
    db.exec("PRAGMA foreign_keys=ON");
    for (const ddl of [...orgSchema,...officeSchema,...officeBranchSchema,...nativeHistorySchema]) db.exec(ddl);
    db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
      INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
    const call = <O extends SobolOperation>(op:O, input:unknown) => {
      db.exec("BEGIN IMMEDIATE");
      try {
        const result = parseSobolOutput(op,runOrg(db,null,officeProgram({channel:"office",sessionId:"owner"},op,input)));
        db.exec("COMMIT");
        return result;
      } catch (error) { db.exec("ROLLBACK"); throw error; }
    };
    const org = call("organization.create",{requestId:newOfficeId(),expected:{policyRevision:1},
      args:{name:"Research",advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)},initialState:"paused"}});
    assert.equal(org.status,"succeeded");
    assert.ok(org.resultRef);
    const scope = org.resultRef.scope;
    const expected = {branchRevision:org.branchRevision,policyRevision:1,activationGeneration:0};
    const sourceCut = {mode:"at",branchId:scope.branchId,commitSeq:org.commitSeq};
    const command = {requestId:newOfficeId(),scope,expected,args:{
      fromReadPoint:sourceCut,continuation:"portable",label:"Before drafting",closureRequired:true}};
    const point = call("checkpoint.create",command);
    assert.equal(point.status,"succeeded");
    assert.ok(point.resultRef?.digest);
    assert.equal(point.commitSeq,db.prepare("SELECT MAX(seq) AS n FROM sobol_control_commits").get()?.n,"checkpoint reports the canonical commit sequence");
    assert.ok(point.commitSeq>org.commitSeq);
    assert.equal(point.branchRevision,org.branchRevision);
    assert.deepEqual(call("checkpoint.create",command),point);
    const before = call("checkpoints.list",{scope,readPoint:sourceCut,args:{}});
    assert.ok("data" in before);
    assert.equal(before.data.items.length,0);

    const late = call("workOrder.create",{scope,expected,requestId:newOfficeId(),args:{title:"Added later",
      description:"Check for historical leakage",criteria:{kind:"draft",draft:{items:[{
        id:"frozen",description:"Absent in the fork",verification:{kind:"test",instruction:"Read the child branch and verify that this order is absent"},required:true}]}},
      assigneeId:null,priority:"normal",parentWorkOrderId:null}});
    assert.equal(late.status,"succeeded");
    const fork = {scope,expected:{...expected,branchRevision:late.branchRevision},requestId:newOfficeId(),
      args:{name:"Historical branch",checkpointRef:{id:point.resultRef.id,digest:point.resultRef.digest},
        initialState:"paused",continuation:"portable"}};
    const child = call("branch.fork",fork);
    assert.equal(child.status,"succeeded");
    assert.deepEqual(call("branch.fork",fork),child);
    assert.ok(child.resultRef);
    const childScope = child.resultRef.scope;
    assert.notEqual(childScope.branchId,scope.branchId,"fork receipt names an independent branch");
    const read = (s:typeof scope) => ({scope:s,readPoint:{mode:"live"},args:{}});
    const old = call("organization.get",read(scope)), next = call("organization.get",read(childScope));
    assert.ok("data" in old && "data" in next);
    assert.equal(old.readPoint.branchRevision,late.branchRevision);
    assert.equal(next.data.entities.length,2);
    assert.ok(next.data.entities.every(e=>e.executionState==="paused"),"child pause survived replay");
    const linked=next.data.entities.filter(e=>e.parentId!==null);
    assert.ok(linked.length>0 && linked.every(e=>next.data.entities.some(p=>p.id===e.parentId)),"fork internal edges point into the child namespace");
    assert.ok(next.data.entities.every(e=>old.data.entities.some(x=>x.originId===e.originId && x.id!==e.id)));
    const listed = call("branches.list",{...read(scope),args:{parentBranchId:scope.branchId}});
    assert.ok("data" in listed);
    assert.deepEqual(listed.data.items.map(b=>[b.id,b.sourceCheckpoint?.digest,b.sourceReadPoint?.commitSeq]),
      [[childScope.branchId,point.resultRef.digest,org.commitSeq]]);
    const sides = {left:{scope,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:late.commitSeq}},
      right:{scope:childScope,readPoint:{mode:"at",branchId:childScope.branchId,commitSeq:child.commitSeq}},
      dimensions:["structure","state","results","cost","performance"]};
    const compared = call("compare",{scope,readPoint:sides.left.readPoint,args:sides});
    assert.ok("data" in compared);
    assert.equal(compared.data.commonAncestorReadPoint?.commitSeq,org.commitSeq);
    assert.equal(compared.data.items.filter(e=>e.change==="removed").length,2);
    assert.ok(compared.data.items.some(e=>e.leftId && e.rightId && e.leftId!==e.rightId));
    assert.equal(compared.data.leftIncrementalMetrics.spent,null);
    assert.equal(compared.data.comparability.status,"unknown");
    assert.throws(()=>call("compare",{scope,readPoint:sourceCut,args:sides}));
    const crossed = call("compare",{scope,readPoint:sides.left.readPoint,args:{...sides,right:{...sides.right,scope:{...childScope,organizationId:"alternate"}}}});
    assert.ok("error" in crossed);
    assert.equal(crossed.error.code,"FORBIDDEN");
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_grants WHERE branch=?").get(childScope.branchId)?.n,0);
    const stale = call("branch.fork",{...fork,requestId:newOfficeId(),args:{...fork.args,
      checkpointRef:{...fork.args.checkpointRef,digest:"sha256:"+"b".repeat(64)}}});
    assert.equal(stale.status,"rejected");
    assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_lineage").get()?.n,1);
    db.prepare("INSERT INTO auth_sessions VALUES(?,?,?,?,NULL)").run("child-reader","mcp-client",'["orchestration:read"]',"2100-01-01");
    db.prepare("INSERT INTO sobol_control_grants VALUES(?,?,?,?,0)").run("session:"+hash("child-reader"),childScope.branchId,"","sobol:history:read");
    const childBranches=(args:unknown)=>parseSobolOutput("branches.list",runOrg(db,null,
      officeProgram({channel:"mcp",sessionId:"child-reader"},"branches.list",{...read(childScope),args})));
    const restricted=childBranches({});
    assert.ok("data" in restricted);
    assert.equal(restricted.data.items.length,1);
    assert.equal(restricted.data.items[0]!.sourceReadPoint,null);
    assert.equal(restricted.data.items[0]!.parentBranchId,null);
    const guess=childBranches({parentBranchId:scope.branchId});
    assert.ok("data" in guess);
    assert.deepEqual(guess.data.items,[]);
  } finally { db.close(); }
});

test("two fixed cuts charge only their own post-fork usage and keep current resource authority separate",()=>{
  const db=new DatabaseSync(":memory:");
  try{
    db.exec("PRAGMA foreign_keys=ON");
    for(const ddl of [...orgSchema,...officeSchema,...officeBranchSchema,...nativeHistorySchema,...officeBudgetSchema])db.exec(ddl);
    db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
      INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL),
      ('reader','mcp-client','["orchestration:read"]','2100-01-01',NULL)`);
    const owner:OfficeCaller={channel:"office",sessionId:"owner"},reader:OfficeCaller={channel:"mcp",sessionId:"reader"};
    const tx=<T>(program:Program<T>):T=>{
      db.exec("BEGIN IMMEDIATE");
      try{const result=runOrg(db,null,program);db.exec("COMMIT");return result;}
      catch(error){db.exec("ROLLBACK");throw error;}
    };
    const call=(op:SobolOperation,input:unknown,actor=owner as OfficeCaller)=>JSON.parse(JSON.stringify(tx(officeProgram(actor,op,input))));
    const org=call("organization.create",{requestId:newOfficeId(),expected:{policyRevision:1},
      args:{name:"Laboratory",advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)},initialState:"paused"}});
    const scope:Scope=org.resultRef.scope;
    const live=(s:Scope)=>({scope:s,readPoint:{mode:"live"},args:{}});
    const cas=(s:Scope)=>{
      const b=call("branches.list",live(s));
      const v=b.data.items.find((row:{id:string})=>row.id===s.branchId);
      return {policyRevision:v.policyRevision,branchRevision:b.readPoint.branchRevision,activationGeneration:v.activationGeneration};
    };
    const command=(op:SobolOperation,s:Scope,args:unknown)=>{
      const out=call(op,{requestId:newOfficeId(),scope:s,expected:cas(s),args});
      assert.equal(out.status,"succeeded",JSON.stringify(out.error));return out;
    };
    const draft={title:"Same workload",description:"Retain the original inputs.",criteria:{kind:"draft",draft:{items:[{
      id:"text",description:"Matches source",verification:{kind:"test",instruction:"Compare exact bytes"},required:true}]}},
      assigneeId:null,parentWorkOrderId:null,priority:"normal"};
    const order=command("workOrder.create",scope,draft);
    const fund=JSON.parse(JSON.stringify(tx(openOfficeBudget("owner",{op:"control.fund",scope,expected:cas(scope),requestId:newOfficeId(),
      authorizationRef:{id:"original-envelope",digest:"sha256:"+"1".repeat(64)},amount:{money:{currency:"XTS",minorUnits:100},tokens:200,wallTimeMs:null},
      tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:2}}))));
    const charge=(orderId:string,attempt:string,input:number,output:number)=>{
      tx(chargeOfficeAttempt(orderId,attempt,"reserve"));tx(chargeOfficeAttempt(orderId,attempt,"settle",input,output));
    };
    charge(order.resultRef.id,"before",3,2); // 7 money, 5 tokens
    const cut=(s:Scope)=>({mode:"at",branchId:s.branchId,commitSeq:call("organization.get",live(s)).readPoint.commitSeq});
    const from=cut(scope);
    const cp=command("checkpoint.create",scope,{fromReadPoint:from,continuation:"portable",closureRequired:true,label:"After baseline"});
    const child=command("branch.fork",scope,{checkpointRef:{id:cp.resultRef.id,digest:cp.resultRef.digest},name:"Alternative",initialState:"paused",continuation:"portable"});
    const childScope:Scope=child.resultRef.scope,firstChild=cut(childScope);
    const compare=(l:ReturnType<typeof cut>,r:ReturnType<typeof cut>,actor=owner as OfficeCaller)=>call("compare",
      {scope,readPoint:l,args:{left:{scope,readPoint:l},right:{scope:childScope,readPoint:r},dimensions:["cost","performance"]}},actor).data;
    const unfunded=compare(from,firstChild);
    assert.equal(unfunded.commonAncestorMetrics.spent.minorUnits,7);
    assert.equal(unfunded.rightMetrics.spent.minorUnits,7);
    assert.equal(unfunded.rightMetrics.reserved.minorUnits,0);assert.equal(unfunded.rightIncrementalMetrics.spent.minorUnits,0);
    assert.equal(unfunded.rightMetrics.elapsedMs,null);
    command("budget.allocate",scope,{sourceScope:scope,sourceBudgetId:fund.budgetId,sourceBudgetRevision:3,targetScope:childScope,
      targetExpected:cas(childScope),amount:{money:{currency:"XTS",minorUnits:50},tokens:50,wallTimeMs:null}});
    const childOrder=call("workOrders.list",live(childScope)).data.items[0].id;
    charge(childOrder,"child",4,1);charge(order.resultRef.id,"parent",5,3);
    command("workOrder.update",childScope,{workOrderId:childOrder,title:"Changed input for branch"});
    const l=cut(scope),r=cut(childScope),measured=compare(l,r);
    assert.deepEqual([measured.commonAncestorMetrics.spent.minorUnits,measured.leftMetrics.spent.minorUnits,measured.rightMetrics.spent.minorUnits,
      measured.leftIncrementalMetrics.spent.minorUnits,measured.rightIncrementalMetrics.spent.minorUnits],[7,18,13,11,6]);
    assert.deepEqual([measured.commonAncestorMetrics.tokens,measured.leftMetrics.tokens,measured.rightMetrics.tokens,
      measured.leftIncrementalMetrics.tokens,measured.rightIncrementalMetrics.tokens],[5,13,10,8,5]);
    assert.equal(measured.comparability.status,"not_comparable");
    assert.equal(compare(from,firstChild).rightMetrics.spent.minorUnits,7);
    let policy=1;
    const grant=(op:string,s:Scope,permissions:string[])=>{
      const result=tx(provisionProgram("owner",{op,requestId:newOfficeId(),scope:s,expected:{policyRevision:policy},target:{sessionId:"reader"},permissions}));
      policy=JSON.parse(JSON.stringify(result)).policyRevision;
    };
    grant("control.grant",scope,["sobol:history:read","sobol:resources:read"]);
    grant("control.grant",childScope,["sobol:history:read"]);
    const privateCut=compare(l,r,reader);
    assert.equal(privateCut.leftMetrics.spent.minorUnits,18);assert.equal(privateCut.rightMetrics.coverage,"unavailable");
    assert.equal(privateCut.commonAncestorMetrics.spent,null);
    grant("control.grant",childScope,["sobol:resources:read"]);
    assert.equal(compare(l,r,reader).rightIncrementalMetrics.spent.minorUnits,6);
    grant("control.revoke",scope,["sobol:resources:read"]);
    assert.equal(compare(l,r,reader).leftMetrics.spent,null);
    tx(chargeOfficeAttempt(order.resultRef.id,"pending-on-source","reserve"));
    const pending=compare(cut(scope),r);
    assert.equal(pending.leftMetrics.reserved.minorUnits,32);
    assert.equal(pending.rightMetrics.reserved.minorUnits,0);
    assert.equal(pending.leftMetrics.spent.minorUnits,18);
    const advisor=call("organization.get",live(scope)).data.advisorId;
    const sub={...scope,rootId:advisor};
    tx(openOfficeBudget("owner",{op:"control.fund",scope:sub,expected:cas(scope),requestId:newOfficeId(),
      authorizationRef:{id:"second-currency",digest:"sha256:"+"2".repeat(64)},amount:{money:{currency:"USD",minorUnits:50},tokens:50,wallTimeMs:null},
      tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:2}}));
    const mixed=compare(cut(scope),r);
    assert.equal(mixed.leftMetrics.spent,null);assert.equal(mixed.leftMetrics.reserved,null);
    assert.equal(mixed.leftMetrics.tokens,13);assert.equal(mixed.rightMetrics.spent.minorUnits,13);
  }finally{db.close();}
});
