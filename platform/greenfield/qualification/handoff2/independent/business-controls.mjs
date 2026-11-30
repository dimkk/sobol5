import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { pathToFileURL } from "node:url";

// Run against another checkout. The receiver owns its assertions and records the exact failing field.
const [checkout, sourceSha, output] = process.argv.slice(2);
assert.match(sourceSha, /^[0-9a-f]{40}$/);
const sobol = (file) => import(pathToFileURL(resolve(checkout, "product/apps/server/src/sobol", file)));
const { orgSchema } = await sobol("orgSchema.ts");
const { officeSchema } = await sobol("officeSchema.ts");
const { nativeHistorySchema } = await sobol("officeNativeHistory.ts");
const { officeBudgetSchema } = await sobol("officeBudgetSchema.ts");
const { openOfficeBudget } = await sobol("officeBudget.ts");
const { officeProgram } = await sobol("officeProgram.ts");
const { orgTransaction, runOrg } = await sobol("orgTime.ts");
const db = new DatabaseSync(":memory:");
db.exec("PRAGMA foreign_keys=ON");
for (const ddl of [...orgSchema, ...officeSchema, ...nativeHistorySchema, ...officeBudgetSchema]) db.exec(ddl);
db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
  INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
const transact = (program) => {
  db.exec("BEGIN IMMEDIATE");
  try {
    const result = runOrg(db, null, program);
    db.exec("COMMIT");
    return JSON.parse(JSON.stringify(result));
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
};
const call = (operation, input) => transact(officeProgram({ channel: "office", sessionId: "owner" }, operation, input));
const succeeded = (receipt) => {
  assert.equal(receipt.status, "succeeded", JSON.stringify(receipt));
  return receipt;
};
const created = succeeded(call("organization.create", {
  requestId: randomUUID(), expected: { policyRevision: 1 },
  args: { name: "Qualification", initialState: "paused", advisorDefinitionRef: { id: "advisor", digest: "sha256:" + "a".repeat(64) } },
}));
const scope = created.resultRef.scope;
const expected = (revision) => ({ policyRevision: 1, activationGeneration: 0, branchRevision: revision });
const live = (scope, args = {}) => ({ scope, readPoint: { mode: "live" }, args });
const input = {
  requestId: randomUUID(), scope, expected: expected(created.branchRevision),
  args: { title: "Budget receiver", description: "Examine the receipt", criteria: { kind: "draft", draft: {
    items: [{ id:"doc", description:"Bytes agree", verification: { kind: "artifact", instruction: "Compare bytes" }, required:true }],
  } }, assigneeId:null, priority:"normal", parentWorkOrderId:null },
};
const order = succeeded(call("workOrder.create", input));
const opening = transact(openOfficeBudget("owner", {
  op:"control.fund", scope, requestId:randomUUID(), expected:expected(order.branchRevision),
  authorizationRef:{id:"approved-test-envelope",digest:"sha256:"+"f".repeat(64)},
  amount:{money:{currency:"XTS",minorUnits:100},tokens:100,wallTimeMs:null},tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:4},
}));
const target = { ...scope, rootId: order.resultRef.id };
const moved = succeeded(call("budget.allocate", {
  requestId:randomUUID(), scope, expected:expected(opening.branchRevision),
  args:{sourceScope:scope,sourceBudgetId:opening.budgetId,sourceBudgetRevision:1,targetScope:target,
    targetExpected:expected(opening.branchRevision),amount:{money:{currency:"XTS",minorUnits:37},tokens:37,wallTimeMs:null}},
}));
const balances = call("resources.get", live(scope)).data.groups;
const history = call("events.read", live(scope, { afterCommitSeq: created.commitSeq })).data.events;
const lookup = call("operation.get", live(scope, { requestId: input.requestId })).data.receipt;
const historical = call("organization.get", {scope,readPoint:{mode:"at",branchId:scope.branchId,commitSeq:created.commitSeq},args:{}}).data.entities;
const currentOrders = call("workOrders.list", live(scope)).data.items;
const cmd = (op, args) => orgTransaction(db, {op,...args});
const donor = "qualification-source", child = "qualification-child";
cmd("init", { branch:donor });
const entities = [{key:"org",kind:"organization"}, {key:"outside",parent:"org",kind:"order"},
  {key:"module",parent:"org",kind:"matryoshka"}, {key:"inside",parent:"module",kind:"order"},
  {key:"dependent",parent:"module",kind:"order",links:[{rel:"input",to:"inside"},{rel:"outside",to:"outside"}]}];
entities.forEach((entity,index) => cmd("put",{branch:donor, request:"donor-"+index, expected:index,entity}));
const before = cmd("view",{branch:donor});
const point = cmd("checkpoint",{branch:donor,request:"cut",root:"module"});
cmd("fork",{branch:child,request:"fork",checkpoint:point.checkpoint});
const child0 = cmd("view",{branch:child});
const dependent = child0.entities.find(e=>e.key==="dependent");
const inside = child0.entities.find(e=>e.key==="inside");
const donorInside = before.entities.find(e=>e.key==="inside");
cmd("put",{branch:child,expected:0,request:"child-update",entity:{key:"new",parent:"module",kind:"order"}});
const donorAfter = cmd("view",{branch:donor});
const childAfter = cmd("view",{branch:child});
assert.ok(childAfter.entities.some(e=>e.key==="new"));
assert.ok(inside.id !== donorInside.id);
assert.ok(lookup.resultRef.id !== scope.organizationId);
const source = balances.find(g=>g.subjectId!==order.resultRef.id);
const destination = balances.find(g=>g.subjectId===order.resultRef.id);
assert.ok(source && destination && balances.length===2);
assert.ok(history.length>=2);
const original = {
  payer:source.limit.money.minorUnits, receiver:destination.limit.money.minorUnits,
  events:history.map(e=>e.commitSeq), requests:history.filter(e=>e.causationRequestId===input.requestId).map(e=>e.id),
  returned:lookup.resultRef.id, listed:currentOrders.map(o=>o.id), oldIds:historical.map(e=>e.id),
  internal:dependent.links.find(l=>l.rel==="input").id, external:dependent.links.find(l=>l.rel==="outside").id,
  donorKeys:donorAfter.entities.map(e=>e.key).sort(), childKeys:child0.entities.map(e=>e.key).sort(),
};
const results = [];
const digest = (value) => createHash("sha256").update(JSON.stringify(value)).digest("hex");
function check(id, field, predicate, changed) {
  predicate(original);
  const observation = structuredClone(original);
  observation[field] = changed;
  assert.notDeepEqual(original[field], observation[field]);
  let diagnostic;
  try { predicate(observation); } catch (error) {
    assert.equal(error.code, "ERR_ASSERTION");
    assert.ok(error.message.startsWith(id), error.message);
    diagnostic = error.message;
  }
  assert.ok(diagnostic, id + " accepted a deliberately inconsistent observation");
  results.push({id,field,baseline:"passed",modifiedObservation:"rejected",before:original[field],after:observation[field],diagnostic});
}
check("MONEY-SOURCE-DEBIT","payer",o=>assert.equal(o.payer,100-37,"MONEY-SOURCE-DEBIT"),100);
check("MONEY-CONSERVED","receiver",o=>assert.equal(o.payer+o.receiver,100,"MONEY-CONSERVED"),38);
check("EVENT-STRICT-ORDER","events",o=>assert.ok(o.events.every((n,i)=>i===0||n>o.events[i-1]),"EVENT-STRICT-ORDER"),[...original.events].reverse());
check("REQUEST-COMMIT-CORRELATION","requests",o=>assert.deepEqual(o.requests,[order.operationId],"REQUEST-COMMIT-CORRELATION"),[moved.operationId]);
check("RESULT-RECEIPT-IDENTITY","returned",o=>assert.equal(o.returned,original.listed[0],"RESULT-RECEIPT-IDENTITY"),scope.organizationId);
check("FIXED-CUT-MEMBERSHIP","oldIds",o=>assert.ok(!o.oldIds.includes(order.resultRef.id),"FIXED-CUT-MEMBERSHIP"),[...original.oldIds,order.resultRef.id]);
check("FORK-INTERNAL-EDGE","internal",o=>assert.equal(o.internal,inside.id,"FORK-INTERNAL-EDGE"),donorInside.id);
check("FORK-EXTERNAL-EDGE","external",o=>assert.equal(o.external,null,"FORK-EXTERNAL-EDGE"),before.entities.find(e=>e.key==="outside").id);
check("FORK-SOURCE-ISOLATION","donorKeys",o=>assert.deepEqual(o.donorKeys,before.entities.map(e=>e.key).sort(),"FORK-SOURCE-ISOLATION"),[...original.donorKeys,"new"].sort());
check("FORK-SUBTREE-BOUNDARY","childKeys",o=>assert.deepEqual(o.childKeys,["dependent","inside","module"],"FORK-SUBTREE-BOUNDARY"),[...original.childKeys,"outside"].sort());
db.close();
const receipt = {sourceSha,backend:"candidate Office programs + native orgTransaction / node:sqlite",controlBoundary:"observation-only",observationDigest:digest(original),results};
writeFileSync(output, JSON.stringify(receipt,null,2)+"\n");
for (const r of results) console.log(r.id + " BASELINE_PASS EXPECTED_ASSERTION_FAILURE " + r.diagnostic.split("\n")[0]);
console.log("Native observations SHA-256 " + receipt.observationDigest + "; " + results.length + " controls.");
