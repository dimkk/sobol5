import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { test } from "node:test";
import { DatabaseSync } from "node:sqlite";
import { mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import { canonical, fact, reviewCommandId, shaBytes, type ReviewFact } from "./reviewProof.ts";
import { instanceId, runOrg, type Graph } from "./orgTime.ts";
import {
  evaluateQualification, qualificationRubric, qualifiedOfficeProfiles, releaseSkill, selectSkillVersion,
  type QualificationEvidence, type QualificationExam, type QualificationProfile,
} from "./officeQualification.ts";

const parties = ["BA","TA"] as const;
const signers = parties.map(()=>generateKeyPairSync("ed25519"));
const installed=signers.map(s=>s.publicKey.export({format:"der",type:"spki"}).toString("base64"));
const trusted = new Map(parties.map(p=>["reviewer-"+p,p]));
function witness(id:string) {
  return {workOrderId:"s5."+id,generation:1,threadId:"thread-"+id,nativeSessionId:"session-"+id,
    runId:"run-"+id,attemptId:"attempt-"+id};
}
const actions = ["completed","denied","completed"].map((kind,i)=>({
  id:"event-"+i,kind:kind as "completed"|"denied",digest:shaBytes("observed-"+i),turnId:"turn-"+i,
}));
function examAt(houseId:string,role:QualificationProfile["role"]="developer"):QualificationExam {
  return {branch:"main",houseId,producer:witness(houseId),profile:{
    role,instanceId:"member-"+houseId,definitionId:role,definitionDigest:shaBytes("definition"),
    harness:"opencode",model:"offline",effort:"high",providerInstanceId:"lab",
    contextDigest:shaBytes("context-"+houseId),toolsDigest:shaBytes("tools"),immunity:"ACTIVE",
  },issuedAtMs:10,expiresAtMs:1000,skillDigest:shaBytes("method"),regradeOf:null,
  rubricDigest:qualificationRubric(role).rubricDigest};
}

function review(exam:QualificationExam, i:number, change?:(q:QualificationEvidence)=>void,
    reviewer=witness(exam.houseId+"-"+parties[i]), artifact=shaBytes("output")) {
  let index=0;
  const checks=qualificationRubric(exam.profile.role).items.map(({id,kind})=>{
    const ref=kind==="completed"||kind==="denied"?actions[index++]:null;
    return {id,outcome:"PASS" as const,digest:ref?.digest??shaBytes(id),...(ref?{eventId:ref.id}:{})};
  });
  const qualification:QualificationEvidence={format:"sobol.qualification.v1",exam,checks};
  change?.(qualification);
  const {workOrderId,generation}=exam.producer;
  const body={format:"sobol.verdict.v1",decision:"accepted",
    binding:{workOrderId,generation,input:shaBytes(exam.houseId),plan:shaBytes("plan"),criteria:shaBytes("criteria"),artifact},
    evidence:{producer:exam.producer,reviewer,qualification}};
  const signature=sign(null,Buffer.from(canonical(body)),signers[i]!.privateKey).toString("base64");
  const record:ReviewFact={workOrderId,spki:installed[i]!,receipt:{body,signature},
    command:{op:"review.submit",branch:exam.branch,request:"verify-"+i,order:"order",expected:i,
      generation,expectedPlanRevision:1,result:"output",key:"test-"+i,criteria:"criteria",
      artifactOid:artifact,inputOid:shaBytes("input"),receiptOid:shaBytes(signature),criteriaOid:shaBytes("criteria")}};
  return {identity:"reviewer-"+parties[i],record,recordedAtMs:50};
}
function assess(exam:QualificationExam,reviews=parties.map((_,i)=>review(exam,i)),
    observations=actions,profile=exam.profile,now=100) {
  return evaluateQualification(profile,exam,reviews,trusted,now,observations,installed);
}

test("all six roles require distinct knowledge, scenarios, practical work and two reviewers",()=>{
  for (const role of ["advisor","keeper","developer","TA","BA","admin"] as const) {
    const exam=examAt("alpha",role);
    const rubric=qualificationRubric(role);
    if(role==="advisor") {
      assert.equal(rubric.items.filter(i=>i.kind==="knowledge").length,16);
      assert.equal(rubric.items.filter(i=>i.kind==="scenario").length,12);
    }
    assert.equal(assess(exam).status,"PASS");
    assert.equal(assess(exam,[]).status,"NOT_RUN");
    assert.equal(assess(exam,[review(exam,0)]).status,"INCOMPLETE");
    assert.equal(assess(exam,[review(exam,0),review(exam,1,q=>q.checks.pop())]).status,"INCOMPLETE");
    assert.equal(assess(exam,[review(exam,0),review(exam,1,q=>{q.checks[0]!.outcome="FAIL";})]).status,"FAIL");
    assert.equal(assess(exam,undefined,[]).status,"INVALID");
  }
});

test("no fabricated, reused, self-certified, stale or cross-profile approvals",()=>{
  const ex=examAt("alpha"), a=review(ex,0), b=review(ex,1);
  assert.equal(assess(ex,[a,a]).qualified,false);
  assert.equal(assess(ex,[a,review(ex,1,undefined,ex.producer)]).qualified,false);
  assert.equal(assess(ex,[{...a,identity:ex.profile.instanceId},b]).qualified,false);
  assert.equal(assess(ex,[a,review(ex,1,undefined,undefined,shaBytes("other-output"))]).qualified,false);
  assert.equal(assess(ex,[a,review(ex,1,q=>{q.checks.push(q.checks[0]!);})]).qualified,false);
  assert.equal(assess(ex,[a,b],[...actions,actions[0]!]).qualified,false);
  assert.equal(assess(ex,[a,b],actions.filter(o=>o.kind!=="denied")).qualified,false);
  assert.equal(assess(ex,[a,b],actions,ex.profile,1000).status,"EXPIRED");
  assert.equal(evaluateQualification(ex.profile,ex,[a,b],trusted,100,actions,[]).qualified,false);
  for (const change of [{harness:"hermes" as const},{model:"another"},{providerInstanceId:"lab-2"},
      {immunity:"OFF" as const},{contextDigest:shaBytes("v2")},{toolsDigest:shaBytes("v2")},
      {definitionDigest:shaBytes("v2")},{instanceId:"another"},{effort:"medium"}]) {
    assert.equal(assess(ex,[a,b],actions,{...ex.profile,...change}).qualified,false);
  }
  (b.record.receipt as {signature:string}).signature="invalid";
  assert.equal(assess(ex,[a,b]).status,"INVALID");
});

test("a regrade preserves the original and never substitutes for another execution",()=>{
  const original=examAt("alpha"), first=assess(original);
  const later=assess({...original,regradeOf:first.examDigest});
  assert.equal(later.qualified,false); assert.equal(later.status,"REGRADED");
  assert.notEqual(first.examDigest,later.examDigest); assert.equal(first.status,"PASS");
});

test("cross-house skill releases contain no local state or authority and can be reverted",()=>{
  const trial=(exam:QualificationExam)=>({exam,grade:assess(exam)});
  const a=trial(examAt("alpha")), b=trial(examAt("beta"));
  const v=releaseSkill(a,b,100);
  assert.deepEqual(Object.keys(v).sort(),["digest","format","method","parent","tests"]);
  assert.ok(!JSON.stringify(v).includes("alpha"));
  const version=selectSkillVersion(a.exam.profile.definitionDigest,v,"adopt");
  assert.equal(selectSkillVersion(version,v,"revert"),a.exam.profile.definitionDigest);
  assert.throws(()=>selectSkillVersion(version,v,"adopt"));
  assert.throws(()=>selectSkillVersion(version,{...v,method:shaBytes("replacement")},"revert"));
  assert.throws(()=>releaseSkill(a,a,100));
  assert.throws(()=>releaseSkill(a,b,1001));
  assert.throws(()=>releaseSkill(a,trial({...b.exam,skillDigest:shaBytes("other")}),100));
  assert.throws(()=>releaseSkill(a,trial({...b.exam,profile:{...b.exam.profile,contextDigest:a.exam.profile.contextDigest}}),100));
});

test("a configured route and an Office role alone are NOT_RUN",()=>{
  const graph:Graph={branch:"main",namespace:"0".repeat(32),nodes:new Map(),at:0,fences:new Map(),imported:null};
  graph.nodes.set("worker",{kind:"matryoshka",key:"worker",parent:null,links:[],refs:[],
    text:JSON.stringify({officeV1:{role:"worker",definitionRef:{id:"developer",digest:"sha256:"+shaBytes("v1")}}})});
  const program=qualifiedOfficeProfiles(graph,[{modelId:"route",instanceId:"endpoint",model:"lab",effort:"high",harness:"hermes"}],100);
  assert.equal(program.next().done,false);
  assert.deepEqual(program.next([]).value,[{memberId:instanceId(graph.namespace,"worker"),role:"developer",modelId:"route",status:"NOT_RUN"}]);
});

// Exercise the actual receipt, usage, observation and witness queries on a
// synthetic, isolated database. This is a projection test, not a live exam.
test("only the exact settled native attempt, two signed records and observed actions project PASS",()=>{
  const db=new DatabaseSync(":memory:");
  const tmp=mkdtempSync(join(tmpdir(),"sobol-exam-"));
  const prior=process.env.SOBOL_VERIFIER_PUBLIC_KEY;
  try {
    process.env.SOBOL_VERIFIER_PUBLIC_KEY=join(tmp,"verifiers.pem");
    writeFileSync(process.env.SOBOL_VERIFIER_PUBLIC_KEY,signers.map(s=>s.publicKey.export({format:"pem",type:"spki"})).join("\n"));
    const namespace="e".repeat(32);
    const id=(key:string)=>instanceId(namespace,key);
    const graph:Graph={branch:"main",namespace,nodes:new Map(),at:8,fences:new Map(),imported:null};
    const put=(key:string,kind:string,parent:string|null,role?:string)=>
      graph.nodes.set(key,{kind,key,parent,origin:id(key),links:[],refs:[],text:JSON.stringify({officeV1:
        role?{role:"worker",definitionRef:{id:role,digest:"sha256:"+shaBytes("definition")}}:{}})});
    put("house","organization",null);
    put("member","matryoshka","house","developer");
    put("order","order","member");
    const exam=examAt(id("house"));
    exam.profile.instanceId=id("member");
    exam.producer={...witness("producer"),workOrderId:id("order")};
    const {model,providerInstanceId:instanceIdValue,effort,harness,contextDigest,toolsDigest,immunity}=exam.profile;
    const profile={model,instanceId:instanceIdValue,effort,harness,modelId:nativeSelectionId({instanceId:instanceIdValue,model}),
      qualification:{contextDigest,toolsDigest,immunity}};
    db.exec(`CREATE TABLE sobol_office_review_records(marker_origin,reviewer_identity,event_id);
      CREATE TABLE orchestration_events(event_id,sequence,aggregate_kind,event_type,payload_json,occurred_at,
        correlation_id,command_id,metadata_json,stream_id,actor_kind);
      CREATE TABLE orchestration_command_receipts(command_id,result_sequence,command_type,status,sobol_command_digest);
      CREATE TABLE sobol_control_charge_evidence(attempt,branch,account,action,amount,rev,work);
      CREATE TABLE sobol_control_charges(attempt,branch,started,account,settlement);
      CREATE TABLE sobol_control_native_physical(attempt,logical_id,turn_attempt,session_id,generation,max_input,max_output,work_order_id,model);
      CREATE TABLE sobol_control_native_orders(attempt,order_id,order_key,model,model_id,instance,run,activation,
        thread,settled,provider_thread,native_session,prepared,submitted,sealed_tree);
      CREATE TABLE sobol_control_activations(id,branch,generation);
      CREATE TABLE sobol_control_native_prices(attempt,model_id,input_rate,output_rate);
      CREATE TABLE orchestration_v2_projection_runs(run_id,thread_id,payload_json,status);
      CREATE TABLE orchestration_v2_projection_run_attempts(run_id,thread_id,attempt_id,provider_thread_id,status);
      CREATE TABLE orchestration_v2_projection_provider_threads(thread_id,provider_thread_id,payload_json);
      CREATE TABLE orchestration_v2_projection_provider_turns(thread_id,run_attempt_id,status,payload_json,provider_thread_id,provider_turn_id);
      CREATE TABLE orchestration_v2_projection_turn_items(turn_item_id,thread_id,run_id,provider_thread_id,provider_turn_id,
        payload_json,type,status);
      INSERT INTO sobol_control_activations VALUES ('active','main',0);
      INSERT INTO sobol_control_charges VALUES ('p','main',20,'budget','[3,1]');
      INSERT INTO sobol_control_charge_evidence VALUES
        ('p','main','budget','reserve','{"money":null,"tokens":9,"wallTimeMs":1000}',1,'order'),
        ('p','main','budget','settle','{"money":null,"tokens":4,"wallTimeMs":100}',2,'order');`);
    const p=exam.producer;
    db.prepare("INSERT INTO sobol_control_native_physical VALUES ('p','post',?,?,1,6,3,?,?)").run(
      p.attemptId,p.nativeSessionId,p.workOrderId,model);
    db.prepare("INSERT INTO sobol_control_native_orders VALUES (?,?,'order',?,?,?,?,'active',?,1,'pt',?,1,1,'tree')").run(
      p.attemptId,p.workOrderId,model,profile.modelId,instanceIdValue,p.runId,p.threadId,p.nativeSessionId);
    db.prepare("INSERT INTO sobol_control_native_prices VALUES ('p',?,0,0)").run(profile.modelId);
    db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,?,'completed')").run(p.runId,p.threadId,JSON.stringify(
      {modelSelection:{instanceId:instanceIdValue,model,options:[{id:"variant",value:effort}]}}));
    db.prepare("INSERT INTO orchestration_v2_projection_run_attempts VALUES (?,?,?,'pt','completed')").run(p.runId,p.threadId,p.attemptId);
    db.prepare("INSERT INTO orchestration_v2_projection_provider_threads VALUES (?,'pt',?)").run(p.threadId,
      JSON.stringify({providerInstanceId:instanceIdValue,nativeThreadRef:{nativeId:p.nativeSessionId,strength:"strong"}}));
    db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,'completed','{}','pt','turn')").run(p.threadId,p.attemptId);
    const denied=JSON.stringify({turnAttempt:p.attemptId,sessionID:p.nativeSessionId,generation:1,allowed:false});
    db.prepare("INSERT INTO orchestration_events VALUES ('event-1',0,'sobol-managed-tool','sobol.tool.admission',?,NULL,?,NULL,NULL,?,'server')").run(denied,p.workOrderId,p.threadId);
    for(const n of [0,2])db.prepare("INSERT INTO orchestration_v2_projection_turn_items VALUES (?,?,?,'pt','turn',?,'command_execution','completed')").run(
      "event-"+n,p.threadId,p.runId,JSON.stringify({title:"observed-"+n}));
    const read=()=>runOrg(db,null,qualifiedOfficeProfiles(graph,[profile],100)).find(row=>row.memberId===id("member"))!;
    for(const [i,party] of parties.entries()){
      put(party,"matryoshka","house",party);
      put("marker-"+party,"decision","order");
      const {record}=review(exam,i,q=>{
        for(const row of q.checks)if(row.eventId)row.digest=shaBytes(row.eventId==="event-1"?denied:JSON.stringify({title:row.eventId.replace("event","observed")}));
      });
      const event="review-"+party,command=reviewCommandId(record.command.request);
      db.prepare("INSERT INTO sobol_office_review_records VALUES (?,?,?)").run(id("marker-"+party),id(party),event);
      db.prepare("INSERT INTO orchestration_events VALUES (?,?,'sobol-office-review','sobol.review.recorded',?,?,?,?,?,NULL,'server')").run(
        event,i+1,JSON.stringify({record}),new Date(50).toISOString(),p.workOrderId,command,
        JSON.stringify({principal:fact(record).proof.principal}));
      db.prepare("INSERT INTO orchestration_command_receipts VALUES (?,?,'sobol.review.submit','accepted',?)").run(
        command,i+1,shaBytes(canonical(record)));
      assert.equal(read().status,i===0?"INCOMPLETE":"PASS");
    }
    assert.equal(read().producerWorkOrderId,p.workOrderId);
    assert.equal(read().reviewerWorkOrderIds?.length,2);
    db.exec("UPDATE orchestration_v2_projection_turn_items SET provider_turn_id='not-this-attempt'");
    assert.equal(read().status,"INVALID");
    db.exec("UPDATE orchestration_v2_projection_turn_items SET provider_turn_id='turn'; UPDATE sobol_control_native_orders SET settled=0");
    assert.equal(read().status,"INVALID");
    db.exec("UPDATE sobol_control_native_orders SET settled=1; DELETE FROM orchestration_events WHERE event_id='event-1'");
    assert.equal(read().status,"INVALID");
  } finally {
    db.close();rmSync(tmp,{recursive:true,force:true});
    if(prior===undefined)delete process.env.SOBOL_VERIFIER_PUBLIC_KEY;else process.env.SOBOL_VERIFIER_PUBLIC_KEY=prior;
  }
});
