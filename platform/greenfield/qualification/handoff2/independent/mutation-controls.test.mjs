import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { appendFileSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { pathToFileURL } from "node:url";

const source = name => pathToFileURL(join(process.env.SOBOL_MUTATION_SOURCE, name));
const { orgSchema } = await import(source("orgSchema.ts"));
const { officeSchema } = await import(source("officeSchema.ts"));
const { historicalOrgGraph, instanceId, orgAdmissionProgram, orgTransaction, recordNativeExternalEffect, runOrg } =
  await import(source("orgTime.ts"));
const { authorize } = await import(source("officeAuthority.ts"));
const { independentReviewIdentity } = await import(source("officeReviewerIdentity.ts"));
const { canonical } = await import(source("reviewProof.ts"));

function organization(t) {
  const db = new DatabaseSync(":memory:");
  t.after(() => db.close());
  for (const statement of [...orgSchema, ...officeSchema]) db.exec(statement);
  const branch = "qualification";
  const command = (op, input = {}) => orgTransaction(db, { op, branch, ...input });
  const { namespace } = command("init");
  let revision = 0;
  const put = (key, kind, parent) => command("put", {
    request: "put" + revision, expected: revision++, entity: { key, kind, ...(parent ? { parent } : {}) },
  });
  put("org", "organization");
  put("builder", "matryoshka", "org");
  put("work", "order", "builder");
  put("checker", "matryoshka", "org");
  put("review", "order", "checker");
  return { db, branch, command, put, id: key => instanceId(namespace,key),
    graph: () => runOrg(db,null,historicalOrgGraph(branch)) };
}

test("a new binding cannot use an earlier grant", t => {
  const {db,branch,graph} = organization(t);
  const principal = "fixture-actor";
  const permission = "sobol:read";
  const scope = { organizationId:"org", branchId:branch, extent:"subtree", rootId:null };
  db.prepare("INSERT INTO sobol_control_branches(branch,org,name,creator) VALUES(?,?,?,?)")
    .run(branch,scope.organizationId,"Controls","different-owner");
  db.prepare("INSERT INTO sobol_control_grants(principal,branch,root,permission,epoch) VALUES(?,?,?,?,?)")
    .run(principal,branch,"",permission,3);
  const read = epoch => runOrg(db,null,authorize({principal,owner:false,write:false,epoch},
    {org:"org",creator:"different-owner"},scope,permission,graph()));
  assert.doesNotThrow(() => read(3));
  assert.throws(() => read(4), {code:"FORBIDDEN"}, "grant from prior epoch conferred authority");
});

test("historical replay leaves the external witness unchanged", t => {
  const {db,branch,id,graph,command} = organization(t);
  const directory = mkdtempSync(join(tmpdir(),"sobol-effect-witness-"));
  t.after(() => rmSync(directory, {recursive:true,force:true}));
  const ledger = join(directory,"calls");
  const deliver = operation => { appendFileSync(ledger,operation+"\n"); return 1; };
  db.function("qualification_effect_sink",deliver);
  const operation = "effect-4387";
  deliver(operation);
  runOrg(db,null,recordNativeExternalEffect(graph(),"work",{
    format:"sobol.native-tool-effect.v1",operationId:operation,actionDigest:"sha256:"+"a".repeat(64),
    workOrderId:id("work"),threadId:"thread",runId:"run",attemptId:"attempt",generation:1,
    providerThreadId:"provider",turnItemId:"tool-item",nativeItemId:"native-item",
  }));
  const at = graph().at;
  const before = readFileSync(ledger,"utf8");
  assert.equal(before,operation+"\n");
  for (let repeat = 0; repeat < 2; repeat++) {
    const replay = command("replay",{at});
    assert.equal(replay.entities.filter(row => row.kind==="effect").length,1);
    assert.equal(readFileSync(ledger,"utf8"),before,"replay delivered an already recorded external operation");
  }
});

test("a new admission sees the ancestor pause after an allowed attempt", t => {
  const {db,id,command} = organization(t);
  const admit = () => runOrg(db,null,orgAdmissionProgram(id("work")));
  assert.equal(admit().allowed,true);
  command("pause",{root:"builder",scope:"subtree",request:"pause-work"});
  assert.equal(admit().allowed,false,"final native admission admitted a paused descendant");
  assert.equal(admit().reason,"paused");
  assert.equal(runOrg(db,null,orgAdmissionProgram(id("review"))).allowed,true);
});

test("a signed reviewer cannot accept work from its producing ancestor", t => {
  const {db,branch,id,graph,put} = organization(t);
  const bindings = ["work_order_id","generation","worker_id","thread_id","run_id","attempt_id",
    "native_session_id","provider_thread_id","provider_instance_id"];
  db.exec("CREATE TABLE sobol_bindings("+bindings.join(",")+")");
  db.exec("CREATE TABLE sobol_delegation_grants(work_order,parent_order)");
  const witness = key => ({workOrderId:id(key),generation:1,runId:key+"-run",
    attemptId:key+"-attempt",threadId:key+"-thread",nativeSessionId:key+"-native"});
  for (const key of ["work","review"]) {
    const w = witness(key);
    db.prepare("INSERT INTO sobol_bindings VALUES(?,?,?,?,?,?,?,?,?)").run(w.workOrderId,1,key,
      w.threadId,w.runId,w.attemptId,w.nativeSessionId,key+"-provider-thread","provider");
  }
  const producer = witness("work"), reviewer = witness("review");
  const sha = "a".repeat(64), oid = "b".repeat(40);
  const keys = generateKeyPairSync("ed25519");
  const body = {format:"sobol.verdict.v1",decision:"accepted",evidence:{producer,reviewer},
    binding:{workOrderId:id("work"),generation:1,artifact:sha,input:sha,criteria:sha,plan:sha}};
  const fact = {command:{op:"review.submit",branch,request:"signed-review",expected:5,order:"work",
    result:"result",criteria:"criterion",key:"key",generation:1,expectedPlanRevision:1,artifactOid:oid,
    criteriaOid:oid,inputOid:oid,receiptOid:oid},workOrderId:id("work"),
    receipt:{body,signature:sign(null,Buffer.from(canonical(body)),keys.privateKey).toString("base64")},
    spki:keys.publicKey.export({format:"der",type:"spki"}).toString("base64")};
  const verify = () => {
    const g = graph();
    return runOrg(db,null,independentReviewIdentity(g,g.nodes.get("work"),g.nodes.get("review"),fact));
  };
  assert.equal(verify(),"review");
  put("checker","matryoshka","builder");
  assert.throws(verify,{code:"LINEAGE_ACCEPTANCE_FORBIDDEN"},"signed reviewer from producing lineage accepted");
});

test("a forked write changes only the child journal and projection", t => {
  const {db,branch,command} = organization(t);
  const { checkpoint } = command("checkpoint",{request:"fork-cut"});
  const child = "experiment";
  command("fork",{branch:child,request:"new-fork",checkpoint});
  const journal = branchId => db.prepare("SELECT rev,kind,subject,value FROM sobol_org_events WHERE branch=? ORDER BY rev").all(branchId);
  const originalJournal = journal(branch);
  const original = command("view");
  const fromChild = () => command("view",{branch:child});
  assert.deepEqual(journal(child),[]);
  const changed = fromChild().entities.find(entity => entity.key==="work");
  assert.equal(changed.origin,original.entities.find(entity => entity.key==="work").origin);
  command("put",{branch:child,request:"only-child",expected:0,entity:{
    key:"work",kind:"order",parent:"builder",text:"A new obligation in the experiment only",
  }});
  assert.deepEqual(journal(branch),originalJournal,"child write changed the source journal");
  assert.deepEqual(command("view"),original);
  assert.equal(journal(child).length,1);
  assert.equal(fromChild().entities.find(entity => entity.key==="work").text,"A new obligation in the experiment only");
});

test("Office publishes the same committed group available through the native facade", async t => {
  const { officeProgram } = await import(source("officeProgram.ts"));
  const { observeOfficeFrames, readOfficeFrame } = await import(source("officeStream.ts"));
  const db = new DatabaseSync(":memory:");
  t.after(() => db.close());
  const schemas = [
    ["officeBranchSchema.ts","officeBranchSchema"], ["officeNativeHistory.ts","nativeHistorySchema"],
    ["officeBudgetSchema.ts","officeBudgetSchema"], ["officeUsageSchema.ts","officeUsageSchema"],
  ];
  for (const statement of [...orgSchema,...officeSchema]) db.exec(statement);
  for (const [module,name] of schemas) {
    for (const statement of (await import(source(module)))[name]) db.exec(statement);
  }
  db.exec("CREATE TABLE auth_sessions(session_id TEXT,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT)");
  db.prepare("INSERT INTO auth_sessions VALUES(?,?,?,?,NULL)").run("owner","desktop-bootstrap",'["access:write"]',"2100-01-01");
  const owner = {channel:"office",sessionId:"owner"};
  const mcp = {channel:"mcp",sessionId:"owner"};
  const read = (actor,op,input) => runOrg(db,null,officeProgram(actor,op,input));
  const write = (actor,op,input) => {
    db.exec("BEGIN IMMEDIATE");
    try {
      const receipt = read(actor,op,input);
      assert.equal(receipt.status,"succeeded");
      db.exec("COMMIT");
      return receipt;
    } catch (error) {
      db.exec("ROLLBACK");
      throw error;
    }
  };
  const base = write(owner,"organization.create",{requestId:"00000000-0000-4000-8000-000000000001",
    expected:{policyRevision:1},args:{name:"Parity",initialState:"paused",advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)}}});
  const scope=base.resultRef.scope;
  const work = write(mcp,"workOrder.create",{scope,requestId:"00000000-0000-4000-8000-000000000002",
    expected:{policyRevision:1,branchRevision:base.branchRevision,activationGeneration:0},
    args:{title:"Owned",description:"Check parity",criteria:{kind:"draft",draft:{items:[{id:"bytes",description:"Read exact bytes",
      verification:{kind:"test",instruction:"Verify the digest"},required:true}]}},assigneeId:null,priority:"normal",parentWorkOrderId:null}});
  const input = {scope,afterCommitSeq:base.commitSeq};
  const committed = read(mcp,"events.read",{scope,readPoint:{mode:"live"},args:{afterCommitSeq:base.commitSeq}});
  assert.deepEqual(committed.data.events.map(event => event.commitSeq),[work.commitSeq]);
  const stream = observeOfficeFrames(input,async (selection,start,cursor) => runOrg(db,null,readOfficeFrame(owner,selection,start,cursor)));
  try {
    const {value} = await stream.next();
    assert.equal(value.kind,"events");
    assert.equal(value.deliveredThroughCommitSeq,work.commitSeq);
    assert.deepEqual(value.events,committed.data.events,"Office cursor passed a missing canonical commit");
  } finally {
    await stream.return();
  }
});
