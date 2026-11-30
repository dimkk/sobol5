import assert from "node:assert/strict";
import {createServer,connect} from "node:net";
import {writeSync} from "node:fs";
import {dispatchOfficeRpc} from "./officeIngress.ts";
import {invokeSobolTool} from "./officeMcp.ts";
import {McpInvocationContext} from "../mcp/McpInvocationContext.ts";
import {EnvironmentId} from "@t3tools/contracts";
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
import {officeBranchSchema} from "./officeBranchSchema.ts";
import type {Scope} from "./officeAuthority.ts";
import {organizationCommand} from "./orgRuntime.ts";
import {officeRequest} from "./officeRuntime.ts";
import {submitReview} from "./review.ts";
import {canonical,shaBytes} from "./reviewProof.ts";
import {canonicalPlan} from "./planFormat.ts";
import {handlePlan} from "./plan.ts";
import type {SobolOperation} from "@t3tools/contracts/sobol-office";


const seed=Number(process.argv[2]),count=Number(process.argv[3]);
const output=process.argv[4];
assert.ok([4387,8017,9001,4294967295].includes(seed) && count>0 && count<=32);
let state=seed>>>0;
function draw(){state^=state<<13;state^=state>>>17;state^=state<<5;return state>>>0;}
function shuffle<T>(items:T[]){for(let i=items.length-1;i>0;i--){const j=draw()%(i+1);[items[i],items[j]]=[items[j]!,items[i]!];}return items;}
const receipts:unknown[]=[];
const fixtureUrl = new URL("../../../../../platform/greenfield/qualification/handoff2/fixtures/generated-campaign.v1.json",import.meta.url);
const fixture=readFileSync(fixtureUrl);
const config=JSON.parse(fixture.toString()).generator;
assert.equal(config.algorithm,"xorshift32-v1");
assert.ok(config.seedSet.includes(seed) && count<=config.sequencesPerSeed);
const inputs={fixtureSha256:shaBytes(fixture),driverSha256:shaBytes(readFileSync(new URL(import.meta.url))),
  methods:Object.fromEntries(["officeRuntime","officeMcp","officeIngress","officeRead","officeCompare","orgTime","officeAcceptance","review"].map(module=>
    [module,shaBytes(readFileSync(new URL("./"+module+".ts",import.meta.url)))]))};
let counterexample:Record<string,unknown>={seed};
const json=(value:unknown)=>JSON.parse(JSON.stringify(value));
const marker=(name:string,phase:string)=>writeSync(2,"SOBOL_TRACE "+phase+" "+name+"\n");
const session={environmentId:EnvironmentId.make("local"),capabilities:new Set<never>(),issuedAt:1,requestNamespace:"audit",thread:undefined,client:{sessionId:"owner",label:"Reference-model receipt",access:"full-access" as const}};
const modelVerdict=(d:{trusted:boolean;self:boolean;descendant:boolean;run:boolean;exact:boolean})=>
  !d.trusted?"SIGNATURE_REFUSED":d.self?"SELF_ACCEPTANCE_FORBIDDEN":d.descendant?"LINEAGE_ACCEPTANCE_FORBIDDEN":!d.run||!d.exact?"EVIDENCE_INVALID":"succeeded";
async function positiveObserverControl(){
  marker("positive","begin");
  try{
    execFileSync(process.execPath,["-e","process.exit(0)"]);
    const expected="native-model-positive-control";
    let received="";
    const server=createServer(socket=>{
      socket.setEncoding("utf8");
      socket.on("data",chunk=>{received+=chunk;});
      socket.on("end",()=>socket.end());
    });
    await new Promise<void>((ok,reject)=>server.on("error",reject).listen(0,"127.0.0.1",ok));
    try{
      const addr=server.address();assert.ok(addr && typeof addr==="object");
      await new Promise<void>((ok,reject)=>{
        const client=connect(addr.port,"127.0.0.1",()=>client.end(expected));
        client.on("error",reject).on("close",()=>ok());
      });
      assert.equal(received,expected);
    }finally{await new Promise<void>(ok=>server.close(()=>ok()));}
  }finally{marker("positive","end");}
}
await positiveObserverControl();
for(let ordinal=0;ordinal<count;ordinal++){
  const dir=mkdtempSync(join(tmpdir(),"sobol-office-review-")),git=join(dir,"objects.git"),pem=join(dir,"key.pem");
  const keysA=generateKeyPairSync("ed25519"),keysB=generateKeyPairSync("ed25519");
  const keys=(ordinal%2===0)?keysA:keysB;
  execFileSync("git",["init","-q","--bare",git]);
  writeFileSync(pem,[keysA,keysB].map(k=>k.publicKey.export({type:"spki",format:"pem"})).join("\n"));
  const previous=[process.env.SOBOL_ORG_GIT_DIR,process.env.SOBOL_VERIFIER_PUBLIC_KEY,process.env.SOBOL_PLAN_PROFILE];
  process.env.SOBOL_ORG_GIT_DIR=git;process.env.SOBOL_VERIFIER_PUBLIC_KEY=pem;process.env.SOBOL_PLAN_PROFILE="1";
  const blob=(bytes:string|Buffer)=>execFileSync("git",["--git-dir",git,"hash-object","-w","--stdin"],{input:bytes}).toString().trim();
  const artifact="result "+seed+"/"+ordinal,criterion="pin exact bytes "+seed,input="owner brief "+ordinal;
  const artifactOid=blob(artifact),criteriaOid=blob(criterion),inputOid=blob(input);
  const foreign=generateKeyPairSync("ed25519");
  try{
    await Effect.runPromise(Effect.gen(function*(){
      const sql=yield* setup;
      for(const statement of [...orgSchema,...officeSchema,...nativeHistorySchema,...officeAcceptanceSchema,...officeBranchSchema])yield* sql.unsafe(statement);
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
      const attest=(key:string,witness:Record<string,unknown>,trusted=true)=>Effect.gen(function*(){
        const body={format:"sobol.verdict.v1",decision:"accepted",binding:{workOrderId:producerId,generation:1,input:shaBytes(input),criteria:shaBytes(criterion),plan,artifact:shaBytes(artifact)},
          evidence:{reviewer:witness,producer:{workOrderId:producerId,generation:1,threadId:"thread",runId:"run",attemptId:"attempt",nativeSessionId:"native"},observation:"Pinned bytes match the declared criterion "+key}};
        const receipt={body,signature:sign(null,Buffer.from(canonical(body)),(trusted?keys:foreign).privateKey).toString("base64")};
        const cmd={op:"review.submit",branch,request:key,expected:yield* at(),order:"producer",result:"result",criteria:"criteria",key,generation:1,expectedPlanRevision:1,artifactOid,criteriaOid,inputOid,receiptOid:blob(canonical(receipt))};
        const submitted=yield* submitReview(sql,cmd,git,pem);
        const [event]=yield* sql<{event_id:string}>`SELECT event_id FROM orchestration_events WHERE event_type='sobol.review.recorded' AND json_extract(payload_json,'$.record.command.key')=${key}`;
        return {id:event!.event_id,digest:submitted.receiptRef};
      });
      const witness={workOrderId:reviewerId,generation:1,runId:"runR",attemptId:"attemptR",threadId:"threadR",nativeSessionId:"nativeR"};
      const point=(seq:number)=>({mode:"at",branchId:branch,commitSeq:seq});
      const parity=(operation:SobolOperation,input:unknown,label:string)=>Effect.gen(function*(){
        marker(label,"begin");
        try{
          const actual=json(yield* officeRequest(sql,caller,operation,input));
          const rpc=json(yield* dispatchOfficeRpc(sql,"owner","query",{operation,input}));
          const mcp=yield* invokeSobolTool(sql,operation,false,input).pipe(Effect.provideService(McpInvocationContext,session));
          assert.deepEqual(rpc,actual,"Office "+operation+" "+label);
          assert.deepEqual(json(mcp.structuredContent),actual,"MCP "+operation+" "+label);
          assert.deepEqual(JSON.parse((mcp.content[0] as {text:string}).text),actual);
          return actual;
        }finally{marker(label,"end");}
      });
      const schedule=[];
      const valid={trusted:true,self:false,descendant:false,run:true,exact:true};
      const steps=shuffle([{...valid,self:true},{...valid,descendant:true},{...valid,run:false},{...valid,exact:false},{...valid,trusted:false}]);
      steps.push(valid);
      let final;
      for(const [index,d] of steps.entries()){
        counterexample={seed,ordinal,index,preconditions:d,completed:json(schedule)};
        const expected=modelVerdict(d), label="review-"+seed+"-"+ordinal+"-"+index;
        const signedAt=yield* at();
        if(d.descendant)yield* put("reviewer-agent","matryoshka","producer-agent");
        const signed=attest("proof"+index,{...witness,workOrderId:d.self?producerId:reviewerId,runId:d.run?"runR":"unrelated"},d.trusted);
        if(!d.trusted){
          assert.ok(yield* Effect.isFailure(signed),label+" invalid key accepted");
          assert.equal(yield* at(),signedAt,label+" invalid signature advanced graph");
          const emitted=yield* sql<{n:number}>`SELECT count(*) AS n FROM orchestration_events WHERE event_type='sobol.review.recorded' AND json_extract(payload_json,'$.record.command.key')=${"proof"+index}`;
          assert.equal(emitted[0]!.n,0);
          schedule.push({index,preconditions:d,expected,observed:"SIGNATURE_REFUSED",signedAt});continue;
        }
        const signedEvidenceRef=yield* signed;
        if(d.descendant)yield* put("reviewer-agent","matryoshka","org");
        const generation=Number((yield* sql<{generation:number}>`SELECT generation FROM sobol_control_branches WHERE branch='main'`)[0]!.generation);
        const rev=yield* at(), before=yield* call("organization.get",{});
        const args={...subject,reviewWorkOrderId:reviewerId,signedEvidenceRef:d.exact?signedEvidenceRef:{...signedEvidenceRef,digest:"sha256:"+"0".repeat(64)},verdict:"accepted"};
        const write={scope,args,requestId:randomUUID(),expected:{branchRevision:rev,policyRevision:1,activationGeneration:generation}};
        const origin=draw()%2?"office":"mcp";
        const send=()=>origin==="office"?dispatchOfficeRpc(sql,"owner","mutation",{operation:"acceptance.record",input:write}):invokeSobolTool(sql,"acceptance.record",true,write).pipe(Effect.provideService(McpInvocationContext,session),Effect.map(r=>r.structuredContent));
        const ack=json(yield* send()), actual=ack.error?.code??ack.status;
        assert.equal(actual,expected,label);
        assert.deepEqual(json(yield* send()),ack,"exact retry "+label);
        assert.ok(ack.commitSeq>before.readPoint.commitSeq);
        if(expected!=="succeeded")assert.equal(ack.branchRevision,rev,label+" rejected changed revision");
        const events=yield* parity("events.read",{scope,readPoint:point(ack.commitSeq),args:{afterCommitSeq:before.readPoint.commitSeq}},label);
        assert.equal(events.readPoint.commitSeq,ack.commitSeq);
        assert.equal(events.data.deliveredThroughCommitSeq,ack.commitSeq);
        const correlated=events.data.events.filter((event:{causationRequestId:string})=>event.causationRequestId===write.requestId);
        assert.equal(correlated.length,1);
        assert.equal(correlated[0].id,ack.operationId);assert.equal(correlated[0].branchRevision,ack.branchRevision);
        assert.equal(correlated[0].audit.channel,origin);
        schedule.push({index,preconditions:d,expected,observed:actual,requestId:write.requestId,signedEvidenceRef,rev,commitSeq:ack.commitSeq,origin,operationId:ack.operationId,point:events.readPoint,coverage:events.coverage});
        if(expected==="succeeded")final=ack;
      }
      assert.ok(final);
      const acceptanceId=final.resultRef.id;
      const pinned={scope,args:{acceptanceId},readPoint:point(final.commitSeq)};
      const original=yield* parity("acceptance.get",pinned,"pinned-initial-"+ordinal);
      assert.equal(original.data.decision.validForReadPoint,true);
      assert.equal(original.data.decision.independence,"verified");
      assert.equal(original.data.decision.reviewerIdentityRef,shaBytes("workerR"));
      assert.deepEqual(original.data.decision.artifactRef,artifactRef);
      yield* put("result","artifact","producer",{refs:[{kind:"artifact",oid:blob("new bytes "+ordinal)}]});
      const amendedHead=yield* call("organization.get",{});
      const update=yield* parity("acceptance.get",{...pinned,readPoint:{mode:"live"}},"live-amended-"+ordinal);
      assert.equal(update.data.decision.validForReadPoint,false);
      const historical=yield* parity("acceptance.get",pinned,"pinned-after-"+ordinal);
      assert.deepEqual(historical.data,original.data);
      assert.deepEqual(historical.readPoint,original.readPoint);
      // The available history grows independently of the requested historical cut.
      assert.equal(historical.coverage.history.lastCommitSeq,amendedHead.readPoint.commitSeq);
      assert.ok(historical.coverage.history.lastCommitSeq>original.coverage.history.lastCommitSeq);
      assert.deepEqual(historical.coverage,{...original.coverage,history:{...original.coverage.history,lastCommitSeq:amendedHead.readPoint.commitSeq}});
      counterexample={seed,ordinal,stage:"fixed replay and compare",accepted:acceptanceId,fixedCut:final.commitSeq,
        newCut:amendedHead.readPoint.commitSeq};
      const left={scope,readPoint:point(final.commitSeq)},right={scope,readPoint:point(amendedHead.readPoint.commitSeq)};
      const cmp=yield* parity("compare",{...left,args:{left,right,dimensions:["results"]}},"fixed-compare-"+ordinal);
      assert.deepEqual(cmp.data.leftReadPoint,original.readPoint);
      assert.deepEqual(cmp.data.rightReadPoint,amendedHead.readPoint);
      const delta=cmp.data.items.filter((i:{change:string})=>i.change==="changed");
      assert.equal(delta.length,1);
      assert.equal(delta[0].leftId,artifactRef.id);assert.equal(delta[0].rightId,artifactRef.id);
      assert.deepEqual(delta[0].dimensions,["results"]);
      const replayLabel="fixed-replay-"+ordinal;
      marker(replayLabel,"begin");
      let replayDigest;
      try{
        const fixed=yield* org({op:"replay",branch,at:original.readPoint.branchRevision});
        const repeated=yield* org({op:"replay",branch,at:original.readPoint.branchRevision});
        assert.deepEqual(repeated,fixed);
        const pinnedResult=(fixed.entities as Array<{key:string;refs:unknown}>).find(e=>e.key==="result");
        assert.deepEqual(pinnedResult?.refs,[{kind:"artifact",oid:artifactOid}]);
        replayDigest=shaBytes(canonical(fixed));
      }finally{marker(replayLabel,"end");}
      receipts.push({ordinal,schedule,replayDigest,compared:delta,accepted:acceptanceId,artifactRef,criteriaRef,fixedCommit:final.commitSeq,amendmentInvalidatedLiveOnly:true});
    }).pipe(Effect.scoped,Effect.provide(NodeSqlite.layer({filename:join(dir,"state.sqlite")}))));
  }catch(error){
    writeFileSync(output+".failure.json",JSON.stringify({source:process.env.SOURCE_SHA,inputs,counterexample,error:String(error),stack:error instanceof Error?error.stack:undefined},null,2)+"\n");
    throw error;
  }finally{
    for(const [i,k]of ["SOBOL_ORG_GIT_DIR","SOBOL_VERIFIER_PUBLIC_KEY","SOBOL_PLAN_PROFILE"].entries()){if(previous[i]===undefined)delete process.env[k];else process.env[k]=previous[i];}
    rmSync(dir,{recursive:true,force:true});
  }
}
writeFileSync(output,JSON.stringify({version:1,candidate:process.env.SOURCE_SHA,seed,count,inputs,receipts},null,2)+"\n");
console.log("Native review histories",seed,count,"transitions",count*6,"read windows",count*10);
