import assert from "node:assert/strict";
import {test} from "node:test";
import {execFileSync} from "node:child_process";
import {generateKeyPairSync,randomUUID,sign} from "node:crypto";
import {mkdtempSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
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
import {rows,type Scope} from "./officeAuthority.ts";
import {historicalOrgGraph,parseInstanceId} from "./orgTime.ts";
import {execute,organizationCommand} from "./orgRuntime.ts";
import {officeRequest} from "./officeRuntime.ts";
import {provisionProgram} from "./officeProvision.ts";
import {designatedFinalizer,reviewFinalizationPath} from "./officeReviewFinalizer.ts";
import {submitReview} from "./review.ts";
import {canonical,shaBytes} from "./reviewProof.ts";

import type {SobolOperation} from "@t3tools/contracts/sobol-office";

// Terminal T3 projections are controlled integration inputs here. The installed E2E supplies actual browser/provider processes.
for(const [criteriaSource,verdict,identity] of [["direct","accepted","owner"],["inherited","accepted","reviewer"],
  ["inherited","repair","reviewer"],["inherited","accepted","different worker"]] as const)
test(`native managed submission requires terminal producer + reviewer T3 projections, immutable issued input, ${criteriaSource} criteria, plan and ${verdict} result (${identity})`,async()=>{
  const dir=mkdtempSync(join(tmpdir(),"managed-review-")),git=join(dir,"objects.git"),pem=join(dir,"trust.pem");
  const keys=generateKeyPairSync("ed25519");
  execFileSync("git",["init","-q","--bare",git]);writeFileSync(pem,keys.publicKey.export({type:"spki",format:"pem"}));
  const environment=[process.env.SOBOL_ORG_GIT_DIR,process.env.SOBOL_VERIFIER_PUBLIC_KEY];
  process.env.SOBOL_ORG_GIT_DIR=git;process.env.SOBOL_VERIFIER_PUBLIC_KEY=pem;
  const blob=(body:string|Buffer)=>execFileSync("git",["--git-dir",git,"hash-object","-w","--stdin"],{input:body}).toString().trim();
  const stage="export const original=1;",product="export const result=1;",inputOid=blob(stage),resultOid=blob(product);
  const criteria={items:[{id:"works",text:"The result equals 1."}]},criteriaOid=blob(canonical(criteria));
  const asset={path:"app.mjs",oid:inputOid,digest:"sha256:"+shaBytes(stage)};
  const steps=[{id:"verify",text:"Read the result",verify:"Compare actual result"}],plan={revision:1,steps,digest:"sha256:"+shaBytes(canonical({steps}))};
  const {officeActivationSchema}=await import(process.env.SOBOL_TEST_ACTIVATION_SCHEMA??new URL("./officeActivationSchema.ts",import.meta.url).href);
  try{
    await Effect.runPromise(Effect.gen(function*(){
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
        const [policy]=yield* sql<{policy:number}>`SELECT policy FROM sobol_control_authority WHERE singleton=1`;
        return JSON.parse(JSON.stringify(yield* officeRequest(sql,caller,op,write?{requestId:randomUUID(),scope,expected:{policyRevision:policy!.policy,branchRevision:yield* at(),activationGeneration:gen},args}:
          {scope,readPoint:{mode:"live"},args})));
      });
      const producerWorker=yield* put("worker","matryoshka","org"),reviewerWorker=yield* put("reviewer","matryoshka","org");
      const keeperOrder=yield* put("keeper-work","order","org");
      const parent=criteriaSource==="direct"?"produce":"keeper-work";
      const order=yield* put("produce","order","worker",{links:[{rel:"assigned",to:"worker"},{rel:"parent-order",to:"keeper-work"}]});
      const stub=yield* put("criteria","criteria",parent);
      const ref={id:String(stub.id),revision:1,digest:"sha256:"+shaBytes(canonical(criteria))};
      yield* put("criteria","criteria",parent,{text:JSON.stringify({officeV1:{draft:criteria,criteriaRef:ref}})});
      yield* put("produce","order","worker",{links:[{rel:"assigned",to:"worker"},{rel:"parent-order",to:"keeper-work"}],
        text:JSON.stringify({officeV1:{title:"Produce",criteriaRef:ref,parentWorkOrderId:keeperOrder.id}})});
      const other=yield* put("other-criteria","criteria","keeper-work");
      const otherRef={...ref,id:String(other.id)};
      yield* put("other-criteria","criteria","keeper-work",{text:JSON.stringify({officeV1:{draft:criteria,criteriaRef:otherRef}})});
      yield* put("plan","plan","produce",{text:JSON.stringify({officeV1:{version:1,steps}})});
      const result=yield* put("result","artifact","produce",{state:"produced",refs:[{kind:"artifact",oid:resultOid}]});
      const artifactRef={id:String(result.id),digest:"sha256:"+shaBytes(product)},subject={producerWorkOrderId:String(order.id),artifactRef,criteriaRef:ref};
      const mismatch=yield* call("acceptance.request",{...subject,criteriaRef:otherRef},true);
      assert.equal(mismatch.error.code,"EVIDENCE_INVALID");
      const req=yield* call("acceptance.request",subject,true);assert.equal(req.status,"succeeded",JSON.stringify(req));
      const review=req.resultRef.id as string,reviewKey=parseInstanceId(review)!.key;
      const assigned=yield* call("workOrder.assign",{workOrderId:review,assigneeId:reviewerWorker.id},true);assert.equal(assigned.status,"succeeded",JSON.stringify(assigned));
      const tree=execFileSync("git",["--git-dir",git,"mktree"],{input:""}).toString().trim();
      const prompt=JSON.stringify({workOrderId:order.id,workspaceTree:tree,reviewInput:asset,criteria:{...ref,draft:criteria},plan});
      yield* sql.unsafe(`INSERT INTO sobol_control_activations(id,branch,org,root,extent,request,caller,principal,policy,generation,revision,status)
        VALUES('a','main',?,'org','subtree','request','{}','installation-owner',1,0,1,'running')`,[root.id]);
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
      const png=Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAAEElEQVR4AQEFAPr/ANw8I/8FbgI7ljPmmgAAAABJRU5ErkJggg==","base64");
      const repair={assets:[{name:"repair.png",oid:blob(png),digest:"sha256:"+shaBytes(png),mediaType:"image/png"}]};
      const body={format:"sobol.verdict.v1",decision:verdict,binding:{workOrderId:order.id,generation:1,input:shaBytes(stage),criteria:shaBytes(canonical(criteria)),
        plan:plan.digest.slice(7),artifact:artifactRef.digest.slice(7)},evidence:{...witnesses,...(verdict==="repair"?{repair}:{}),observation:"The two client states agree."}};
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
      const recordArgs={...subject,reviewWorkOrderId:review,verdict:verdict==="repair"?"rejected":"accepted",signedEvidenceRef:{id:stored.eventId,digest:stored.receiptRef}};
      let claimed;
      if(criteriaSource==="direct"){
        claimed=yield* call("acceptance.record",recordArgs,true);
      }else{
        const finalizerWorker=identity==="different worker"?"foreign-reviewer":"reviewer";
        if(identity==="different worker")yield* put(finalizerWorker,"matryoshka","org");
        const finalizer=yield* put("finalize","order",finalizerWorker,{links:[{rel:"assigned",to:finalizerWorker},{rel:"parent-order",to:reviewKey}]});
        const finalScope={...scope,rootId:String(finalizer.id)};
        const sealed=canonical({format:"sobol.review-finalization.v1",args:recordArgs});
        const pinned={path:reviewFinalizationPath,oid:blob(sealed),digest:"sha256:"+shaBytes(sealed)};
        const imported={workOrderId:finalizer.id,reviewInputPath:reviewFinalizationPath,inputs:[pinned]};
        yield* sql.unsafe("INSERT INTO sobol_control_input_imports VALUES('ordinary-same-name','old-digest',?)",[JSON.stringify(imported)]);
        assert.equal(yield* execute(sql,designatedFinalizer(String(finalizer.id),JSON.stringify({reviewInput:pinned}))),false);
        yield* sql.unsafe("INSERT INTO sobol_control_input_imports VALUES('finalizer-import','digest',?)",
          [JSON.stringify({...imported,purpose:"review-finalization"})]);
        yield* org({op:"delegation.fund",branch,order:"finalize",expected:yield* at(),request:"fund-finalizer",units:4,actions:[]});
        yield* sql.unsafe("UPDATE sobol_control_branches SET generation=1 WHERE branch='main'");
        yield* sql.unsafe("ALTER TABLE orchestration_v2_projection_provider_threads ADD COLUMN provider_session_id TEXT");
        yield* sql.unsafe("INSERT INTO orchestration_v2_projection_threads VALUES ('fin-thread','fin-pt',NULL,NULL)");
        yield* sql.unsafe(`INSERT INTO orchestration_v2_projection_runs VALUES ('fin-run','fin-thread','running','{"activeAttemptId":"fin-attempt"}')`);
        yield* sql.unsafe("INSERT INTO orchestration_v2_projection_run_attempts VALUES ('fin-attempt','fin-run','fin-pt','fin-thread','running')");
        yield* sql.unsafe(`INSERT INTO orchestration_v2_projection_provider_threads VALUES ('fin-pt','fin-thread','active',NULL,
          '{"providerInstanceId":"opencode","nativeThreadRef":{"strength":"strong","nativeId":"fin-native"}}','fin-session')`);
        yield* sql.unsafe(`INSERT INTO sobol_control_activations(id,branch,org,root,extent,request,caller,principal,policy,generation,revision,status)
          VALUES('fin-a','main',?,'finalize','subtree','fin-request',?,'installation-owner',1,0,1,'running')`,[root.id,JSON.stringify(caller)]);
        yield* sql.unsafe(`INSERT INTO sobol_control_native_orders(thread,activation,order_id,order_key,project,model_id,workspace_key,tree_oid,instance,model,title,prompt,
          create_id,dispatch_id,message,run,attempt,provider_thread,provider_session,native_session,prepared,submitted,settled,credential_id,mcp_policy)
          VALUES('fin-thread','fin-a',?,'finalize','project','registered','fin-ws',?,'opencode','inert','finalize',?,'fin-create','fin-dispatch','fin-msg',
                 'fin-run','fin-attempt','fin-pt','fin-session','fin-native',1,1,0,'fin-credential',1)`,
          [finalizer.id,tree,JSON.stringify({reviewInput:pinned})]);
        const target={threadId:"fin-thread",providerInstanceId:"opencode",providerSessionId:"fin-session"};
        const grant=(permissions:string[])=>sql.withTransaction(execute(sql,provisionProgram("owner",{op:"control.grant",requestId:randomUUID(),scope:finalScope,expected:{policyRevision:1},target,permissions})));
        assert.ok(yield* Effect.isFailure(grant(["sobol:work:write"])));
        const provision=(yield* grant(["sobol:acceptance:record"])) as {policyRevision:number};
        const native={channel:"mcp" as const,threadId:"fin-thread",providerInstanceId:"opencode",registryCredentialId:"fin-credential"};
        const command=(args:unknown)=>Effect.gen(function*(){return {scope:finalScope,requestId:randomUUID(),expected:{
          policyRevision:provision.policyRevision,branchRevision:yield* at(),activationGeneration:1},args};});
        const record=(payload:unknown)=>officeRequest(sql,native,"acceptance.record",payload).pipe(Effect.map(v=>JSON.parse(JSON.stringify(v))));
        if(identity==="different worker"){
          assert.equal((yield* record(yield* command(recordArgs))).error.code,"FORBIDDEN");
          assert.equal((yield* sql<{n:number}>`SELECT COUNT(*) n FROM sobol_office_review_records`)[0]!.n,0);
          return;
        }
        const wrong=yield* record(yield* command({...recordArgs,signedEvidenceRef:{id:stored.eventId,digest:"sha256:"+"0".repeat(64)}}));
        assert.equal(wrong.error.code,"EVIDENCE_INVALID");
        const foreign=yield* record(yield* command({...recordArgs,producerWorkOrderId:finalizer.id}));
        assert.equal(foreign.error.code,"EVIDENCE_INVALID");
        yield* put("result","artifact","produce",{state:"produced",refs:[{kind:"artifact",oid:blob("changed bytes")}]});
        assert.equal((yield* record(yield* command(recordArgs))).error.code,"ARTIFACT_CHANGED");
        yield* put("result","artifact","produce",{state:"produced",refs:[{kind:"artifact",oid:resultOid}]});
        const payload=yield* command(recordArgs);
        claimed=yield* record(payload);
        assert.equal(claimed.status,"succeeded",JSON.stringify(claimed));
        assert.equal(claimed.audit.actorRef,"native:fin-thread");
        assert.deepEqual(yield* record(payload),claimed);
        assert.equal((yield* record(yield* command(recordArgs))).error.code,"EVIDENCE_INVALID");
      }
      assert.equal(claimed.status,"succeeded",JSON.stringify(claimed));
      const read=yield* call("acceptance.get",{acceptanceId:claimed.resultRef.id});
      assert.equal(read.data.decision.validForReadPoint,true);assert.equal(read.data.decision.reviewerIdentityRef,String(reviewerWorker.id));
      const next={workOrderId:order.id,basedOnPlanVersion:1,steps:[{id:"fix",text:"Fix the tally",verify:"Observe the repaired output"}]};
      const amended=yield* call("plan.set",next,true);
      if(verdict==="repair"){
        assert.equal(amended.status,"succeeded",JSON.stringify(amended));
        assert.equal((yield* call("plan.get",{workOrderId:order.id})).data.planVersion,2);
      }else{
        assert.equal(amended.error.code,"CRITERIA_CHANGED");
        const graph2=yield* execute(sql,historicalOrgGraph(branch));
        const transfer=yield* execute(sql,resolveAcceptedResult({owner:true,write:true,principal:"installation-owner",epoch:0},scope,graph2,
          {artifactRef,criteriaRef:ref,acceptanceRef:{id:claimed.resultRef.id,digest:claimed.resultRef.digest}}));
        assert.equal(transfer.itemKey,"result");assert.equal(transfer.decisionKey,"verified");
      }
      assert.equal((yield* sql<{n:number}>`SELECT COUNT(*) n FROM sobol_bindings`)[0]!.n,0);
      assert.ok(producerWorker.id);
    }).pipe(Effect.scoped,Effect.provide(NodeSqlite.layer({filename:join(dir,"test.sqlite")}))));
  }finally{
    for(const [i,key] of ["SOBOL_ORG_GIT_DIR","SOBOL_VERIFIER_PUBLIC_KEY"].entries()){if(environment[i]===undefined)delete process.env[key];else process.env[key]=environment[i];}
    rmSync(dir,{recursive:true,force:true});
  }
});
