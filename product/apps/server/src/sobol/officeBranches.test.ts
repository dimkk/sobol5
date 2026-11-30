import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { parseSobolOutput, type SobolOperation } from "@t3tools/contracts/sobol-office";
import { hash } from "./officeAuthority.ts";
import { officeBranchSchema } from "./officeBranchSchema.ts";
import { nativeHistorySchema } from "./officeNativeHistory.ts";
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
    const org = call("organization.create",{requestId:randomUUID(),expected:{policyRevision:1},
      args:{name:"Research",advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)},initialState:"paused"}});
    assert.equal(org.status,"succeeded");
    assert.ok(org.resultRef);
    const scope = org.resultRef.scope;
    const expected = {branchRevision:org.branchRevision,policyRevision:1,activationGeneration:0};
    const sourceCut = {mode:"at",branchId:scope.branchId,commitSeq:org.commitSeq};
    const command = {requestId:randomUUID(),scope,expected,args:{
      fromReadPoint:sourceCut,continuation:"portable",label:"Before drafting",closureRequired:true}};
    const point = call("checkpoint.create",command);
    assert.equal(point.status,"succeeded");
    assert.ok(point.resultRef?.digest);
    assert.ok(point.commitSeq>org.commitSeq);
    assert.equal(point.branchRevision,org.branchRevision);
    assert.deepEqual(call("checkpoint.create",command),point);
    const before = call("checkpoints.list",{scope,readPoint:sourceCut,args:{}});
    assert.ok("data" in before);
    assert.equal(before.data.items.length,0);

    const late = call("workOrder.create",{scope,expected,requestId:randomUUID(),args:{title:"Added later",
      description:"Check for historical leakage",criteria:{kind:"draft",draft:{items:[{
        id:"frozen",description:"Absent in the fork",verification:{kind:"test",instruction:"Read the child branch and verify that this order is absent"},required:true}]}},
      assigneeId:null,priority:"normal",parentWorkOrderId:null}});
    assert.equal(late.status,"succeeded");
    const fork = {scope,expected:{...expected,branchRevision:late.branchRevision},requestId:randomUUID(),
      args:{name:"Historical branch",checkpointRef:{id:point.resultRef.id,digest:point.resultRef.digest},
        initialState:"paused",continuation:"portable"}};
    const child = call("branch.fork",fork);
    assert.equal(child.status,"succeeded");
    assert.deepEqual(call("branch.fork",fork),child);
    assert.ok(child.resultRef);
    const childScope = child.resultRef.scope;
    assert.notEqual(childScope.branchId,scope.branchId);
    const read = (s:typeof scope) => ({scope:s,readPoint:{mode:"live"},args:{}});
    const old = call("organization.get",read(scope)), next = call("organization.get",read(childScope));
    assert.ok("data" in old && "data" in next);
    assert.equal(old.readPoint.branchRevision,late.branchRevision);
    assert.equal(next.data.entities.length,2);
    assert.ok(next.data.entities.every(e=>e.executionState==="paused"));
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
    const stale = call("branch.fork",{...fork,requestId:randomUUID(),args:{...fork.args,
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
