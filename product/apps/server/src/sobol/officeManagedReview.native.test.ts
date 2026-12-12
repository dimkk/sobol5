import assert from "node:assert/strict";
import {test} from "node:test";
import {execFileSync} from "node:child_process";
import {generateKeyPairSync,randomUUID,sign} from "node:crypto";
import {cpSync,mkdirSync,mkdtempSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import * as Effect from "effect/Effect";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import {setup} from "./admissionTestFixture.ts";
import migration127 from "../persistence/Migrations/127_SobolReview.ts";
import migration128 from "../persistence/Migrations/128_SobolDelegation.ts";
import {orgSchema} from "./orgSchema.ts";
import {officeSchema} from "./officeSchema.ts";
import {officeRead} from "./officeRead.ts";
import {nativeHistorySchema,publishNative} from "./officeNativeHistory.ts";
import { admitNativePhysical, issuePhysicalGrant } from "./officePhysicalAdmission.ts";
import { officeKeeperContinuationSchema } from "./officeKeeperContinuationSchema.ts";
import {officeUsageSchema} from "./officeUsageSchema.ts";
import { officePhysicalPriceSchema } from "./officePhysicalPriceSchema.ts";
import { officePhysicalSchema } from "./officePhysicalSchema.ts";
import migration150 from "../persistence/Migrations/150_SobolManagedReview.ts";
import {managedReviewSchema,officeAcceptanceSchema} from "./officeAcceptanceSchema.ts";
import {artifactView,readDecision,resolveArtifactResource,resolveAcceptedResult} from "./officeAcceptance.ts";
import {officeSignals} from "./officeFeedback.ts";
import {observeNativeOrder} from "./officeOrderHistory.ts";
import {orderEvidence,officeReviewState} from "./officeAcceptance.ts";
import {officeReviewerContext} from "./officeManagedReview.ts";
import {officeProgram} from "./officeProgram.ts";
import {officeBudgetSchema} from "./officeBudgetSchema.ts";
import {chargeOfficeAttempt,openOfficeBudget} from "./officeBudget.ts";
import {officeDelegationSchema} from "./officeDelegationSchema.ts";
import {delegationProgram} from "./delegation.ts";
import {nativeSelectionId} from "./nativeModelSelection.ts";
import {officeRepairEvidence} from "./officeRepairEvidence.ts";
import {readActivation,releasePreparedActivation} from "./officeActivation.ts";
import {admitOfficeNativeTurn,nativeOfficeActor,nativeOfficePhysicalActor} from "./officeNativeAdmission.ts";
import {officePlanAt} from "./officePlans.ts";
import {rows,type Scope} from "./officeAuthority.ts";
import {historicalOrgGraph,instanceId,parseInstanceId} from "./orgTime.ts";
import {execute,organizationCommand} from "./orgRuntime.ts";
import {officeRequest} from "./officeRuntime.ts";
import {provisionProgram} from "./officeProvision.ts";
import {designatedFinalizer,reviewFinalizationPath} from "./officeReviewFinalizer.ts";
import {submitReview} from "./review.ts";
import {submitReattestation} from "./reviewReattest.ts";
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
        const [policy]=yield* sql<{policy:number}>`SELECT policy FROM sobol_control_authority WHERE singleton=1`;
        return JSON.parse(JSON.stringify(yield* officeRequest(sql,caller,op,write?{requestId:randomUUID(),scope,expected:{policyRevision:policy!.policy,branchRevision:yield* at(),activationGeneration:gen},args}:
          {scope,readPoint:{mode:"live"},args})));
      });
      const keeperCase=criteriaSource==="inherited"&&identity==="reviewer";
      const model={instanceId:"opencode",model:"inert"},modelId=nativeSelectionId(model);
      if(keeperCase){
        yield* put("product","organization","org");
        yield* put("keeper","matryoshka","product",{text:JSON.stringify({officeV1:{role:"guardian"}})});
        yield* put("product","organization","org",{links:[{rel:"guardian",to:"keeper"}],text:JSON.stringify({officeV1:{module:true}})});
        for(const statement of [...officeDelegationSchema,...officeBudgetSchema,...officePhysicalSchema,...officePhysicalPriceSchema,...officeKeeperContinuationSchema,...officeUsageSchema])yield* sql.unsafe(statement);
      }
      const producerWorker=yield* put("worker","matryoshka",keeperCase?"product":"org"),reviewerWorker=yield* put("reviewer","matryoshka","org");
      const keeperOrder=yield* put("keeper-work","order",keeperCase?"keeper":"org");
      const parent=criteriaSource==="direct"?"produce":"keeper-work";
      const order=yield* put("produce","order","worker",{links:[{rel:"assigned",to:"worker"},{rel:"parent-order",to:"keeper-work"}]});
      if(keeperCase){
        yield* org({op:"delegation.fund",branch,order:"keeper-work",expected:yield* at(),request:"keeper-fund",units:20,actions:[]});
        const module=(yield* execute(sql,historicalOrgGraph(branch))).nodes.get("product")!;
        yield* execute(sql,delegationProgram({op:"delegation.allocate",branch,expected:yield* at(),request:"keeper-allocation",
          parent:"keeper-work",order:"produce",units:12,actions:[]},module.origin!));
        yield* sql.unsafe("INSERT INTO sobol_control_delegate_bounds VALUES(?,?,?,?,?)",
          [order.id,keeperOrder.id,JSON.stringify({...scope,rootId:producerWorker.id}),'["produce"]',"budget"]);
      }
      const stub=yield* put("criteria","criteria",parent);
      const ref={id:String(stub.id),revision:1,digest:"sha256:"+shaBytes(canonical(criteria))};
      yield* put("criteria","criteria",parent,{text:JSON.stringify({officeV1:{draft:criteria,criteriaRef:ref}})});
      yield* put("produce","order","worker",{links:[{rel:"assigned",to:"worker"},{rel:"parent-order",to:"keeper-work"}],
        text:JSON.stringify({officeV1:{title:"Produce",description:"Build the real frozen result",criteriaRef:ref,parentWorkOrderId:keeperOrder.id}})});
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
      if(keeperCase)yield* sql.unsafe("UPDATE sobol_control_native_orders SET model_id=? WHERE thread='thread'",[modelId]);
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
        const raceRoot=process.env.SOBOL_H2_REVIEW_RACE_FIXTURES;
        if(raceRoot){
          // Take a SQLite snapshot before the first valid publication. Independent
          // workers reopen it with the same public Git evidence and native actors.
          const into=join(raceRoot,verdict);
          mkdirSync(into,{mode:0o700});
          yield* sql.unsafe("VACUUM INTO ?",[join(into,"state.sqlite")]);
          cpSync(git,join(into,"objects.git"),{recursive:true});
          cpSync(pem,join(into,"trust.pem"));
          writeFileSync(join(into,"input.json"),JSON.stringify({caller:native,ownerScope:scope,command:payload,
            original:stored.eventId,reviewerIdentity:reviewerWorker.id,signature:signed.signature,signedBody:body}));
        }
        claimed=yield* record(payload);
        assert.equal(claimed.status,"succeeded",JSON.stringify(claimed));
        assert.equal(claimed.audit.actorRef,"native:fin-thread");
        assert.deepEqual(yield* record(payload),claimed);
        assert.equal((yield* record(yield* command(recordArgs))).error.code,"EVIDENCE_INVALID");
      }
      assert.equal(claimed.status,"succeeded",JSON.stringify(claimed));
      const entity=yield* call("entity.get",{entityId:claimed.resultRef.id});
      assert.deepEqual(entity.data.entity.stateEvidenceRef,{id:claimed.resultRef.id,digest:claimed.resultRef.digest});
      const read=yield* call("acceptance.get",{acceptanceId:claimed.resultRef.id});
      assert.equal(read.data.decision.validForReadPoint,true);assert.equal(read.data.decision.reviewerIdentityRef,String(reviewerWorker.id));
      const checked=yield* execute(sql,officeReviewState(yield* execute(sql,historicalOrgGraph(branch)),0));
      assert.equal(checked.accepted.has("produce"),verdict==="accepted");
      if(verdict==="accepted")assert.equal(checked.accepted.get("produce")!.oid,resultOid);
      if(criteriaSource==="direct"){
        // A retry can seal the identical output under a different T3 thread.
        // Its current projection cannot inherit the original review.
        yield* sql.unsafe("SAVEPOINT accepted_retry");
        const reviewedGraph=yield* execute(sql,historicalOrgGraph(branch));
        const projection=(cut:number)=>execute(sql,orderEvidence(reviewedGraph,scope,reviewedGraph.nodes.get("produce")!,
          new Set(reviewedGraph.nodes.keys()),cut));
        yield* execute(sql,observeNativeOrder("thread","completed"));
        const [recorded]=yield* sql<{seq:number}>`SELECT MAX(seq) AS seq FROM sobol_control_native_observations`;
        assert.equal((yield* projection(recorded!.seq)).acceptanceState,"independently_accepted");
        yield* sql.unsafe(`INSERT INTO sobol_control_activations(id,branch,org,root,extent,request,caller,principal,policy,generation,revision,status)
          VALUES('retry','main',?,'org','subtree','request2','{}','installation-owner',1,1,1,'running')`,[root.id]);
        yield* sql.unsafe(`INSERT INTO sobol_control_native_orders(thread,activation,order_id,order_key,project,model_id,workspace_key,tree_oid,sealed_tree,instance,model,title,prompt,
          create_id,dispatch_id,message,run,attempt,provider_thread,provider_session,native_session,prepared,submitted,settled)
          VALUES('retry','retry',?,'produce','project','registered','ws',?,?,'opencode','inert','work',?,
          'retry-create','retry-dispatch','retry-message','retry-run','retry-attempt','retry-pt','retry-ps','retry-session',1,1,1)`,
          [order.id,tree,tree,prompt]);
        yield* sql.unsafe("INSERT INTO sobol_control_native_results VALUES('retry','result','results/app.mjs',?)",[resultOid]);
        yield* execute(sql,observeNativeOrder("retry","completed"));
        assert.equal((yield* projection(recorded!.seq)).acceptanceState,"independently_accepted");
        assert.equal((yield* projection(recorded!.seq+1)).acceptanceState,"none");
        assert.equal((yield* execute(sql,officeReviewState(reviewedGraph,recorded!.seq+1))).accepted.has("produce"),false);
        yield* sql.unsafe("ROLLBACK TO accepted_retry");
        yield* sql.unsafe("RELEASE accepted_retry");
      }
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
      const exportedMarkerKey=parseInstanceId(claimed.resultRef.id)!.key;
      const exportAccepted = () => Effect.gen(function*(){
        const checkpoint=yield* org({op:"checkpoint",branch,request:"export-point",expected:yield* at(),root:null,scope:"subtree"});
        const snapshot=yield* org({op:"export",checkpoint:checkpoint.checkpoint});
        return {snapshot,checkpoint:String(checkpoint.checkpoint),command:cmd,source:signed,
          sourceDecisionOrigin:instanceId(graph.namespace,cmd.key),markerKey:exportedMarkerKey};
      });
      if(keeperCase){
        const child={...scope,rootId:String(order.id),extent:"self" as const};
        const controller=yield* put("return-keeper","order","keeper",{links:[{rel:"assigned",to:"keeper"},{rel:"parent-order",to:"keeper-work"}]});
        const own={...scope,rootId:String(controller.id)};
        yield* org({op:"delegation.fund",branch,order:"return-keeper",expected:yield* at(),request:"fund-return",units:4,actions:[]});
        const cas=()=>Effect.gen(function*(){
          const [state]=yield* sql<{generation:number;policy:number}>`SELECT b.generation,a.policy FROM sobol_control_branches b CROSS JOIN sobol_control_authority a WHERE b.branch='main'`;
          return {branchRevision:yield* at(),activationGeneration:state!.generation,policyRevision:state!.policy};});
        const expected=yield* cas();
        yield* execute(sql,openOfficeBudget("owner",{op:"control.fund",scope,requestId:randomUUID(),expected,
          authorizationRef:{id:"test-money",digest:"sha256:"+"9".repeat(64)},amount:{money:{currency:"XTS",minorUnits:5000},tokens:5000,wallTimeMs:null},
          tariff:{inputTokenMinorUnits:1,outputTokenMinorUnits:1}}));
        const pause=yield* officeRequest(sql,caller,"scope.pause",{scope:child,expected:yield* cas(),requestId:randomUUID(),args:{reason:"return signed work"}});
        assert.equal((pause as {status:string}).status,"succeeded");
        // The fixed-ID native projection below represents an installed Office-managed branch.
        yield* sql`INSERT INTO sobol_control_managed(branch) VALUES(${branch})`;
        const now=yield* cas(),k="keep";
        yield* sql.unsafe("INSERT INTO orchestration_v2_projection_threads VALUES ('keep','keep-pt',NULL,NULL)");
        yield* sql.unsafe(`INSERT INTO orchestration_v2_projection_runs VALUES ('keep-r','keep','running','{"activeAttemptId":"keep-x"}')`);
        yield* sql.unsafe("INSERT INTO orchestration_v2_projection_run_attempts VALUES ('keep-x','keep-r','keep-pt','keep','running')");
        yield* sql.unsafe(`INSERT INTO orchestration_v2_projection_provider_threads VALUES ('keep-pt','keep','active',NULL,
          '{"providerInstanceId":"opencode","nativeThreadRef":{"nativeId":"keep-native","strength":"strong"}}','keep-session')`);
        yield* sql.unsafe(`INSERT INTO sobol_control_activations(id,branch,org,root,extent,request,caller,principal,policy,generation,revision,status)
          VALUES('keep-a','main',?,'return-keeper','subtree','keep-request',?,'installation-owner',?,?,?,'running')`,
          [scope.organizationId,JSON.stringify(caller),now.policyRevision,now.activationGeneration-1,now.branchRevision]);
        yield* sql.unsafe(`INSERT INTO sobol_control_native_orders(thread,activation,order_id,order_key,project,model_id,workspace_key,instance,model,title,prompt,
          create_id,dispatch_id,message,run,attempt,provider_thread,provider_session,native_session,prepared,submitted,settled,credential_id,mcp_policy)
          VALUES('keep','keep-a',?,'return-keeper','project',?,'keep-ws','opencode','inert','keeper','{}','keep-c','keep-d','keep-msg',
            'keep-r','keep-x','keep-pt','keep-session','keep-native',1,1,0,'keep-credential',?)`,[controller.id,modelId,now.policyRevision]);
        const physical = yield* execute(sql,issuePhysicalGrant(k,"keep-x"));
        const native={channel:"mcp" as const,threadId:k,providerInstanceId:"opencode",registryCredentialId:"keep-credential"};
        const target={threadId:k,providerInstanceId:"opencode",providerSessionId:"keep-session"};
        const grant=(permissions:string[])=>Effect.gen(function*(){
          yield* execute(sql,provisionProgram("owner",{op:"control.grant",requestId:randomUUID(),scope:own,target,
            expected:{policyRevision:(yield* cas()).policyRevision},permissions},new Set([modelId])));});
        const catalog=new Map([[modelId,model]]),attempt=()=>Effect.gen(function*(){
          return yield* sql.withTransaction(execute(sql,officeProgram(native,"scope.resume",{scope:child,expected:yield* cas(),requestId:randomUUID(),
            args:{reason:"Resume with the signed return and unchanged allowance"}},catalog,new Set(),"/workspace",{
              repair:officeRepairEvidence,plan:officePlanAt})));});
        yield* sql.unsafe("CREATE TABLE projection_projects(project_id TEXT,workspace_root TEXT,default_model_selection_json TEXT,archived_at TEXT,deleted_at TEXT)");
        yield* sql.unsafe("INSERT INTO projection_projects VALUES('project','/workspace',?,NULL,NULL)",[JSON.stringify(model)]);
        yield* grant(["sobol:control"]);
        assert.ok(yield* Effect.isFailure(attempt()),"control without the prior registered model must fail");
        yield* grant(["sobol:model:select:"+modelId]);
        const granted=yield* cas();
        assert.ok(yield* Effect.isFailure(officeRequest(sql,native,"scope.pause",{scope:child,expected:granted,requestId:randomUUID(),args:{reason:"cannot pause a sibling"}})));
        if(verdict==="accepted"){
          assert.ok(yield* Effect.isFailure(attempt()),"the genuine signed acceptance cannot authorize a repair continuation");
          return yield* exportAccepted();
        }
        const before=yield* org({op:"delegation.inspect",branch,order:"produce"});
        const resumed=(yield* attempt()) as {status:string;operationId:string};
        assert.equal(resumed.status,"accepted",JSON.stringify(resumed));
        const [j]=yield* sql<{thread:string;message:string;repair_marker:string}>`SELECT thread,message,repair_marker FROM sobol_control_native_orders WHERE activation=${resumed.operationId}`;
        assert.equal(j!.repair_marker,claimed.resultRef.id);
        const queuedGraph=yield* execute(sql,historicalOrgGraph(branch));
        const signals=yield* execute(sql,officeSignals(queuedGraph,0,[],[],"ACTIVE"));
        const correction=signals.find(item=>item.kind==="repair"&&item.workOrderId===order.id);
        assert.ok(correction&&["queued","held"].includes(correction.status));
        yield* sql.unsafe("UPDATE sobol_control_native_orders SET prepared=1 WHERE thread=?",[j!.thread]);
        const packet={kind:"office.model.reserve",rootSession:"keep-native",sessionID:"keep-native",model:"inert",
          logicalID:randomUUID(), attemptID:randomUUID(),requestKind:"primary",maxInputTokens:20,maxOutputTokens:8,
          maxWallMs:1000,bodyDigest:"c".repeat(64),turnAttempt:"keep-x",endpoint:"http://127.0.0.1:4387/v1/chat/completions"};
        const submit=(fields:Record<string,unknown>)=>admitNativePhysical(sql,"Bearer "+physical.bearer,{...packet,...fields});
        const sideband={completedOfficeOperations:[resumed.operationId]};
        // The guardian can receive its own result before the outbox releases the child.
        const inspect=()=>execute(sql,readActivation(resumed.operationId,catalog,officeRepairEvidence));
        const release=()=>execute(sql,releasePreparedActivation(resumed.operationId,catalog,officeRepairEvidence));
        const turn={mcpCredentialId:"new",mcpFingerprint:"5".repeat(64),t3ProviderSessionId:"new-provider",nativeMessageId:j!.message,threadId:j!.thread,
          runId:"new-run",attemptId:"new-attempt",providerThreadId:"new-provider-thread",providerInstanceId:"opencode",model:"inert",driver:"opencode",sessionID:"new-session",physicalAdmissionSupported:true,catalogSelectionAvailable:true};
        const exerciseChild=Effect.fn(function*(){
          yield* sql.unsafe("INSERT INTO orchestration_v2_projection_threads VALUES(?,?,NULL,NULL)",[turn.threadId,turn.providerThreadId]);
          yield* sql.unsafe("INSERT INTO orchestration_v2_projection_runs VALUES(?,?,'running',?)",
            [turn.runId,turn.threadId,JSON.stringify({activeAttemptId:turn.attemptId})]);
          yield* sql.unsafe("INSERT INTO orchestration_v2_projection_run_attempts VALUES(?,?,?,?,'running')",
            [turn.attemptId,turn.runId,turn.providerThreadId,turn.threadId]);
          yield* sql.unsafe("INSERT INTO orchestration_v2_projection_provider_threads VALUES(?,?,'active',NULL,?,?)",
            [turn.providerThreadId,turn.threadId,JSON.stringify({providerInstanceId:turn.providerInstanceId,
              nativeThreadRef:{nativeId:turn.sessionID,strength:"strong"}}),turn.t3ProviderSessionId]);
          assert.equal(yield* execute(sql,admitOfficeNativeTurn(turn,officeRepairEvidence)),true);
          const actor=()=>execute(sql,nativeOfficeActor(turn.threadId,turn.providerInstanceId,turn.mcpCredentialId));
          assert.equal((yield* actor())?.workOrder,order.id);
          const childGrant=yield* execute(sql,issuePhysicalGrant(turn.threadId,turn.attemptId));
          const reserve=()=>admitNativePhysical(sql,"Bearer "+childGrant.bearer,{...packet,
            rootSession:turn.sessionID,sessionID:turn.sessionID,turnAttempt:turn.attemptId,attemptID:randomUUID(),logicalID:randomUUID()});
          assert.equal((yield* reserve()).allowed,true,"the native child must be able to reserve its first primary request");
          // A sibling's later pause and resume leave this order runnable and its epoch unchanged.
          // Its original grant must still remember the intervening owner fence.
          for(const op of ["pause","resume"]){
            yield* org({op,branch,root:"reviewer",scope:"self",expected:yield* at(),request:randomUUID()});
            assert.equal(yield* actor(),undefined);
            assert.equal((yield* reserve()).allowed,false);
          }
        });
        const rejected=Effect.fn(function*(code:string){
          const failure=yield* Effect.flip(release());
          assert.equal((failure as {cause?:{code?:string}}).cause?.code,code);
        });
        yield* sql.withTransaction(Effect.gen(function*(){
          yield* sql.unsafe("SAVEPOINT before_keeper_delivery");
          assert.equal((yield* submit({completedOfficeOperations:[randomUUID()]})).allowed,false);
          assert.equal((yield* submit({...sideband,sessionID:"another-session"})).allowed,false);
          assert.equal((yield* submit(sideband)).allowed,true);
          assert.equal((yield* submit({...sideband,attemptID:randomUUID()})).allowed,false);
          assert.ok(yield* inspect(),"the authenticated delivery reservation can precede child preparation");
          yield* sql.unsafe("SAVEPOINT with_keeper_reservation");
          yield* put("foreign-write","knowledge","org",{text:"A concurrent owner decision"});
          yield* rejected("GENERATION_CHANGED");
          yield* sql.unsafe("ROLLBACK TO with_keeper_reservation");
          yield* execute(sql,chargeOfficeAttempt(String(controller.id),randomUUID(),"reserve",0,0,
            {inputTokens:4,outputTokens:4,wallTimeMs:1000},modelId));
          yield* rejected("GENERATION_CHANGED");
          yield* sql.unsafe("ROLLBACK TO with_keeper_reservation");
          yield* release();
          yield* exerciseChild();
          yield* sql.unsafe("ROLLBACK TO with_keeper_reservation");
          yield* sql.unsafe("RELEASE with_keeper_reservation");
          assert.equal((yield* submit({...sideband,kind:"office.model.settle",inputTokens:8,outputTokens:3})).allowed,true);
          assert.ok(yield* inspect(),"both exact ledger revisions may precede release");
          yield* sql.unsafe("SAVEPOINT with_keeper_settlement");
          yield* sql`UPDATE orchestration_v2_projection_run_attempts SET status='completed' WHERE attempt_id='keep-x'`;
          yield* rejected("BINDING_STALE");
          yield* sql.unsafe("ROLLBACK TO with_keeper_settlement");
          yield* grant(["sobol:read"]);
          yield* rejected("POLICY_CHANGED");
          yield* sql.unsafe("ROLLBACK TO with_keeper_settlement");
          const interrupt=yield* officeRequest(sql,caller,"scope.pause",{scope,expected:yield* cas(),requestId:randomUUID(),args:{reason:"The owner stopped this branch"}});
          assert.equal((interrupt as {status:string}).status,"succeeded");
          assert.equal(yield* inspect(),null);
          assert.equal((yield* sql`SELECT status FROM sobol_control_activations WHERE id=${resumed.operationId}`)[0]!.status,"cancelled");
          yield* sql.unsafe("ROLLBACK TO with_keeper_settlement");
          yield* sql`UPDATE sobol_control_native_orders SET tree_oid=${"b".repeat(40)} WHERE thread=${j!.thread}`;
          yield* rejected("EVIDENCE_INVALID");
          yield* sql.unsafe("ROLLBACK TO with_keeper_settlement");
          yield* release();
          assert.equal((yield* sql`SELECT status FROM sobol_control_activations WHERE id=${resumed.operationId}`)[0]!.status,"ready");
          yield* exerciseChild();
          yield* sql.unsafe("ROLLBACK TO before_keeper_delivery");
          yield* sql.unsafe("RELEASE before_keeper_delivery");
        }));
        // The opposite outbox order must authorize the same delivery only once as well.
        yield* execute(sql,releasePreparedActivation(resumed.operationId,catalog,officeRepairEvidence));
        assert.equal(yield* execute(sql,nativeOfficeActor(k,"opencode","keep-credential")),undefined);
        assert.equal(yield* execute(sql,nativeOfficeActor(k,"opencode","keep-credential",false,"another-activation")),undefined);
        assert.equal((yield* execute(sql,nativeOfficeActor(k,"opencode","keep-credential",false,resumed.operationId)))?.workOrder,controller.id);
        const observation=yield* execute(sql,nativeOfficePhysicalActor(k,"opencode","keep-credential"));
        assert.equal(observation?.continuationID,resumed.operationId);
        assert.equal(observation?.workOrder,controller.id);
        assert.equal(yield* execute(sql,nativeOfficePhysicalActor(k,"opencode","foreign-credential")),undefined);
        for (const wrong of [{},{completedOfficeOperations:[randomUUID()]},{...sideband,sessionID:"other-session"},
          {...sideband,requestKind:"compaction"},{...sideband,maxInputTokens:6000}]) assert.equal((yield* submit(wrong)).allowed,false);
        assert.equal((yield* sql`SELECT 1 FROM sobol_control_keeper_continuations`).length,0);
        assert.equal((yield* submit(sideband)).allowed,true);
        assert.equal((yield* submit({...sideband,attemptID:randomUUID()})).allowed,false);
        assert.equal((yield* submit({...sideband,kind:"office.model.settle",inputTokens:8,outputTokens:3})).allowed,true);
        assert.equal((yield* submit({...sideband,kind:"office.model.settle",inputTokens:8,outputTokens:3})).allowed,true);
        assert.equal((yield* sql`SELECT 1 FROM sobol_control_charges WHERE attempt=${packet.attemptID} AND settlement IS NOT NULL`).length,1);
        assert.ok(yield* Effect.isFailure(sql`UPDATE sobol_control_keeper_continuations SET attempt=attempt WHERE operation=${resumed.operationId}`));
        assert.deepEqual((yield* sql`SELECT operation,attempt FROM sobol_control_keeper_continuations`).map(row=>({...row})),
          [{operation:resumed.operationId,attempt:packet.attemptID}]);

        assert.equal(yield* execute(sql,admitOfficeNativeTurn(turn,officeRepairEvidence)),true);
        const after=yield* org({op:"delegation.inspect",branch,order:"produce"});
        assert.equal(before.units,12);assert.equal(after.units,before.units);assert.equal(after.parentOrderId,before.parentOrderId);

      }
      assert.equal((yield* sql<{n:number}>`SELECT COUNT(*) n FROM sobol_bindings`)[0]!.n,0);
      assert.ok(producerWorker.id);
      if(verdict==="accepted")return yield* exportAccepted();
    }).pipe(Effect.scoped,Effect.provide(NodeSqlite.layer({filename:join(dir,"test.sqlite")}))));
    if (!transferPacket) return;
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
      for(const stmt of [...orgSchema,...officeSchema,...nativeHistorySchema,...officeAcceptanceSchema])yield* sql.unsafe(stmt);
      yield* organizationCommand(sql,{op:"restore",request:"receive",branch,snapshot});
      const g=yield* execute(sql,historicalOrgGraph(branch)),scope:Scope={organizationId:instanceId(g.namespace,"org"),branchId:branch,rootId:null,extent:"subtree"};
      const marker=g.nodes.get(markerKey)!;
      yield* sql.unsafe("INSERT INTO sobol_control_branches(branch,org,name,creator) VALUES(?,?,?,?)",[branch,scope.organizationId,"Restored","installation-owner"]);
      // This test models state.restore's already verified immutable lineage. The clean installer test drives the full receiver.
      yield* sql.unsafe("CREATE TABLE sobol_control_restores(branch TEXT PRIMARY KEY,source_branch TEXT,source_namespace TEXT,native_digest TEXT,manifest_digest TEXT)");
      yield* sql.unsafe("INSERT INTO sobol_control_restores VALUES(?,?,?,?,?)",[branch,"main",String(snapshot.sourceId),checkpoint,manifestDigest]);
      yield* execute(sql,publishNative(branch));
      const [oldCut]=yield* sql<{seq:number;rev:number}>`SELECT seq,rev FROM sobol_control_commits WHERE branch='receiver' ORDER BY seq DESC LIMIT 1`;
      assert.ok(oldCut);
      const actor={owner:true,write:true,principal:"installation-owner",epoch:0};
      const meta={org:scope.organizationId,creator:actor.principal};
      const artifactRef={id:instanceId(g.namespace,submitted.result),digest:"sha256:"+source.body.binding.artifact};
      const publicRead=(op:"acceptance.get"|"artifact.get",cut:number)=>execute(sql,officeRead(actor,op,
        {scope,readPoint:{mode:"at",branchId:branch,commitSeq:cut},args:op==="acceptance.get"?{acceptanceId:instanceId(g.namespace,markerKey)}:{artifactRef}},
        meta,g,1));
      assert.ok(yield* Effect.isFailure(publicRead("acceptance.get",oldCut.seq)));
      const before=yield* publicRead("artifact.get",oldCut.seq);
      const cmd={...submitted,op:"review.reattest",branch,expected:g.at,request:"b-review",checkpoint,sourceReceiptOid:submitted.receiptOid,receiptOid:signAtReceiver(attestation)};
      assert.ok(yield* Effect.isFailure(execute(sql,readDecision(g,scope,marker))),"donor attestation is not receiver approval");
      assert.ok(yield* Effect.isFailure(submitReattestation(sql,{...cmd,receiptOid:signAtReceiver(attestation,keys)},receiverGit,receiverPem)));
      for(const wrong of [{receiverBranch:"other"},{sourceReceiptDigest:"sha256:"+"0".repeat(64)},{manifestDigest:"sha256:"+"1".repeat(64)},{sourceDecisionOrigin:"unrelated"}]){
        assert.ok(yield* Effect.isFailure(submitReattestation(sql,{...cmd,receiptOid:signAtReceiver({...attestation,...wrong})},receiverGit,receiverPem)),"inconsistent receiver binding");
      }
      yield* sql.unsafe("CREATE TEMP TRIGGER fail_review_publication BEFORE INSERT ON sobol_control_commits WHEN NEW.request GLOB 'sobol.reattest:*' BEGIN SELECT RAISE(ABORT,'simulated publication interruption'); END");
      assert.ok(yield* Effect.isFailure(submitReattestation(sql,cmd,receiverGit,receiverPem)));
      assert.equal((yield* sql`SELECT 1 FROM sobol_org_receipts WHERE request GLOB 'sobol.reattest:*'`).length,0);
      assert.equal((yield* sql`SELECT 1 FROM sobol_org_approvals`).length,0);
      yield* sql.unsafe("DROP TRIGGER fail_review_publication");
      const ack=yield* submitReattestation(sql,cmd,receiverGit,receiverPem);
      assert.equal(ack.result,"verified");assert.deepEqual(yield* submitReattestation(sql,cmd,receiverGit,receiverPem),ack);
      const cut=Number(ack.commitSeq);
      const [published]=yield* sql<{seq:number;rev:number}>`SELECT seq,rev FROM sobol_control_commits WHERE request GLOB 'sobol.reattest:*'`;
      assert.equal(published?.seq,cut);assert.equal(published?.rev,oldCut.rev);assert.ok(cut>oldCut.seq);
      const [count]=yield* sql<{n:number}>`SELECT COUNT(*) AS n FROM sobol_control_commits WHERE request GLOB 'sobol.reattest:*'`;
      assert.equal(count!.n,1);
      assert.ok(yield* Effect.isFailure(publicRead("acceptance.get",oldCut.seq)));
      const reread=(yield* publicRead("artifact.get",oldCut.seq)) as {data:unknown;readPoint:unknown};
      assert.deepEqual(reread.data,(before as {data:unknown}).data);
      assert.deepEqual(reread.readPoint,(before as {readPoint:unknown}).readPoint);
      yield* publicRead("acceptance.get",cut);
      const projection=yield* execute(sql,readDecision(g,scope,marker,cut));
      assert.equal(projection.data.id,instanceId(g.namespace,markerKey));assert.equal(projection.data.validForReadPoint,true);
      assert.equal(projection.data.artifactRef.digest,"sha256:"+source.body.binding.artifact);
      const visible=new Set(g.nodes.keys());
      const inspected=yield* execute(sql,artifactView(g,scope,{artifactRef:projection.data.artifactRef},visible,cut));
      assert.deepEqual(inspected.artifact.acceptanceIds,[projection.data.id]);
      const transferRefs={artifactRef:projection.data.artifactRef,criteriaRef:projection.data.criteriaRef,acceptanceRef:{id:projection.data.id,digest:"sha256:"+shaBytes(canonical(marker))}};
      assert.ok(yield* Effect.isFailure(execute(sql,resolveAcceptedResult(actor,scope,g,transferRefs,oldCut.seq))));
      const validated=yield* execute(sql,resolveAcceptedResult(actor,scope,g,transferRefs,cut));
      assert.equal(validated.decisionKey,submitted.key);
      assert.ok(yield* Effect.isFailure(execute(sql,readDecision(g,{...scope,extent:"self",rootId:projection.data.id},marker,cut))),"receiver approval still requires scope");
      const point=yield* organizationCommand(sql,{op:"checkpoint",branch,request:"receiver-point",expected:g.at,root:null,scope:"subtree"});
      yield* organizationCommand(sql,{op:"fork",branch:"receiver-fork",request:"receiver-fork-request",checkpoint:point.checkpoint});
      const fork=yield* execute(sql,historicalOrgGraph("receiver-fork"));
      assert.ok(yield* Effect.isFailure(execute(sql,readDecision(fork,{...scope,branchId:fork.branch},fork.nodes.get(markerKey)!,cut))),"receiving trust is branch-local");
      assert.equal((yield* sql`SELECT 1 FROM sobol_office_review_records`).length,0);
      assert.equal((yield* sql`SELECT 1 FROM sobol_bindings`).length,0);
    }).pipe(Effect.scoped,Effect.provide(NodeSqlite.layer({filename:join(dir,"receiver.sqlite")}))));
  }finally{
    for(const [i,key] of ["SOBOL_ORG_GIT_DIR","SOBOL_VERIFIER_PUBLIC_KEY"].entries()){if(environment[i]===undefined)delete process.env[key];else process.env[key]=environment[i];}
    rmSync(dir,{recursive:true,force:true});
  }
});
