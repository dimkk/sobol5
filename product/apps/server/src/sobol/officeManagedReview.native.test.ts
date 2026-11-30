import assert from "node:assert/strict";
import {test} from "node:test";
// Execute Git to produce and verify real immutable blob IDs for this integration test.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {execFileSync} from "node:child_process";
// Generate independent Ed25519 keys and sign the actual Git evidence fixture.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {generateKeyPairSync,randomUUID,sign} from "node:crypto";
// The test owns and cleans up a real SQLite database, Git object store and installed PEM file.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {mkdtempSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
// Resolve the native fixture's OS-specific database, PEM and Git-store locations.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {join} from "node:path";
import * as Effect from "effect/Effect";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import {setup} from "./admissionTestFixture.ts";
import migration127 from "../persistence/Migrations/127_SobolReview.ts";
import migration128 from "../persistence/Migrations/128_SobolDelegation.ts";
import {orgSchema} from "./orgSchema.ts";
import {officeSchema} from "./officeSchema.ts";
import {nativeHistorySchema} from "./officeNativeHistory.ts";
import migration150 from "../persistence/Migrations/150_SobolManagedReview.ts";
import {managedReviewSchema,officeAcceptanceSchema} from "./officeAcceptanceSchema.ts";
import {resolveArtifactResource,resolveAcceptedResult} from "./officeAcceptance.ts";
import {officeReviewerContext} from "./officeManagedReview.ts";
import {type Scope} from "./officeAuthority.ts";
import {historicalOrgGraph,instanceId,parseInstanceId} from "./orgTime.ts";
import {execute,organizationCommand} from "./orgRuntime.ts";
import {officeRequest} from "./officeRuntime.ts";
import {submitReattestation} from "./reviewReattest.ts";
import {artifactView,readDecision} from "./officeAcceptance.ts";
import {submitReview} from "./review.ts";
import {canonical,shaBytes} from "./reviewProof.ts";

import type {SobolOperation} from "@t3tools/contracts/sobol-office";

// Terminal T3 projections are controlled integration inputs here. The installed E2E supplies actual browser/provider processes.
for(const verdict of ["accepted","rejected"] as const)test("native managed "+verdict+" verdict binds sealed input and controls append-only repair plans",async()=>{
  const dir=mkdtempSync(join(tmpdir(),"managed-review-")),git=join(dir,"objects.git"),pem=join(dir,"trust.pem");
  const keys=generateKeyPairSync("ed25519");
  execFileSync("git",["init","-q","--bare",git]);writeFileSync(pem,keys.publicKey.export({type:"spki",format:"pem"}));
  const environment=[process.env.SOBOL_ORG_GIT_DIR,process.env.SOBOL_VERIFIER_PUBLIC_KEY];
  process.env.SOBOL_ORG_GIT_DIR=git;process.env.SOBOL_VERIFIER_PUBLIC_KEY=pem;
  const blob=(body:string)=>execFileSync("git",["--git-dir",git,"hash-object","-w","--stdin"],{input:body}).toString().trim();
  const stage="export const original=1;",product="export const result=1;",inputOid=blob(stage),resultOid=blob(product);
  const criteria={items:[{id:"works",text:"The result equals 1."}]},criteriaOid=blob(canonical(criteria));
  const asset={path:"app.mjs",oid:inputOid,digest:"sha256:"+shaBytes(stage)};
  const steps=[{id:"verify",text:"Read the result",verify:"Compare actual result"}],plan={revision:1,steps,digest:"sha256:"+shaBytes(canonical({steps}))};
  const {officeActivationSchema}=await import(process.env.SOBOL_TEST_ACTIVATION_SCHEMA??new URL("./officeActivationSchema.ts",import.meta.url).href);
  try{
    const transferPacket=await Effect.runPromise(Effect.gen(function*(){
      const sql=yield* setup;
      for(const stmt of [...orgSchema,...officeSchema,...nativeHistorySchema,...officeActivationSchema,...officeAcceptanceSchema.filter(sql=>!managedReviewSchema.some(m=>sql===m))])yield* sql.unsafe(stmt);
      // Open an original 144 database, then repeat the managed upgrade without rewriting old receipts.
      assert.equal((yield* sql`SELECT 1 FROM sqlite_schema WHERE name='sobol_office_managed_review'`).length,0);
      yield* migration150;yield* migration150;
      assert.equal((yield* sql`SELECT 1 FROM sqlite_schema WHERE name='sobol_office_managed_review'`).length,1);
      yield* migration127;yield* migration128;
      yield* sql.unsafe("CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT)");
      yield* sql.unsafe(`INSERT INTO auth_sessions VALUES ('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
      const caller={channel:"office" as const,sessionId:"owner"},branch="main",org=(c:unknown)=>organizationCommand(sql,c);
      const at=()=>sql<{n:number}>`SELECT COALESCE(MAX(rev),0) n FROM sobol_org_events WHERE branch='main'`.pipe(Effect.map(r=>r[0]!.n));
      const put=(key:string,kind:string,parent:string|null,extra={})=>Effect.gen(function*(){return yield* org({op:"put",branch,request:randomUUID(),expected:yield* at(),entity:{key,kind,parent,...extra}});});
      yield* org({op:"init",branch});const root=yield* put("org","organization",null);
      const scope:Scope={organizationId:String(root.id),branchId:branch,rootId:null,extent:"subtree"};
      const call=(op:SobolOperation,args:unknown,write=false)=>Effect.gen(function*(){
        const gen=Number((yield* sql<{generation:number}>`SELECT generation FROM sobol_control_branches WHERE branch='main'`)[0]?.generation??0);
        return JSON.parse(JSON.stringify(yield* officeRequest(sql,caller,op,write?{requestId:randomUUID(),scope,expected:{policyRevision:1,branchRevision:yield* at(),activationGeneration:gen},args}:
          {scope,readPoint:{mode:"live"},args})));
      });
      const producerWorker=yield* put("worker","matryoshka","org"),reviewerWorker=yield* put("reviewer","matryoshka","org");
      const order=yield* put("produce","order","worker",{links:[{rel:"assigned",to:"worker"}]});
      const stub=yield* put("criteria","criteria","produce");
      const ref={id:String(stub.id),revision:1,digest:"sha256:"+shaBytes(canonical(criteria))};
      yield* put("criteria","criteria","produce",{text:JSON.stringify({officeV1:{draft:criteria,criteriaRef:ref}})});
      yield* put("plan","plan","produce",{text:JSON.stringify({officeV1:{version:1,steps}})});
      const result=yield* put("result","artifact","produce",{state:"produced",refs:[{kind:"artifact",oid:resultOid}]});
      const artifactRef={id:String(result.id),digest:"sha256:"+shaBytes(product)},subject={producerWorkOrderId:String(order.id),artifactRef,criteriaRef:ref};
      const req=yield* call("acceptance.request",subject,true);assert.equal(req.status,"succeeded",JSON.stringify(req));
      const review=req.resultRef.id as string,reviewKey=parseInstanceId(review)!.key;
      const assigned=yield* call("workOrder.assign",{workOrderId:review,assigneeId:reviewerWorker.id},true);assert.equal(assigned.status,"succeeded",JSON.stringify(assigned));
      const tree=execFileSync("git",["--git-dir",git,"mktree"],{input:""}).toString().trim();
      const prompt=JSON.stringify({workOrderId:order.id,workspaceTree:tree,reviewInput:asset,criteria:{...ref,draft:criteria},plan});
      yield* sql.unsafe(`INSERT INTO sobol_control_activations(id,branch,org,root,extent,request,caller,principal,policy,generation,revision,status)
        VALUES('a','main',?,'org','subtree','request','{}','installation-owner',1,0,?,'running')`,[root.id,yield* at()]);
      for(const [thread,orderId,key,payload,suffix] of [["thread",String(order.id),"produce",prompt,""],["threadR",review,reviewKey,"{}","R"]] as const){
        yield* sql.unsafe(`INSERT INTO sobol_control_native_orders(thread,activation,order_id,order_key,project,model_id,workspace_key,tree_oid,sealed_tree,instance,model,title,prompt,
          create_id,dispatch_id,message,run,attempt,provider_thread,provider_session,native_session,prepared,submitted,settled)
          VALUES(?,'a',?,?,'project','registered','ws',?,?,'opencode','inert','work',?,?,?,?,?,?,?,?,?,1,1,1)`,
          [thread,orderId,key,tree,tree,payload,"create"+suffix,"dispatch"+suffix,"message"+suffix,"run"+suffix,"attempt"+suffix,"pt"+suffix,"ps"+suffix,"native"+suffix]);
      }
      yield* sql.unsafe("UPDATE orchestration_v2_projection_runs SET status='completed' WHERE thread_id='thread'");
      yield* sql.unsafe("UPDATE orchestration_v2_projection_run_attempts SET status='completed' WHERE thread_id='thread'");
      yield* sql.unsafe("INSERT INTO orchestration_v2_projection_runs VALUES ('runR','threadR','running','{}')");
      yield* sql.unsafe("INSERT INTO orchestration_v2_projection_run_attempts VALUES ('attemptR','runR','ptR','threadR','completed')");
      yield* sql.unsafe("INSERT INTO orchestration_v2_projection_provider_threads VALUES('ptR','threadR','active',NULL,?)",[JSON.stringify({providerInstanceId:"opencode",nativeThreadRef:{nativeId:"nativeR",strength:"strong"}})]);
      yield* sql.unsafe("INSERT INTO sobol_control_native_results VALUES('thread','result','results/app.mjs',?)",[resultOid]);
      yield* sql.unsafe("INSERT INTO sobol_control_input_imports VALUES('i','digest',?)",[JSON.stringify({workOrderId:order.id,inputs:[asset]})]);
      const graph=yield* execute(sql,historicalOrgGraph(branch));const source=yield* execute(sql,officeReviewerContext(graph,reviewKey));
      assert.equal(source?.artifact.oid,resultOid);assert.equal(source?.input.oid,inputOid);assert.equal(source?.criteria.body,canonical(criteria));
      const witnesses={producer:{workOrderId:order.id,generation:1,runId:"run",attemptId:"attempt",threadId:"thread",nativeSessionId:"native"},
        reviewer:{workOrderId:review,generation:1,runId:"runR",attemptId:"attemptR",threadId:"threadR",nativeSessionId:"nativeR"}};
      const body={format:"sobol.verdict.v1",decision:verdict==="rejected"?"repair":"accepted",binding:{workOrderId:order.id,generation:1,input:shaBytes(stage),criteria:shaBytes(canonical(criteria)),
        plan:plan.digest.slice(7),artifact:artifactRef.digest.slice(7)},evidence:{...witnesses,observation:"The two client states agree."}};
      const signed={body,signature:sign(null,Buffer.from(canonical(body)),keys.privateKey).toString("base64")};
      const cmd={op:"review.submit",branch,request:"signed",expected:yield* at(),order:"produce",result:"result",criteria:"criteria",key:"verified",
        generation:1,expectedPlanRevision:1,artifactOid:resultOid,criteriaOid,inputOid,receiptOid:blob(canonical(signed))};
      assert.ok(yield* Effect.isFailure(submitReview(sql,cmd,git,pem)),"a still-running reviewer must not certify a result");
      yield* sql.unsafe("UPDATE orchestration_v2_projection_runs SET status='completed' WHERE thread_id='threadR'");
      assert.ok(yield* Effect.isFailure(submitReview(sql,{...cmd,expectedPlanRevision:2},git,pem)),"invalid plan revision must fail");
      const stored=yield* submitReview(sql,cmd,git,pem);
      assert.ok("eventId" in stored);assert.deepEqual(yield* submitReview(sql,cmd,git,pem),stored);
      assert.ok(yield* Effect.isFailure(sql.unsafe("UPDATE orchestration_events SET correlation_id=\'changed\' WHERE event_id=?",[String(stored.eventId)])));
      assert.ok(yield* Effect.isFailure(sql.unsafe("DELETE FROM orchestration_events WHERE event_id=?",[String(stored.eventId)])));
      const claimed=yield* call("acceptance.record",{...subject,reviewWorkOrderId:review,verdict,signedEvidenceRef:{id:stored.eventId,digest:stored.receiptRef}},true);
      assert.equal(claimed.status,"succeeded",JSON.stringify(claimed));
      const entity=yield* call("entity.get",{entityId:claimed.resultRef.id});
      assert.deepEqual(entity.data.entity.stateEvidenceRef,{id:claimed.resultRef.id,digest:claimed.resultRef.digest});
      const read=yield* call("acceptance.get",{acceptanceId:claimed.resultRef.id});
      assert.equal(read.data.decision.validForReadPoint,true);assert.equal(read.data.decision.reviewerIdentityRef,String(reviewerWorker.id));
      const graph2=yield* execute(sql,historicalOrgGraph(branch));
      const revised={workOrderId:String(order.id),basedOnPlanVersion:1,steps:[{id:"repair",text:"Repair the reported result",verify:"Rerun the independent observations"}]};
      const change=yield* call("plan.set",revised,true);
      if(verdict==="accepted"){
        assert.equal(change.status,"rejected");
        const transfer=yield* execute(sql,resolveAcceptedResult({owner:true,write:true,principal:"installation-owner",epoch:0},scope,graph2,
          {artifactRef,criteriaRef:ref,acceptanceRef:{id:claimed.resultRef.id,digest:claimed.resultRef.digest}}));
        assert.equal(transfer.itemKey,"result");assert.equal(transfer.decisionKey,"verified");
      }else{
        assert.equal(change.status,"succeeded",JSON.stringify(change));
        const current=yield* call("plan.get",{workOrderId:String(order.id)});
        assert.equal(current.data.planVersion,2);assert.deepEqual(current.data.steps,revised.steps);
        const original=(yield* officeRequest(sql,caller,"plan.get",{scope,readPoint:{mode:"at",branchId:branch,commitSeq:claimed.commitSeq},args:{workOrderId:String(order.id)}})) as {data?:{planVersion:number;steps:unknown[];planRef:{id:string}}};
        assert.ok(original.data);assert.equal(original.data.planVersion,1);assert.deepEqual(original.data.steps,steps);
        assert.notEqual(original.data.planRef.id,current.data.planRef.id);
        assert.equal((yield* call("plan.set",revised,true)).error.code,"STALE_REVISION");
        assert.equal((yield* call("acceptance.get",{acceptanceId:claimed.resultRef.id})).data.decision.validForReadPoint,true);
      }
      assert.equal((yield* sql<{n:number}>`SELECT COUNT(*) n FROM sobol_bindings`)[0]!.n,0);
      assert.ok(producerWorker.id);
      const checkpoint=yield* org({op:"checkpoint",branch,request:"export-point",expected:yield* at(),root:null,scope:"subtree"});
      const snapshot=yield* org({op:"export",checkpoint:checkpoint.checkpoint});
      return {snapshot,checkpoint:String(checkpoint.checkpoint),command:cmd,source:signed,
        sourceDecisionOrigin:instanceId(graph2.namespace,cmd.key),markerKey:parseInstanceId(claimed.resultRef.id)!.key,body};
    }).pipe(Effect.scoped,Effect.provide(NodeSqlite.layer({filename:join(dir,"test.sqlite")}))));
    // Move only the portable objects to a separate database and Git store under an independent public trust root.
    const receiverGit=join(dir,"receiver.git"),receiverPem=join(dir,"receiver.pem"),receiver=generateKeyPairSync("ed25519");
    execFileSync("git",["init","--quiet","--bare",receiverGit]);
    const exported=transferPacket.command;
    for(const oid of [exported.artifactOid,exported.criteriaOid,exported.inputOid,exported.receiptOid]){
      const bytes=execFileSync("git",["--git-dir",git,"cat-file","blob",oid]);
      const restored=execFileSync("git",["--git-dir",receiverGit,"hash-object","-w","--stdin"],{input:bytes}).toString().trim();
      assert.equal(restored,oid);
    }
    writeFileSync(receiverPem,receiver.publicKey.export({type:"spki",format:"pem"}));process.env.SOBOL_ORG_GIT_DIR=receiverGit;
    process.env.SOBOL_VERIFIER_PUBLIC_KEY=receiverPem;
    const {command:submitted,source,snapshot,checkpoint,sourceDecisionOrigin,markerKey}=transferPacket;
    const sourceDigest="sha256:"+shaBytes(canonical(source)),manifestDigest="sha256:"+shaBytes(canonical({checkpoint,sourceId:snapshot.sourceId})),branch="receiver";
    const attestation={format:"sobol.office.managed-reattest.v1",checkpoint,sourceReceiptDigest:sourceDigest,
      sourceSigner:"verifier:"+shaBytes(keys.publicKey.export({type:"spki",format:"der"})),sourceDecisionOrigin,receiverBranch:branch,manifestDigest};
    const signAtReceiver=(details:typeof attestation,signer=receiver)=>{
      const body={format:"sobol.verdict.v1",decision:"accepted",binding:source.body.binding,evidence:{reattest:details,observations:{test:"independent fixture recheck"}}};
      const receipt={body,signature:sign(null,Buffer.from(canonical(body)),signer.privateKey).toString("base64")};
      return execFileSync("git",["--git-dir",receiverGit,"hash-object","-w","--stdin"],{input:canonical(receipt)}).toString().trim();
    };
    await Effect.runPromise(Effect.gen(function*(){
      const sql=yield* setup;
      for(const stmt of [...orgSchema,...officeSchema,...officeAcceptanceSchema])yield* sql.unsafe(stmt);
      yield* organizationCommand(sql,{op:"restore",request:"receive",branch,snapshot});
      const g=yield* execute(sql,historicalOrgGraph(branch)),scope:Scope={organizationId:instanceId(g.namespace,"org"),branchId:branch,rootId:null,extent:"subtree"};
      const marker=g.nodes.get(markerKey)!;
      yield* sql.unsafe("INSERT INTO sobol_control_branches(branch,org,name,creator) VALUES(?,?,?,?)",[branch,scope.organizationId,"Restored","installation-owner"]);
      // This test models state.restore's already verified immutable lineage. The clean installer test drives the full receiver.
      yield* sql.unsafe("CREATE TABLE sobol_control_restores(branch TEXT PRIMARY KEY,source_branch TEXT,source_namespace TEXT,native_digest TEXT,manifest_digest TEXT)");
      yield* sql.unsafe("INSERT INTO sobol_control_restores VALUES(?,?,?,?,?)",[branch,"main",String(snapshot.sourceId),checkpoint,manifestDigest]);
      const cmd={...submitted,op:"review.reattest",branch,expected:g.at,request:"b-review",checkpoint,sourceReceiptOid:submitted.receiptOid,receiptOid:signAtReceiver(attestation)};
      assert.ok(yield* Effect.isFailure(execute(sql,readDecision(g,scope,marker))),"donor attestation is not receiver approval");
      assert.ok(yield* Effect.isFailure(submitReattestation(sql,{...cmd,receiptOid:signAtReceiver(attestation,keys)},receiverGit,receiverPem)));
      for(const wrong of [{receiverBranch:"other"},{sourceReceiptDigest:"sha256:"+"0".repeat(64)},{manifestDigest:"sha256:"+"1".repeat(64)},{sourceDecisionOrigin:"unrelated"}]){
        assert.ok(yield* Effect.isFailure(submitReattestation(sql,{...cmd,receiptOid:signAtReceiver({...attestation,...wrong})},receiverGit,receiverPem)),"inconsistent receiver binding");
      }
      const ack=yield* submitReattestation(sql,cmd,receiverGit,receiverPem);
      assert.equal(ack.result,"verified");assert.deepEqual(yield* submitReattestation(sql,cmd,receiverGit,receiverPem),ack);
      const projection=yield* execute(sql,readDecision(g,scope,marker));
      assert.equal(projection.data.id,instanceId(g.namespace,markerKey));assert.equal(projection.data.validForReadPoint,true);
      assert.equal(projection.data.artifactRef.digest,"sha256:"+source.body.binding.artifact);
      const visible=new Set(g.nodes.keys());
      const inspected=yield* execute(sql,artifactView(g,scope,{artifactRef:projection.data.artifactRef},visible));
      assert.deepEqual(inspected.artifact.acceptanceIds,[projection.data.id]);
      const validated=yield* execute(sql,resolveAcceptedResult({owner:true,write:true,principal:"installation-owner",epoch:0},scope,g,
        {artifactRef:projection.data.artifactRef,criteriaRef:projection.data.criteriaRef,acceptanceRef:{id:projection.data.id,digest:"sha256:"+shaBytes(canonical(marker))}}));
      assert.equal(validated.decisionKey,submitted.key);
      assert.ok(yield* Effect.isFailure(execute(sql,readDecision(g,{...scope,extent:"self",rootId:projection.data.id},marker))),"receiver approval still requires scope");
      assert.equal((yield* sql`SELECT 1 FROM sobol_office_review_records`).length,0);
      assert.equal((yield* sql`SELECT 1 FROM sobol_bindings`).length,0);
    }).pipe(Effect.scoped,Effect.provide(NodeSqlite.layer({filename:join(dir,"receiver.sqlite")}))));
  }finally{
    for(const [i,key] of ["SOBOL_ORG_GIT_DIR","SOBOL_VERIFIER_PUBLIC_KEY"].entries()){if(environment[i]===undefined)delete process.env[key];else process.env[key]=environment[i];}
    rmSync(dir,{recursive:true,force:true});
  }
});
