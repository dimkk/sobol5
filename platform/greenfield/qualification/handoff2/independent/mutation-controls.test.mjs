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
