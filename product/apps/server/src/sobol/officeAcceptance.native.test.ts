import assert from "node:assert/strict";
import {test} from "node:test";
import {execFileSync} from "node:child_process";
import {generateKeyPairSync,randomUUID,sign} from "node:crypto";
import {mkdtempSync,readFileSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import * as Effect from "effect/Effect";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import {setup,intent,turn} from "./admissionTestFixture.ts";
import {bindProfile} from "./admission.ts";
import migration127 from "../persistence/Migrations/127_SobolReview.ts";
import migration128 from "../persistence/Migrations/128_SobolDelegation.ts";
import {orgSchema} from "./orgSchema.ts";
import {officeSchema} from "./officeSchema.ts";
import {nativeHistorySchema} from "./officeNativeHistory.ts";
import {officeAcceptanceSchema} from "./officeAcceptanceSchema.ts";
import {officeReviewState,orderEvidence,resolveArtifactResource,resolveAcceptedResult} from "./officeAcceptance.ts";
import {officeSignals} from "./officeFeedback.ts";
import {officeRepairEvidence} from "./officeRepairEvidence.ts";
import {rows,type Scope} from "./officeAuthority.ts";
import {historicalOrgGraph,instanceId,parseInstanceId} from "./orgTime.ts";
import {execute,organizationCommand} from "./orgRuntime.ts";
import {officeRequest} from "./officeRuntime.ts";
import {submitReview} from "./review.ts";
import {canonical,shaBytes} from "./reviewProof.ts";
import {canonicalPlan} from "./planFormat.ts";
import {handlePlan} from "./plan.ts";
import type {SobolOperation} from "@t3tools/contracts/sobol-office";

type Generated = {seed:number;sequence:number;limit:number;extra:number;retries:number;verdict:"accepted"|"rejected"};
const campaign=process.env.SOBOL_ACCEPTANCE_CASES;
const cases: {verdict:"accepted"|"rejected";generated?:Generated}[]=campaign
  ? (JSON.parse(readFileSync(campaign,"utf8")) as Generated[]).map(g=>({verdict:g.verdict,generated:g}))
  : [{verdict:"accepted"},{verdict:"rejected"}];
for (const {verdict,generated} of cases) test("H2 "+verdict+(generated?" "+generated.seed+"/"+generated.sequence:"")+" verdict binds a separate native reviewer and exact Git bytes across current and historical Office reads",async()=>{
  const dir=mkdtempSync(join(tmpdir(),"sobol-office-review-")),git=join(dir,"objects.git"),pem=join(dir,"key.pem");
  const keysA=generateKeyPairSync("ed25519"),keysB=generateKeyPairSync("ed25519");
  const keys=verdict==="accepted"?keysB:keysA;
  execFileSync("git",["init","-q","--bare",git]);
  writeFileSync(pem,[keysA,keysB].map(k=>k.publicKey.export({type:"spki",format:"pem"})).join("\n"));
  const previous=[process.env.SOBOL_ORG_GIT_DIR,process.env.SOBOL_VERIFIER_PUBLIC_KEY,process.env.SOBOL_PLAN_PROFILE];
  process.env.SOBOL_ORG_GIT_DIR=git;process.env.SOBOL_VERIFIER_PUBLIC_KEY=pem;process.env.SOBOL_PLAN_PROFILE="1";
  const blob=(bytes:string|Buffer)=>execFileSync("git",["--git-dir",git,"hash-object","-w","--stdin"],{input:bytes}).toString().trim();
  const suffix=generated?" "+generated.seed+"/"+generated.sequence:"";
  const artifact="result version 1"+suffix,criterion="check final bytes"+suffix,input="owner brief"+suffix;
  let signedBody:unknown, signature="";
  const artifactOid=blob(artifact),criteriaOid=blob(criterion),inputOid=blob(input);
  const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAEElEQVR4AQEFAPr/ANw8I/8FbgI7ljPmmgAAAABJRU5ErkJggg==","base64");
  const image={name:"defect.png",oid:blob(png),digest:"sha256:"+shaBytes(png),mediaType:"image/png"};
  try{
    await Effect.runPromise(Effect.gen(function*(){
      const sql=yield* setup;
      for(const statement of [...orgSchema,...officeSchema,...nativeHistorySchema,...officeAcceptanceSchema])yield* sql.unsafe(statement);
      yield* migration127;yield* migration128;
      yield* sql.unsafe(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT)`);
      yield* sql.unsafe(`INSERT INTO auth_sessions VALUES ('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
      const branch="main",caller={channel:"office" as const,sessionId:"owner"};
      const org=(c:unknown)=>organizationCommand(sql,c);
      const at=()=>sql<{rev:number}>`SELECT COALESCE(MAX(rev),0) AS rev FROM sobol_org_events WHERE branch='main'`.pipe(Effect.map(row=>row[0]!.rev));
      const put=(key:string,kind:string,parent:string|null,extra:Record<string,unknown>={})=>Effect.gen(function*(){
        return yield* org({op:"put",branch,request:randomUUID(),expected:yield* at(),entity:{key,kind,parent,...extra}});
      });
      yield* org({op:"init",branch});
      const root=yield* put("org","organization",null);
      const scope:Scope={organizationId:String(root.id),branchId:branch,rootId:null,extent:"subtree"};
      const worker=yield* put("producer-agent","matryoshka","org");
      const reviewerAgent=yield* put("reviewer-agent","matryoshka","org");
      const producer=yield* put("producer","order","org",{refs:[{kind:"input",oid:inputOid}],links:[{rel:"assigned",to:"producer-agent"}]});
      const criteria=yield* put("criteria","criteria","producer",{refs:[{kind:"criteria",oid:criteriaOid}]});
      const staged=yield* put("staged","artifact","producer",{state:"input",text:JSON.stringify({officeV1:{role:"input",title:"Brief"}}),refs:[{kind:"artifact",oid:inputOid}]});
      const product=yield* put("result","artifact","producer",{refs:[{kind:"artifact",oid:artifactOid}]});
      const producerId=String(producer.id),artifactRef={id:String(product.id),digest:"sha256:"+shaBytes(artifact)};
      const criteriaRef={id:String(criteria.id),digest:"sha256:"+shaBytes(criterion),revision:Number(criteria.at)};
      const subject={producerWorkOrderId:producerId,artifactRef,criteriaRef};
      const call=(op:SobolOperation,args:unknown,mutation=false,readPoint:unknown={mode:"live"})=>Effect.gen(function*(){
        const raw=yield* officeRequest(sql,caller,op,mutation?{scope,args,requestId:randomUUID(),expected:{branchRevision:yield* at(),policyRevision:1,activationGeneration:Number((yield* sql<{generation:number}>`SELECT generation FROM sobol_control_branches WHERE branch='main'`)[0]?.generation??0)}}:{scope,args,readPoint});
        return JSON.parse(JSON.stringify(raw));
      });
      const stagedRef={id:String(staged.id),digest:"sha256:"+shaBytes(input)};
      assert.equal((yield* call("acceptance.request",{...subject,artifactRef:stagedRef},true)).error.code,"EVIDENCE_INVALID");
      assert.equal((yield* call("artifact.get",{artifactRef:stagedRef})).data.artifact.sizeBytes,Buffer.byteLength(input));
      const accepted=yield* call("acceptance.request",subject,true);
      assert.equal(accepted.status,"succeeded",JSON.stringify(accepted));
      const reviewerId=accepted.resultRef.id as string;
      const assigned=yield* call("workOrder.assign",{workOrderId:reviewerId,assigneeId:reviewerAgent.id},true);
      assert.equal(assigned.status,"succeeded",JSON.stringify(assigned));
      const setRun=(suffix:string)=>Effect.gen(function*(){
        yield* sql.unsafe("INSERT INTO orchestration_v2_projection_threads VALUES(?,?,NULL,NULL)",["thread"+suffix,"pt"+suffix]);
        yield* sql.unsafe("INSERT INTO orchestration_v2_projection_runs VALUES(?,?,'running',?)",["run"+suffix,"thread"+suffix,JSON.stringify({activeAttemptId:"attempt"+suffix})]);
        yield* sql.unsafe("INSERT INTO orchestration_v2_projection_run_attempts VALUES(?,?,?,?,'running')",["attempt"+suffix,"run"+suffix,"pt"+suffix,"thread"+suffix]);
        yield* sql.unsafe("INSERT INTO orchestration_v2_projection_provider_threads VALUES(?,?,'active',NULL,?)",["pt"+suffix,"thread"+suffix,JSON.stringify({providerInstanceId:"opencode",nativeThreadRef:{nativeId:"native"+suffix,strength:"strong"}})]);
      });
      yield* setRun("R");
      for(const [who,suffix] of [[producerId,""],[reviewerId,"R"]] as const){
        yield* sql.withTransaction(bindProfile(sql,{...intent,commandId:"bind"+(suffix||"P"),threadId:"thread"+suffix,workOrderId:who,planEnabled:true,
          credentialDigest:shaBytes("grant"+suffix),workerId:shaBytes("worker"+suffix),artifactDigest:shaBytes(artifact),criteriaDigest:shaBytes(criterion)},
          {...turn,threadId:"thread"+suffix,runId:"run"+suffix,attemptId:"attempt"+suffix,providerThreadId:"pt"+suffix,sessionID:"native"+suffix,model:"sobol-fixture/inert"},1));
      }
      const workflow={steps:[{text:"Produce result",verify:"Compare the pinned bytes"}]};
      const plan=shaBytes(canonicalPlan(workflow)),nativeScope={workOrderId:producerId,generation:1};
      yield* sql.withTransaction(handlePlan(sql,nativeScope,{kind:"plan.capture",contextKey:"first"}));
      yield* sql.withTransaction(handlePlan(sql,nativeScope,{kind:"plan.record",contextKey:"first",invocationId:"plan",expectedRevision:0,plan:workflow,digest:plan}));
      const attest=(key:string,witness:Record<string,unknown>,repair:unknown=undefined)=>Effect.gen(function*(){
        const body={format:"sobol.verdict.v1",decision:verdict==="accepted"?"accepted":"repair",binding:{workOrderId:producerId,generation:1,input:shaBytes(input),criteria:shaBytes(criterion),plan,artifact:shaBytes(artifact)},
          evidence:{...(repair?{repair}:{}),reviewer:witness,producer:{workOrderId:producerId,generation:1,threadId:"thread",runId:"run",attemptId:"attempt",nativeSessionId:"native"},observation:"Pinned bytes match the declared criterion "+key}};
        const receipt={body,signature:sign(null,Buffer.from(canonical(body)),keys.privateKey).toString("base64")};
        if(key==="signed"){signedBody=body;signature=receipt.signature;}
        const cmd={op:"review.submit",branch,request:key,expected:yield* at(),order:"producer",result:"result",criteria:"criteria",key,generation:1,expectedPlanRevision:1,artifactOid,criteriaOid,inputOid,receiptOid:blob(canonical(receipt))};
        const submitted=yield* submitReview(sql,cmd,git,pem);
        const [event]=yield* sql<{event_id:string}>`SELECT event_id FROM orchestration_events WHERE event_type='sobol.review.recorded' AND json_extract(payload_json,'$.record.command.key')=${key}`;
        return {id:event!.event_id,digest:submitted.receiptRef};
      });
      const witness={workOrderId:reviewerId,generation:1,runId:"runR",attemptId:"attemptR",threadId:"threadR",nativeSessionId:"nativeR"};
      const self=yield* attest("self",{...witness,workOrderId:producerId});
      const record=(signedEvidenceRef:unknown)=>call("acceptance.record",{...subject,reviewWorkOrderId:reviewerId,signedEvidenceRef,verdict},true);
      assert.equal((yield* record(self)).error.code,"SELF_ACCEPTANCE_FORBIDDEN");
      yield* put("reviewer-agent","matryoshka","producer-agent");
      const descendant=yield* attest("descendant",witness);
      yield* put("reviewer-agent","matryoshka","org");
      assert.equal((yield* record(descendant)).error.code,"LINEAGE_ACCEPTANCE_FORBIDDEN");
      const wrongRun=yield* attest("wrongrun",{...witness,runId:"unrelated"});
      assert.equal((yield* record(wrongRun)).error.code,"EVIDENCE_INVALID");
      if(verdict==="rejected"){
        const changed=yield* attest("staleimage",witness,{assets:[{...image,digest:"sha256:"+"0".repeat(64)}]});
        assert.equal((yield* record(changed)).error.code,"EVIDENCE_INVALID");
      }
      const real=yield* attest("signed",witness,verdict==="rejected"?{assets:[image]}:undefined);
      assert.equal((yield* record({...real,digest:"sha256:"+"0".repeat(64)})).error.code,"EVIDENCE_INVALID");
      yield* org({op:"pause",branch,expected:yield* at(),request:randomUUID(),root:null,scope:"subtree"});
      yield* call("organization.get",{});
      if(generated) {
        yield* org({op:"resume",branch,expected:yield* at(),request:randomUUID(),root:null,scope:"subtree"});
        for(let n=0;n<generated.extra;n++)yield* put("generated-"+n,"knowledge","org");
        yield* org({op:"pause",branch,expected:yield* at(),request:randomUUID(),root:null,scope:"subtree"});
        yield* call("organization.get",{});
      }
      const page=(limit:number,cursor?:string)=>Effect.gen(function*(){
        return JSON.parse(JSON.stringify(yield* officeRequest(sql,caller,"organization.get",{
          scope,args:{},readPoint:{mode:"live"},page:{limit,...(cursor?{cursor}:{})}})));
      });
      const before=generated?yield* execute(sql,historicalOrgGraph(branch)):null;
      const initial=generated?yield* page(generated.limit):null;
      const req={scope,args:{...subject,reviewWorkOrderId:reviewerId,signedEvidenceRef:real,verdict},
        requestId:randomUUID(),expected:{branchRevision:yield* at(),policyRevision:1,activationGeneration:
          Number((yield* sql<{generation:number}>`SELECT generation FROM sobol_control_branches WHERE branch='main'`)[0]?.generation??0)}};
      const submit=()=>Effect.map(officeRequest(sql,caller,"acceptance.record",req),v=>JSON.parse(JSON.stringify(v)));
      const decision=generated?yield* submit():yield* record(real);
      const pages:{cut:number;ids:string[]}[]=[];
      const retries:{request:string;operation:string;commit:number}[]=[];
      let frozenIds:string[]=[];
      if(generated && before) {
        frozenIds=[...before.nodes.keys()].sort().map(k=>instanceId(before.namespace,k));
        assert.equal(initial.page.hasMore,true);
        for(let n=0;n<generated.retries;n++){
          const same=yield* submit();assert.deepEqual(same,decision);
          retries.push({request:same.requestId,operation:same.operationId,commit:same.commitSeq});
        }
        let frame=initial;
        const seen=new Set<string>();
        for(;;) {
          assert.equal(frame.readPoint.commitSeq,initial.readPoint.commitSeq);
          pages.push({cut:frame.readPoint.commitSeq,ids:frame.data.entities.map((e:{id:string})=>e.id)});
          if(!frame.page.hasMore)break;
          const cursor=frame.page.nextCursor as string;
          assert.ok(cursor && !seen.has(cursor));seen.add(cursor);
          frame=yield* page(generated.limit,cursor);
        }
        assert.deepEqual(pages.flatMap(p=>p.ids),frozenIds);
        assert.ok(decision.commitSeq>initial.readPoint.commitSeq);
        const duplicate=yield* sql<{n:number}>`SELECT COUNT(*) AS n FROM sobol_control_commits WHERE request=${req.requestId}`;
        assert.equal(duplicate[0]!.n,1);
      }
      assert.equal(decision.status,"succeeded",JSON.stringify(decision));
      assert.equal((yield* record(real)).error.code,"EVIDENCE_INVALID");
      // Historical trust is pinned by the native signed event and immutable Office decision.
      const rotated=generateKeyPairSync("ed25519");writeFileSync(pem,rotated.publicKey.export({type:"spki",format:"pem"}));
      const args={acceptanceId:decision.resultRef.id};
      const view=yield* call("acceptance.get",args);
      assert.equal(view.data.decision.independence,"verified");
      assert.equal(view.data.decision.reviewerIdentityRef,shaBytes("workerR"));assert.equal(view.data.decision.validForReadPoint,true);
      const metadata=yield* call("artifact.get",{artifactRef});
      assert.equal(metadata.data.artifact.sizeBytes,Buffer.byteLength(artifact));assert.deepEqual(metadata.data.artifact.acceptanceIds,[decision.resultRef.id]);
      const list=yield* call("workOrders.list",{});const work=list.data.items.find((o:{id:string})=>o.id===producerId);
      assert.deepEqual(work.resultRefs,[artifactRef]);assert.equal(work.acceptanceState,verdict==="accepted"?"independently_accepted":"rejected");
      const actor={principal:"installation-owner",owner:true,epoch:0,write:true};
      const graph=yield* execute(sql,historicalOrgGraph(branch));
      assert.deepEqual(yield* execute(sql,resolveArtifactResource(actor,scope,graph,artifactRef.id)),artifactRef);
      assert.ok(yield* Effect.isFailure(execute(sql,resolveArtifactResource(actor,{...scope,rootId:reviewerId,extent:"self"},graph,artifactRef.id))));
      yield* sql.unsafe("CREATE TABLE sobol_control_native_results(thread TEXT,artifact_key TEXT,path TEXT,oid TEXT)");
      assert.equal(yield* execute(sql,officeRepairEvidence(graph,"producer","another-thread")),null);
      if(verdict==="rejected"){
        assert.ok(yield* Effect.isFailure(execute(sql,officeRepairEvidence(graph,"producer","thread"))));
        yield* sql.unsafe("INSERT INTO sobol_control_native_results VALUES(?,?,?,?)",["thread","result","results/submission",artifactOid]);
        const repair=yield* execute(sql,officeRepairEvidence(graph,"producer","thread"));
        assert.equal(repair?.marker,decision.resultRef.id);assert.equal(repair!.assets[1]!.oid,image.oid);
        assert.equal(repair!.assets[0]!.mediaType,"application/json");assert.equal(JSON.parse(repair!.report).body.decision,"repair");
        if(!generated){
          yield* sql.unsafe("CREATE TABLE sobol_control_activations(id TEXT,branch TEXT,status TEXT,generation INTEGER)");
          yield* sql.unsafe("CREATE TABLE sobol_control_native_orders(thread TEXT,order_id TEXT,order_key TEXT,attempt TEXT,run TEXT,native_session TEXT,settled INTEGER,activation TEXT,repair_marker TEXT)");
          yield* sql.unsafe("INSERT INTO sobol_control_activations VALUES ('correction','main','running',0)");
          yield* sql.unsafe("INSERT INTO sobol_control_native_orders VALUES ('thread',?,'producer','attempt','run','native',1,'correction','prior')",[producerId]);
          const trace={workOrderId:producerId,threadId:"thread",modelId:"profile",runId:"run",
            attemptId:"attempt",status:"completed",evidence:{id:real.id,digest:real.digest}};
          const signals=(view:typeof trace)=>execute(sql,officeSignals(graph,decision.commitSeq,[view],[],"ACTIVE"));
          const repairStatus=(list:{kind:string;status:string}[])=>list.find(s=>s.kind==="repair")?.status;
          assert.equal(repairStatus(yield* signals(trace)),"rejected");
          assert.equal(repairStatus(yield* signals({...trace,threadId:"other"})),"awaiting-review");
          assert.equal(repairStatus(yield* signals({...trace,attemptId:"other"})),"awaiting-review");
        }
      }else assert.equal(yield* execute(sql,officeRepairEvidence(graph,"producer","thread")),null);
      const frozen={artifactRef,criteriaRef,acceptanceRef:{id:decision.resultRef.id,digest:decision.resultRef.digest}};
      if(verdict==="accepted"){
        const resolved=yield* execute(sql,resolveAcceptedResult(actor,scope,graph,frozen));
        assert.equal(resolved.itemKey,"result");assert.equal(resolved.decisionKey,"signed");assert.equal(resolved.artifactDigest,artifactRef.digest);
      }else{
        assert.ok(yield* Effect.isFailure(execute(sql,resolveAcceptedResult(actor,scope,graph,frozen))));
      }
      yield* org({op:"resume",branch,expected:yield* at(),request:randomUUID(),root:null,scope:"subtree"});
      const markerKey=parseInstanceId(decision.resultRef.id)!.key;
      assert.ok(yield* Effect.isFailure(put(markerKey,"decision","producer",{text:"edited"})));
      if(!generated&&verdict==="accepted"){
        yield* put("other","artifact","producer",{refs:[{kind:"artifact",oid:blob("another output")}]});
        const amended=yield* execute(sql,historicalOrgGraph(branch));
        for(const candidate of [amended,{...amended,nodes:new Map([...amended.nodes].reverse())}]){
          const review=yield* execute(sql,orderEvidence(candidate,scope,candidate.nodes.get("producer")!,new Set(candidate.nodes.keys()),0));
          assert.equal(review.resultRefs.length,2);
          assert.equal(review.acceptanceState,"stale","an extra output cannot inherit a prior accepted result");
          assert.equal((yield* execute(sql,officeReviewState(candidate,0))).accepted.has("producer"),false);
        }
        yield* org({op:"pause",branch,expected:yield* at(),request:randomUUID(),root:null,scope:"subtree"});
        yield* call("workOrders.list",{});
        const again=yield* call("acceptance.request",subject,true);
        assert.equal(again.status,"succeeded",JSON.stringify(again.error));
        const pending=yield* call("workOrders.list",{});
        assert.equal(pending.data.items.find((o:{id:string})=>o.id===producerId).acceptanceState,"requested");
        yield* org({op:"resume",branch,expected:yield* at(),request:randomUUID(),root:null,scope:"subtree"});
        const earlier=yield* call("workOrders.list",{},false,{mode:"at",branchId:branch,commitSeq:decision.commitSeq});
        assert.equal(earlier.data.items.find((o:{id:string})=>o.id===producerId).acceptanceState,"independently_accepted");
      }
      yield* put("result","artifact","producer",{refs:[{kind:"artifact",oid:blob("amended result")}]});
      assert.equal((yield* call("acceptance.get",args)).data.decision.validForReadPoint,false);
      assert.equal((yield* call("acceptance.get",args,false,{mode:"at",branchId:branch,commitSeq:decision.commitSeq})).data.decision.validForReadPoint,true);
      assert.equal((yield* call("artifact.get",{artifactRef})).error.code,"ARTIFACT_CHANGED");
      assert.ok(worker.id && parseInstanceId(reviewerId));
      if(generated){
        const historic=(yield* call("acceptance.get",args,false,{mode:"at",branchId:branch,commitSeq:decision.commitSeq})).data.decision;
        const current=(yield* call("acceptance.get",args)).data.decision;
        const output=process.env.SOBOL_ACCEPTANCE_REPORTS!;
        writeFileSync(join(output,generated.seed+"-"+generated.sequence+".json"),JSON.stringify({
          generated,artifact,criterion,input,artifactOid,criteriaOid,inputOid,plan,publicKey:keys.publicKey.export({type:"spki",format:"pem"}),
          signedBody,signature,real,producerId,reviewerId,artifactRef,criteriaRef,frozenIds,pages,retries,
          ...(verdict==="rejected"?{repairPng:png.toString("base64")} : {}),
          decision:{request:decision.requestId,operation:decision.operationId,commit:decision.commitSeq,ref:decision.resultRef},
          historical:historic,
          current:{id:current.id,valid:current.validForReadPoint},verdict
        })+"\n");
      }
    }).pipe(Effect.scoped,Effect.provide(NodeSqlite.layer({filename:join(dir,"state.sqlite")}))));
  }finally{
    for(const [i,k]of ["SOBOL_ORG_GIT_DIR","SOBOL_VERIFIER_PUBLIC_KEY","SOBOL_PLAN_PROFILE"].entries()){if(previous[i]===undefined)delete process.env[k];else process.env[k]=previous[i];}
    rmSync(dir,{recursive:true,force:true});
  }
});
