import assert from "node:assert/strict";
import { chmodSync,mkdtempSync,rmSync,writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { constrainProvider } from "./officePacerPolicy.ts";
import { describe,it } from "node:test";
import { forecastPortfolio, quotaPool, type PacerUsage, type PacerPool, type PacerRoute } from "./officePacer.ts";
import { DatabaseSync } from "node:sqlite";
import * as Schema from "effect/Schema";
import { ServerProvider } from "@t3tools/contracts";
import type { OwnerProfile } from "@t3tools/contracts/sobol-office";
import { instanceId, runOrg, type Graph } from "./orgTime.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import { measuredEffort, forecastForOffice, officeForecastPolicy } from "./officePacerUsage.ts";

const nowMs=Date.parse("2026-01-02T00:00:00Z");
const branch="test";
const amount=(tokens:number)=>({tokens,money:{minorUnits:tokens,currency:"XTS"},wallTimeMs:1000*tokens});
const account={key:"account",branch,limit:amount(500),spent:amount(20),reserved:amount(30),inputRate:1,outputRate:1};
const base={id:"base",kind:"api",seats:2,occupied:0,reserveSeats:0,limits:[]} satisfies PacerPool;
const local={...base,id:"local",kind:"local"} satisfies PacerPool;
const left={id:"left",modelId:"first",poolId:base.id,harness:"hermes",effort:"high",
  qualified:true,permitted:true,available:true,
  estimate:{requests:3,inputTokens:30,outputTokens:20,wallTimeMs:14000,acceptanceBps:10000,
    uncertaintyBps:2000,quotaBps:400}} satisfies PacerRoute;
const right={...left,id:"right",poolId:local.id,modelId:"second",harness:"opencode",effort:"low",
  estimate:{...left.estimate,inputTokens:50,gpuMs:8000}} satisfies PacerRoute;
const goal={id:"work",houseId:"first",remaining:1,account,priority:"normal",currentRouteId:left.id,
  routeIds:[left.id,right.id]} as const;
const observation={id:"per-model",metric:"tokens",limit:500,used:100,committed:0,reserve:20,
  checkedAt:nowMs,maxAgeMs:10000,resetAt:nowMs+86_400_000} as const;
const charge:PacerUsage={branch,started:nowMs,accountId:account.key,goalId:goal.id,attempt:"request",
  logicalId:"shared",turnAttempt:"turn",runId:"run",sessionId:"session",instanceId:"provider",modelId:left.modelId,
  effort:"high",generation:1,pending:false,inputTokens:11,outputTokens:9,cachedInputTokens:4,amount:amount(20)};

type Input=Parameters<typeof forecastPortfolio>[0];
const plan=(p:Partial<Input>={})=>forecastPortfolio({branch,nowMs,goals:[goal],routes:[left,right],
  pools:[base,local],usage:[],...p});
const first=(p:Partial<Input>={})=>plan(p).goals[0]!;

describe("resource proposals",()=>{
  it("plans the total cost through acceptance and preserves existing liabilities",()=>{
    const result=plan();
    assert.deepEqual(result.accounts[0]!.available,amount(450));
    assert.equal(result.goals[0]!.routeId,left.id);
    assert.deepEqual(result.goals[0]!.alternatives.map(a=>a.high!.tokens),[60,84]);
    const costly={...left,estimate:{...left.estimate,acceptanceBps:5000}};
    const next=first({routes:[costly,right]});
    assert.equal(next.decision,"switch");
    assert.equal(next.alternatives[0]!.high!.minorUnits,120);
    assert.equal(next.routeId,right.id);
    assert.equal(first({goals:[{...goal,remaining:12}]}).decision,"escalate");
    assert.deepEqual(account.reserved,amount(30));
  });
  it("does not multiply shared budgets or spend protected recovery capacity",()=>{
    const small={...account,limit:amount(190)};
    const normal={...goal,account:small};
    const critical={...normal,id:"review",critical:true,priority:"low" as const};
    const plans=plan({goals:[normal,critical],reserveBps:2000});
    assert.deepEqual(plans.goals.map(g=>[g.id,g.routeId]),[["review","left"],["work",null]]);
    assert.equal(plans.accounts.length,1);
    const fork={...goal,account:null};
    assert.equal(first({goals:[fork]}).decision,"escalate");
    assert.throws(()=>plan({branch:"fork"}),/Foreign wallet/);
    const busy={...base,seats:1,reserveSeats:1};
    assert.equal(first({pools:[busy,local]}).routeId,right.id);
    assert.equal(first({pools:[busy,local],goals:[critical]}).routeId,left.id);
    assert.equal(first({pools:[busy],routes:[left]}).decision,"wait");
  });
  it("rejects unknown, unavailable and unauthorized profiles and remembers outstanding attempts",()=>{
    for(const delta of [{qualified:false},{permitted:false},{available:false},{estimate:null}]){
      assert.equal(first({routes:[{...left,...delta},right]}).routeId,right.id);
    }
    const outstanding={...charge,pending:true,inputTokens:null,outputTokens:null};
    const result=first({usage:[outstanding]});
    assert.equal(result.decision,"wait");
    assert.equal(result.routeId,null);
    assert.equal(result.alternatives[0]!.reason,"reconcile");
    assert.equal(first({usage:[charge]}).routeId,left.id);
    assert.equal(first({goals:[{...goal,deadlineMs:nowMs+100}]}).decision,"escalate");
    assert.equal(first({routes:[{...left,estimate:null}]}).decision,"unknown");
    assert.equal(first({goals:[{...goal,remaining:0}]}).decision,"complete");
    assert.equal(first({goals:[{...goal,remaining:Number.MAX_SAFE_INTEGER}]}).routeId,null);
  });
  it("does not infer capacity from missing history or a stale secondary window in either order",()=>{
    const full={...observation,used:470};
    const stale={...observation,id:"stale",metric:"requests" as const,checkedAt:nowMs-10001};
    for(const limits of [[full,stale],[stale,full]]){
      const policy={routes:[left],pools:[{...base,limits}]};
      const missing=plan({...policy,usage:null});
      assert.equal(missing.goals[0]!.alternatives[0]!.reason,"unknown-history");
      assert.ok(missing.windows.every(w=>w.pending===null && w.requests===null && w.inputTokens===null));
      const result=first(policy);
      assert.equal(result.routeId,null);
      assert.equal(result.decision,"unknown");
      assert.equal(result.alternatives[0]!.reason,"unknown-telemetry");
    }
  });
  it("only waits for the exhausted windows of competing goals when a reset can actually help",()=>{
    const firstGoal={...goal,id:"urgent",priority:"urgent" as const};
    const second={...goal,houseId:"another",deadlineMs:nowMs+30000};
    const tokens={...observation,used:0,reserve:0,limit:100,resetAt:null};
    const spare={...observation,id:"other",metric:"requests" as const,resetAt:nowMs+500};
    const assess=(limits:PacerPool["limits"])=>plan({goals:[second,firstGoal],routes:[left],pools:[{...base,limits}]}).goals;
    for(const limits of [[tokens],[tokens,spare],[spare,tokens]]){
      const decisions=assess(limits);
      assert.deepEqual(decisions.map(g=>[g.id,g.decision,g.routeId]),[["urgent","continue","left"],["work","escalate",null]]);
      assert.equal(decisions[1]!.alternatives[0]!.constraints.find(c=>c.id===tokens.id)?.remaining,40);
    }
    const due={...tokens,limit:160,used:60,resetAt:nowMs+10000};
    assert.equal(assess([due,spare])[1]!.decision,"wait");
    assert.equal(assess([{...due,resetAt:nowMs+20000},spare])[1]!.decision,"escalate");
    assert.equal(assess([{...tokens,resetAt:nowMs+10000}])[1]!.decision,"escalate");
    const requests={...spare,used:496,reserve:0,resetAt:null};
    assert.equal(assess([due,requests])[1]!.decision,"escalate");
    assert.equal(assess([due,{...requests,resetAt:nowMs+10000}])[1]!.decision,"wait");
  });
  it("does not wait for a seat when the budget or deadline already rules the route out",()=>{
    const busy={...base,occupied:base.seats};
    const decision=(g:Input["goals"][number])=>first({goals:[g],routes:[left],pools:[busy]});
    for(const [g,reason] of [[{...goal,deadlineMs:nowMs+100},"deadline"],
      [{...goal,account:{...account,limit:amount(80)}},"budget"]] as const){
      const result=decision(g);
      assert.equal(result.decision,"escalate");
      assert.equal(result.alternatives[0]!.reason,reason);
    }
    assert.equal(decision(goal).decision,"wait");
  });
  it("uses daily and weekly percentages as separate quotas, with no reset until fresh proof",()=>{
    const provider=(usedPercent:number,stamp=nowMs)=>quotaPool(base,{
      checkedAt:new Date(stamp).toISOString(),windows:[
        {id:"daily",kind:"session",label:"day",usedPercent,resetsAt:new Date(nowMs+3000).toISOString()},
        {id:"weekly",kind:"weekly",label:"week",usedPercent:89,modelIds:["alpha"]}]},
      {reserveBps:400,maxAgeMs:20000},[{modelId:left.modelId,slug:"alpha",providerId:"inference"}]);
    const route={...right,poolId:"backup",estimate:{...right.estimate,quotaBps:200}};
    const backup={...provider(40),id:"backup",limits:[{...provider(40).limits[0]!,modelIds:[right.modelId]}]};
    const policy={routes:[left,route],pools:[provider(99),backup]};
    const result=first(policy);
    assert.equal(result.routeId,right.id);
    assert.deepEqual(result.alternatives[0]!.constraints.map(c=>c.remaining),[-300,700]);
    assert.equal(first({routes:[left],pools:[provider(99)]}).decision,"wait");
    assert.equal(first({...policy,nowMs:nowMs+3000}).decision,"unknown");
    assert.equal(first({...policy,pools:[provider(40),backup]}).routeId,left.id);
    assert.equal(first({routes:[left],pools:[provider(30,nowMs-20001)]}).decision,"unknown");
    const {quotaBps:_,...unmeasured}=left.estimate;
    assert.equal(first({routes:[{...left,estimate:unmeasured}],pools:[provider(40)]}).decision,"unknown");
    assert.equal(first({routes:[left],pools:[{...provider(40),telemetryUnknown:true}]}).decision,"unknown");
  });
  it("can fall back to local compute and checks GPU, CPU and subscription seats independently",()=>{
    const gpu={...observation,metric:"gpuMs" as const,limit:11000,used:1500};
    const cpu={...observation,id:"cpu",metric:"cpuMs" as const,limit:9000};
    const full={...base,occupied:base.seats};
    assert.equal(first({pools:[full,{...local,limits:[gpu]}]}).routeId,null);
    const enough={...gpu,used:0};
    assert.equal(first({pools:[full,{...local,limits:[enough]}]}).routeId,right.id);
    assert.equal(first({pools:[full,{...local,limits:[enough,cpu]}]}).routeId,null);
    const measured={...right,estimate:{...right.estimate,cpuMs:400}};
    assert.equal(first({pools:[full,{...local,limits:[enough,cpu]}],routes:[left,measured]}).routeId,right.id);
  });
  it("responds to acceleration before depletion and measures completed attempts once across midnight",()=>{
    const charged=(i:number,ageHours:number)=>({...charge,attempt:"physical"+i,started:nowMs-ageHours*3600_000});
    const usage=[charged(1,0.2),charged(2,1),charged(3,4),charged(4,11),charged(5,12),
      {...charged(6,0.2),branch:"fork"}];
    const forecast=plan({usage});
    assert.deepEqual(forecast.windows.map(w=>[w.hours,w.requests,w.inputTokens,w.cachedInputTokens]),
      [[1,1,11,4],[3,2,22,8],[6,3,33,12],[12,4,44,16]]);
    assert.throws(()=>plan({usage:[charge,charge]}),/Duplicate physical/);
    const slow={...left,estimate:{...left.estimate,wallTimeMs:300000}};
    const pools=[{...base,limits:[{...observation,limit:200}]},local];
    const routes=[slow,right];
    assert.equal(first({usage,pools,routes}).routeId,left.id);
    const burst=Array.from({length:50},(_,i)=>charged(i,0.3));
    const risk=first({usage:burst,pools,routes});
    assert.equal(risk.alternatives[0]!.reason,"pace");
    assert.equal(risk.routeId,right.id);
    assert.equal(plan({usage:null}).windows[0]!.requests,null);
  });
  it("accepts legacy, nested and explicit options without assuming a conflicting effort",()=>{
    for(const options of [{effort:"high"},[{id:"reasoningEffort",value:"high"}],[{name:"variant",value:"high"}],
        {reasoning:{effort:"high"}},{thought_level:"high"}])
      assert.equal(measuredEffort({modelSelection:{options}}),"high");
    assert.equal(measuredEffort({effort:"low",options:[{name:"variant",value:"high"}]}),null);
    assert.equal(measuredEffort({options:[{id:"effort",value:true}]}),null);
    assert.equal(measuredEffort({options:{temperature:"high"}}),null);
  });
});

it("binds a recommendation to the exact runtime, member and measured independent review episode",()=>{
  const db=new DatabaseSync(":memory:");
  try{
    const namespace="e".repeat(32);
    const id=(key:string)=>instanceId(namespace,key);
    const g:Graph={branch,namespace,at:9,imported:null,fences:new Map(),nodes:new Map()};
    const put=(key:string,kind:string,parent:string|null,fields:Record<string,unknown>={})=>
      g.nodes.set(key,{key,kind,parent,links:[],refs:[],text:JSON.stringify({officeV1:fields})});
    put("house","organization",null);
    put("worker","matryoshka","house",{role:"worker",definitionRef:{id:"developer"}});
    put("other","matryoshka","house",{role:"worker",definitionRef:{id:"developer"}});
    put("first","order","worker");put("second","order","other");
    g.nodes.set("wallet",{key:"wallet",kind:"budget",parent:"house",state:"funded",refs:[],links:[],
      text:JSON.stringify({officeBudget:{...account,key:"wallet",subject:"house"}})});
    const instance="engine",model="model";
    const p={instanceId:instance,model,modelId:nativeSelectionId({instanceId:instance,model}),
      effort:"high",harness:"opencode"} as const;
    const provider=Schema.decodeUnknownSync(ServerProvider)({
      instanceId:instance,driver:"opencode",models:[{slug:model,name:"test",isCustom:false,capabilities:null}],
      version:null,enabled:true,installed:true,status:"ready",auth:{status:"authenticated",type:"api"},
      checkedAt:new Date(nowMs).toISOString(),
    });
    db.exec(`
      CREATE TABLE sobol_control_charge_evidence(attempt,branch,account,action,amount,rev,work);
      CREATE TABLE sobol_control_charges(attempt,branch,started,account,settlement);
      CREATE TABLE sobol_control_native_physical(attempt,logical_id,turn_attempt,session_id,generation,max_input,max_output,work_order_id,model);
      CREATE TABLE sobol_control_native_orders(attempt,order_id,order_key,model,model_id,instance,run,activation,thread,settled);
      CREATE TABLE sobol_control_activations(id,branch,generation);
      CREATE TABLE sobol_control_native_prices(attempt,model_id,input_rate,output_rate);
      CREATE TABLE orchestration_v2_projection_runs(run_id,thread_id,payload_json);
      CREATE TABLE orchestration_v2_projection_provider_turns(thread_id,run_attempt_id,status,payload_json)`);
    db.prepare("INSERT INTO sobol_control_activations VALUES ('active',?,0)").run(branch);
    for(const [i,key] of ["exam","review-a","review-b"].entries()){
      const post="a"+i,turn="t"+i,run="r"+i,thread="h"+i;
      for(const [j,action] of ["reserve","settle"].entries()){
        db.prepare("INSERT INTO sobol_control_charge_evidence VALUES (?,?,?,?,?,?,?)")
          .run(post,branch,"wallet",action,JSON.stringify(amount(j===0?8:4)),2*i+j+1,key);
      }
      db.prepare("INSERT INTO sobol_control_charges VALUES (?,?,?,?,?)").run(post,branch,nowMs,"wallet","[3,1]");
      db.prepare("INSERT INTO sobol_control_native_physical VALUES (?,?,?, ?,1,6,2,?,?)").run(post,"logical",turn,"session"+i,id(key),model);
      db.prepare("INSERT INTO sobol_control_native_orders VALUES (?,?,?,?,?,?,?,'active',?,1)").run(turn,id(key),key,model,p.modelId,instance,run,thread);
      db.prepare("INSERT INTO sobol_control_native_prices VALUES (?,?,1,1)").run(post,p.modelId);
      db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,?)").run(run,thread,JSON.stringify(
        {modelSelection:{instanceId:instance,model,options:[{id:"variant",value:"high"}]}}));
      db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES (?,?,'completed',?)").run(thread,turn,
        JSON.stringify({turnTokenUsage:{inputTokens:3,outputTokens:1,cachedInputTokens:1,usageStatus:"complete",usageScope:"main_agent"}}));
    }
    const exam={memberId:id("worker"),modelId:p.modelId,role:"developer",status:"PASS",
      producerWorkOrderId:id("exam"),reviewerWorkOrderIds:[id("review-a"),id("review-b")]};
    const forecast=(grades=[exam],profile:OwnerProfile=p)=>{
      const policy=runOrg(db,null,officeForecastPolicy(g,[profile],grades,[provider],nowMs));
      return runOrg(db,null,forecastForOffice(g,1,policy));
    };
    const plan=forecast();
    const assigned=plan.goals.find(x=>x.id===id("first"))!;
    assert.equal(assigned.decision,"continue");
    const dir=mkdtempSync(join(tmpdir(),"pacer-owner-"));
    const old=process.env.SOBOL_PACER_POLICY;
    try{
      const path=join(dir,"pacer.json");
      process.env.SOBOL_PACER_POLICY=path;
      const active=()=>forecast().goals.find(x=>x.id===id("first"))!.alternatives[0]!;
      assert.equal(active().reason,null);
      const providerPolicy={instanceId:instance,seats:2,reserveSeats:1,windows:[{hours:1,requests:8}]};
      const config={version:1,maxAgeMs:1000,reserveBps:0,quotaReserveBps:50,providers:[providerPolicy]};
      const set=(opts:unknown)=>writeFileSync(path,JSON.stringify(opts),{mode:0o600});
      set(config);
      assert.equal(active().reason,"limit");
      assert.equal(active().constraints[0]!.remaining,5);
      set({...config,providers:[],reserveBps:9000});
      assert.equal(active().reason,"budget");
      for(const invalid of [{...config,providers:[providerPolicy,providerPolicy]},
        {...config,kind:"free"},{...config,reserveBps:-1},
        {...config,providers:[{...providerPolicy,windows:[{hours:1,tokens:-5}]}]},
        {...config,providers:[{...providerPolicy,windows:[{hours:1,tokens:8},{hours:1,requests:8}]}]}]){
        set(invalid);
        assert.equal(active().reason,"unknown-telemetry");
      }
      set(config);chmodSync(path,0o644);
      assert.equal(active().reason,"unknown-telemetry");
    }finally{
      if(old===undefined)delete process.env.SOBOL_PACER_POLICY;
      else process.env.SOBOL_PACER_POLICY=old;
      rmSync(dir,{recursive:true,force:true});
    }
    const wrong=forecast([{...exam,producerWorkOrderId:id("first")}]);
    assert.notEqual(wrong.goals.find(x=>x.id===id("first"))!.decision,"complete");
    const fake=runOrg(db,null,forecastForOffice(g,1,{nowMs,work:[{id:id("first"),remaining:0,routeIds:[]}]}));
    assert.notEqual(fake.goals.find(x=>x.id===id("first"))!.decision,"complete");
    assert.equal(assigned.alternatives[0]?.low?.tokens,12);
    assert.equal(assigned.alternatives[0]?.high?.minorUnits,24);
    assert.equal(plan.windows[0]?.cachedInputTokens,3);
    assert.equal(plan.goals.find(x=>x.id===id("second"))!.routeId,null);
    assert.equal(forecast([exam],{...p,harness:"hermes"}).goals.some(x=>x.routeId),false);
    assert.equal(forecast([exam],{...p,effort:"low"}).goals.some(x=>x.routeId),false);
    for(const delta of [{status:"EXPIRED"},{role:"TA"},{reviewerWorkOrderIds:[id("review-b")]},
        {reviewerWorkOrderIds:[id("review-b"),id("review-b")]}])
      assert.equal(forecast([{...exam,...delta}]).goals.some(x=>x.routeId),false);
    db.exec("UPDATE orchestration_v2_projection_runs SET thread_id='unrelated' WHERE run_id='r0'");
    assert.equal(forecast().goals.some(x=>x.routeId),false);
  }finally{db.close();}
});

it("preserves old reservations in every configured rolling cap without inventing subscription capacity",()=>{
  const policy={reserveBps:1000,allowances:new Map([[base.id,
    {seats:3,reserveSeats:1,windows:[{hours:1,requests:10,tokens:100},{hours:6,tokens:300,wallTimeMs:99000}]}]])};
  const past={...charge,instanceId:base.id,started:nowMs-3600000};
  const pending={...past,pending:true,started:nowMs-8*3600000,attempt:"delayed",amount:amount(10)};
  const facts=[past,pending,{...charge,attempt:"another-instance"}];
  const pool=constrainProvider(base,policy,facts,nowMs);
  assert.deepEqual(pool.limits.map(l=>[l.metric,l.used,l.committed,l.reserve]),[
    ["requests",0,1,1],["tokens",0,10,10],["tokens",20,10,30],["wallTimeMs",20000,10000,9900]]);
  assert.equal(first({routes:[left],pools:[{...pool,kind:"subscription"}]}).decision,"unknown");
  assert.equal(constrainProvider(base,policy,null,nowMs).telemetryUnknown,true);
  assert.equal(constrainProvider(base,policy,[{...past,started:nowMs+1}],nowMs).telemetryUnknown,true);
  assert.equal(constrainProvider(base,policy,[{...pending,amount:{...pending.amount,tokens:null}}],nowMs).telemetryUnknown,true);
});
