// A finite native SQLite rehearsal. A separate verifier process receives immutable files.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash, createPublicKey, generateKeyPairSync, randomBytes } from "node:crypto";
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { DatabaseSync } from "node:sqlite";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const tree = path.resolve(process.argv[2]), base = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const t3 = (file) => import(pathToFileURL(path.resolve(tree, "apps/server/src/sobol", file)));
const requireT3 = createRequire(path.resolve(tree, "apps/server/package.json"));
const dep = name => import(pathToFileURL(requireT3.resolve(name)));
const [Effect, SqlClient, SQLite, fixture, admission, {organizationCommand}, {orgSchema},
  {delegationSchema}, {parseIntent}, {canonical}, {handlePlan}, {canonicalPlan}, {submitReview},
  {default: migrate127}, {checksumRepairAction, checksumRepairCommand}] = await Promise.all([
  dep("effect/Effect"),dep("effect/sql/SqlClient"),import(pathToFileURL(path.join(tree,"packages/shared/src/nodeSqliteClient.ts"))),
  t3("admissionTestFixture.ts"),t3("admission.ts"),t3("orgRuntime.ts"),t3("orgSchema.ts"),t3("delegation.ts"),
  t3("intent.ts"),t3("reviewProof.ts"),t3("plan.ts"),t3("planFormat.ts"),t3("review.ts"),
  t3("../persistence/Migrations/127_SobolReview.ts"),t3("healthRepair.ts")]);
const hash = data => createHash("sha256").update(data).digest("hex");
const tmp = mkdtempSync(path.join(tmpdir(), "sobol-health-"));
const git = path.join(tmp,"evidence.git"), workspace = path.join(tmp,"work"), frozen = path.join(tmp,"frozen");
const db = path.join(tmp,"owner.sqlite"), trust = path.join(tmp,"public.pem");
const childEnv = { PATH:process.env.PATH, LC_ALL:"C", HOME:workspace };
const blob = data => execFileSync("git",["--git-dir",git,"hash-object","-w","--stdin"],{input:data}).toString().trim();
const freeze = () => {
  const id=execFileSync("python3",["-B",path.join(base,"acceptance/freeze.py"),"closed-directory",workspace,frozen]).toString().trim();
  return readFileSync(path.join(frozen,id+".json"));
};
const criteria = canonical({version:1,criteria:[{id:"sobol.workspace-checksum-health.v1"}]});
const brief = Buffer.from("Check the retained payload checksum.");
const policy = Buffer.from("Independent policy sentinel\n");
const originalEnv = [process.env.SOBOL_ORG_GIT_DIR, process.env.SOBOL_PLAN_PROFILE];
try {
  mkdirSync(workspace); mkdirSync(frozen); execFileSync("git",["init","--bare","-q",git]);
  writeFileSync(path.join(workspace,"payload.bin"),Buffer.from([0,1,23,200,42]));
  writeFileSync(path.join(workspace,"payload.sha256"),"0".repeat(64)+"\n");
  writeFileSync(path.join(workspace,"policy.json"),policy);
  for (const name of ["trusted","outsider"]) {
    const kp=generateKeyPairSync("ed25519");
    writeFileSync(path.join(tmp,name+".pem"),kp.privateKey.export({type:"pkcs8",format:"pem"}),{mode:0o600});
    if(name==="trusted") writeFileSync(trust,kp.publicKey.export({type:"spki",format:"pem"}));
  }
  process.env.SOBOL_ORG_GIT_DIR=git; process.env.SOBOL_PLAN_PROFILE="1";
  const damaged=freeze();
  const awaitedMigration=await t3("../persistence/Migrations/138_SobolHealthRepair.ts");
  const result=await Effect.runPromise(Effect.gen(function*(){
    const sql=yield* fixture.setup;
    for(const stmt of [...orgSchema,...delegationSchema]) yield* sql.unsafe(stmt);
    yield* migrate127;
    const {default: migrate138}=awaitedMigration;
    yield* migrate138;
    const branch="maintenance", op=(cmd)=>organizationCommand(sql,{branch,...cmd});
    const rev=()=>op({op:"view"}).pipe(Effect.map(v=>v.at));
    const change=(operation,request,fields)=>Effect.gen(function*(){
      return yield* op({op:operation,request,expected:yield* rev(),...fields});
    });
    const put=(key,kind,parent,refs=[])=>change("put","define-"+key,{entity:{key,kind,parent,refs}});
    yield* op({op:"init"});
    const profile=yield* op({op:"delegation.repair-profile"});
    assert.equal(profile.actionDigest,checksumRepairAction);assert.equal(profile.command,checksumRepairCommand);
    for(const [key,parent] of [["steward",null],["mechanic","steward"],["nested","mechanic"]]) yield* put(key,"matryoshka",parent);
    const p=yield* put("audit","order","steward",[{kind:"input",oid:blob(brief)}]);
    const c=yield* put("fix","order","mechanic",[{kind:"input",oid:blob(damaged)}]);
    yield* put("other","order","nested",[{kind:"input",oid:blob(damaged)}]);
    for(const key of ["audit","fix"])yield* put("rule-"+key,"criteria",key,[{kind:"criteria",oid:blob(criteria)}]);
    yield* put("before","artifact","audit",[{kind:"artifact",oid:blob(damaged)}]);
    yield* change("delegation.fund","fund-audit",{order:"audit",units:2,actions:[checksumRepairAction]});
    function* bind(key,id,input) {
      const thread="thread-"+key,run="run-"+key,attempt="attempt-"+key,pt="pt-"+key,session="session-"+key;
      const secret=randomBytes(32).toString("hex");
      yield* sql`INSERT INTO orchestration_v2_projection_threads VALUES(${thread},${pt},NULL,NULL)`;
      yield* sql`INSERT INTO orchestration_v2_projection_runs VALUES(${run},${thread},'running',${JSON.stringify({activeAttemptId:attempt,modelSelection:{model:"sobol-fixture/inert"}})})`;
      yield* sql`INSERT INTO orchestration_v2_projection_run_attempts VALUES(${attempt},${run},${pt},${thread},'running')`;
      yield* sql`INSERT INTO orchestration_v2_projection_provider_threads VALUES(${pt},${thread},'active',NULL,${JSON.stringify({providerInstanceId:"opencode",nativeThreadRef:{nativeId:session,strength:"strong"}})})`;
      const intent=parseIntent({...fixture.intent,commandId:"start-"+key,workOrderId:id,threadId:thread,
        workerId:hash("worker-"+key),credentialDigest:hash(secret),criteriaDigest:hash(criteria),
        artifactDigest:hash(input),allowedCommands:[checksumRepairCommand],maxModelAttempts:1,planEnabled:true});
      yield* sql.withTransaction(admission.bindProfile(sql,intent,{...fixture.turn,threadId:thread,runId:run,attemptId:attempt,
        providerThreadId:pt,sessionID:session,model:"sobol-fixture/inert"},1));
      const scope={workOrderId:id,generation:1}, plan={steps:[{text:"Check payload checksum",verify:"Independent frozen workspace comparison"}]};
      const digest=hash(canonicalPlan(plan));
      yield* sql.withTransaction(handlePlan(sql,scope,{kind:"plan.capture",contextKey:"first"}));
      yield* sql.withTransaction(handlePlan(sql,scope,{kind:"plan.record",contextKey:"first",expectedRevision:0,invocationId:"plan-"+key,plan,digest}));
      return {secret,session,scope,digest,input};
    }
    function* review(binding,name,order,result,snapshot,signer="trusted"){
      const tuple={...binding.scope,input:hash(binding.input),criteria:hash(criteria),plan:binding.digest,artifact:hash(snapshot)};
      const file=path.join(tmp,name+"-tuple.json"), out=path.join(tmp,name+"-signed.json");
      writeFileSync(file,canonical(tuple));
      const decision=execFileSync("python3",["-B",path.join(base,"ops/health/checksum_review.py"),"issue",frozen,file,
        path.join(tmp,signer+".pem"),out]).toString().trim();
      return {decision,cmd:{op:"review.submit",branch,request:name,expected:yield* rev(),order,result,criteria:"rule-"+order,key:name,
        generation:1,expectedPlanRevision:1,artifactOid:blob(snapshot),criteriaOid:blob(criteria),inputOid:blob(binding.input),receiptOid:blob(readFileSync(out))}};
    }
    const send=cmd=>submitReview(sql,cmd,git,trust);
    const owner=yield* bind("audit",p.id,brief);
    const health=yield* review(owner,"health","audit","before",damaged);
    assert.equal(health.decision,"repair");
    yield* send(health.cmd);
    const enroll={op:"delegation.repair",request:"bounded-repair",expected:yield* rev(),order:"fix",parent:"audit",health:"health",
      expiresAt:Math.floor(Date.now()/1000)+300};
    assert.ok(yield* Effect.isFailure(op({...enroll,actions:[]})));
    assert.ok(yield* Effect.isFailure(op({...enroll,units:3})));
    const enrollment=yield* op(enroll);
    assert.deepEqual(yield* op(enroll),enrollment);
    assert.ok(yield* Effect.isFailure(op({...enroll,expected:yield* rev(),request:"repeat-for-other",order:"other"})));
    assert.ok(yield* Effect.isFailure(change("delegation.allocate","delegate-again",{parent:"fix",order:"other",units:1,actions:[]})));
    const child=yield* bind("fix",c.id,damaged);
    const tool=(command,invocationId)=>admission.admit(sql,"Bearer "+child.secret,{...child.scope,sessionID:child.session,
       invocationId,contextKey:"first",tool:"shell",input:{command}});
    const policyChange=yield* tool("touch policy.json","policy-change").pipe(Effect.match({onFailure:()=>false,onSuccess:r=>r.allowed}));
    assert.equal(policyChange,false);
    assert.equal((yield* tool(checksumRepairCommand,"fix-checksum")).allowed,true);
    const second=yield* tool(checksumRepairCommand,"new-execution").pipe(Effect.match({onFailure:()=>false,onSuccess:r=>r.allowed}));
    assert.equal(second,false);
    execFileSync("/bin/sh",["-ec",checksumRepairCommand],{cwd:workspace,env:childEnv,timeout:10000});
    const updated=freeze();
    assert.deepEqual(readFileSync(path.join(workspace,"policy.json")),policy);
    assert.equal(readFileSync(path.join(workspace,"payload.sha256"),"utf8"),hash(readFileSync(path.join(workspace,"payload.bin")))+"\n");
    writeFileSync(path.join(workspace,"policy.json"),"changed");
    const changedPolicy=freeze(); writeFileSync(path.join(workspace,"policy.json"),policy);
    yield* put("overreach","artifact","fix",[{kind:"artifact",oid:blob(changedPolicy)}]);
    const bad=yield* review(child,"changed-policy","fix","overreach",changedPolicy);
    assert.equal(bad.decision,"accepted");
    assert.ok(yield* Effect.isFailure(send(bad.cmd)));
    yield* put("after","artifact","fix",[{kind:"artifact",oid:blob(updated)}]);
    const self=yield* review(child,"self","fix","after",updated,"outsider");
    assert.ok(yield* Effect.isFailure(send(self.cmd)));
    const accepted=yield* review(child,"accepted","fix","after",updated);
    const ack=yield* send(accepted.cmd);
    assert.equal(ack.decision,"accepted"); assert.deepEqual(yield* send(accepted.cmd),ack);
    yield* change("delegation.close","settle-fix",{order:"fix"});
    yield* change("delegation.close","settle-parent",{order:"audit"});
    const aggregation=yield* change("delegation.agree","agree",{order:"audit",decisions:{fix:"accepted"}});
    const settled=yield* op({op:"delegation.inspect",order:"fix"});
    assert.equal(settled.state,"closed");assert.equal(settled.units,1);assert.equal(settled.available,0);
    return {format:"sobol.bounded-checksum-repair.v1",health:health.decision,repair:ack.decision,parentAgreement:!!aggregation.agreement,
      exactWorkerAction:true,secondToolExecutionDenied:true,protectedBytesPreserved:true,policyChangeDenied:true,subdelegationDenied:true,attemptEscrow:settled.units,
      duplicateRepliesIdentical:true,policyChangedSignedArtifactDenied:true,selfSignedResultDenied:true,sourceDecisionConsumedOnce:true,
      spentModelAttempts:settled.spent,worker:"finite local POSIX process; same native T3 reservation"};
  }).pipe(Effect.provide(SQLite.layer({filename:db}))));
  const { verifyFile }=await t3("verifyHistory.ts");
  const trusted=new Set([hash(createPublicKey(readFileSync(trust)).export({type:"spki",format:"der"}))]);
  verifyFile(db,trusted);
  const broken=path.join(tmp,"missing-ack.sqlite"), owner=new DatabaseSync(db);
  owner.prepare("VACUUM INTO ?").run(broken); owner.close();
  const copy=new DatabaseSync(broken);
  copy.exec("DROP TRIGGER sobol_delegation_receipts_no_delete; DELETE FROM sobol_delegation_receipts WHERE json_type(reply,'$.repair') IS NOT NULL");
  copy.close();
  assert.throws(()=>verifyFile(broken,trusted),/unqualified_health_repair/);
  console.log(JSON.stringify({...result,restoredHistoryVerified:true,missingRepairReceiptRejected:true}));
} finally {
  for(const [i,key] of ["SOBOL_ORG_GIT_DIR","SOBOL_PLAN_PROFILE"].entries()){
    if(originalEnv[i]===undefined) delete process.env[key]; else process.env[key]=originalEnv[i];
  }
  rmSync(tmp,{recursive:true,force:true});
}
