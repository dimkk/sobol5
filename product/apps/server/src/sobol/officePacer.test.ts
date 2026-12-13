import assert from "node:assert/strict";
import { chmodSync,mkdtempSync,rmSync,writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { ownerProfiles } from "./officeOwnerView.ts";
import { automaticChoice } from "./officeRouting.ts";
import { constrainProvider, type ResourcePolicy } from "./officePacerPolicy.ts";
import { describe,it } from "node:test";
import { forecastPortfolio, missesDeadline, quotaPool, type PacerUsage, type PacerPool, type PacerRoute } from "./officePacer.ts";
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
  it("preserves the only usable pool for a tied goal without overriding priority, deadline, review or holds",()=>{
    const flexible={...goal,id:"a"},limited={...goal,id:"z",routeIds:[left.id,"alias","offline"]};
    const alias={...left,id:"alias",modelId:"other-effort"};
    const offline={...right,id:"offline",available:false};
    const one={...base,seats:1};
    const propose=(goals:Input["goals"],mode:"forecast"|"dispatch",pools:Input["pools"]=[one,local])=>{
      const result=forecastPortfolio({branch,nowMs,goals,routes:[left,right,alias,offline],pools,usage:[]},mode);
      return result.goals.map(g=>[g.id,g.routeId]);
    };
    for(const mode of ["forecast","dispatch"] as const){
      for(const pair of [[flexible,limited],[limited,flexible]]){
        assert.deepEqual(propose(pair,mode),[["z","alias"],["a","right"]]);
        assert.deepEqual(propose(pair,mode,[{...one,occupied:1},local]).find(([id])=>id==="a"),["a","right"]);
      }
      for(const precedence of [{critical:true},{deadlineMs:nowMs+30000},{priority:"high" as const}]){
        assert.deepEqual(propose([{...flexible,...precedence},limited],mode),[["a","left"],["z",null]]);
      }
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
  it("reports a missed target while dispatch still obeys every resource constraint",()=>{
    const late={...goal,deadlineMs:nowMs-1};
    assert.equal(missesDeadline(late.deadlineMs,nowMs,0),true);
    assert.equal(missesDeadline(nowMs,nowMs,0),false);
    const unknown=first({goals:[late],routes:[{...left,estimate:{...left.estimate,wallTimeMs:0}}]});
    assert.equal(unknown.decision,"unknown");
    assert.equal(unknown.alternatives[0]?.reason,"unknown-estimate");
    const fast={...right,estimate:{...right.estimate,wallTimeMs:1000}};
    const input={branch,nowMs,goals:[late],routes:[left,fast],pools:[base,local],usage:[]};
    const forecast=forecastPortfolio(input).goals[0]!;
    assert.equal(forecast.decision,"escalate");
    assert.deepEqual(forecast.alternatives.map(a=>a.reason),["deadline","deadline"]);
    const dispatch=(patch:Partial<Input>={})=>forecastPortfolio({...input,...patch},"dispatch").goals[0]!;
    assert.equal(dispatch().routeId,fast.id);
    assert.equal(dispatch({goals:[{...goal,deadlineMs:nowMs+1200}]}).routeId,fast.id);
    assert.equal(dispatch({goals:[{...goal,deadlineMs:nowMs+30000}]}).routeId,left.id);
    assert.equal(dispatch({routes:[left,{...fast,permitted:false}]}).routeId,left.id);
    assert.equal(dispatch({routes:[{...fast,qualified:false}]}).routeId,null);
    assert.equal(dispatch({pools:[{...base,occupied:2},{...local,occupied:2}]}).routeId,null);
    assert.equal(dispatch({usage:null}).routeId,null);
    assert.equal(dispatch({goals:[{...late,account:{...account,limit:amount(80)}}]}).routeId,null);
    assert.equal(dispatch({goals:[{...late,remaining:0}]}).decision,"complete");
    assert.deepEqual(account.reserved,amount(30));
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
    const retired=burst.map(c=>({...c,modelId:"withdrawn"}));
    const shared=[{...pools[0]!,usageModelIds:["withdrawn"]},local];
    assert.equal(first({usage:retired,pools:shared,routes}).alternatives[0]!.reason,"pace");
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

function installMeter(db:DatabaseSync){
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
}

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
    installMeter(db);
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
    const current={...exam,status:"PASS" as const,examDigest:"a".repeat(64),expiresAtMs:nowMs+60000};
    const verified=runOrg(db,null,officeForecastPolicy(g,[p],[current],[provider],nowMs));
    const route=verified.routes!.find(r=>r.id===assigned.routeId)!;
    assert.deepEqual(automaticChoice(id("worker"),route,[current],nowMs),
      {memberId:id("worker"),modelId:p.modelId,examDigest:current.examDigest,expiresAtMs:current.expiresAtMs});
    assert.equal(automaticChoice(id("other"),route,[current],nowMs),null);
    assert.equal(automaticChoice(id("worker"),route,[current],current.expiresAtMs),null);
    assert.equal(automaticChoice(id("worker"),route,[{...current,status:"REGRADED"}],nowMs),null);
    assert.equal(automaticChoice(id("worker"),route,[current,current],nowMs),null);
    for(const patch of [{qualified:false},{permitted:false},{available:false},{estimate:null},
      {estimate:{...route.estimate!,observedMoney:null}}])
      assert.equal(automaticChoice(id("worker"),{...route,...patch},[current],nowMs),null);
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

it("separates the resume queue from portfolio demand without discarding other seats, charges or review reserves",()=>{
  const db=new DatabaseSync(":memory:");
  try{
    const namespace="e".repeat(32);
    const id=(key:string)=>instanceId(namespace,key);
    const g:Graph={branch,namespace,at:1,imported:null,fences:new Map(),nodes:new Map()};
    g.nodes.set("house",{key:"house",kind:"organization",parent:null,links:[],refs:[]});
    g.nodes.set("wallet",{key:"wallet",kind:"budget",parent:"house",state:"funded",refs:[],links:[],
      text:JSON.stringify({officeBudget:{...account,key:"wallet",subject:"house"}})});
    for(const key of ["held","ready"])g.nodes.set(key,{key,kind:"order",parent:"house",links:[],refs:[],
      text:JSON.stringify({officeV1:{priority:key==="held"?"urgent":"normal"}})});
    const routeIds=[left.id,right.id];
    const work=["held","ready"].map(key=>({id:id(key),remaining:1,routeIds}));
    const single={...base,seats:1};
    const policy={nowMs,work,routes:[left,right],pools:[single,local],
      measured:{branch,revision:g.at,usage:[{...charge,goalId:id("held")}]}};
    const resume=(batch?:ReadonlyMap<string,string|null>,limits={})=>
      runOrg(db,null,forecastForOffice(g,1,{...policy,...limits},batch));
    // Both goals have a use for the same cheap seat in a full portfolio.
    assert.deepEqual(resume().goals.map(v=>v.routeId),[left.id,right.id]);
    const queue=new Map([[id("ready"),null]]);
    const active=resume(queue);
    assert.deepEqual(active.goals.map(v=>[v.id,v.routeId]),[[id("ready"),left.id]]);
    assert.equal(active.windows[0]!.requests,1);
    assert.deepEqual(active.accounts[0]!.available,amount(450));
    assert.deepEqual(resume(new Map()).goals,[]);
    const required=new Map([[id("ready"),right.modelId]]);
    assert.equal(resume(required).goals[0]!.routeId,right.id);
    assert.equal(resume(required,{routes:[left,{...right,qualified:false}]}).goals[0]!.routeId,null);
    assert.equal(resume(queue,{pools:[{...single,occupied:1},local]}).goals[0]!.routeId,right.id);
    assert.equal(resume(queue,{pools:[{...single,reserveSeats:1},local]}).goals[0]!.routeId,right.id);
    assert.equal(resume(queue,{reserveBps:9000}).goals[0]!.routeId,null);
    assert.deepEqual(resume(new Map([...queue,[id("held"),null]])).goals.map(v=>v.routeId),[left.id,right.id]);
    assert.deepEqual(resume().goals.map(v=>v.routeId),[left.id,right.id]);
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

it("shares Hermes seats, spend, holds and pace while grading each installed effort separately",()=>{
  const db=new DatabaseSync(":memory:");
  try{
    installMeter(db);
    const namespace="e".repeat(32),model="one-model",shimDigest="d".repeat(64);
    const id=(key:string)=>instanceId(namespace,key);
    const key="sobol-hermes",alias=key+"-"+"b".repeat(16),retired=key+"-"+"c".repeat(16);
    const selection=(instanceId:string)=>({model,instanceId});
    const modelId=(key:string)=>nativeSelectionId(selection(key));
    const harness=(effort:string,letter:string)=>({effort,model,tools:[],profileDigest:letter.repeat(64),shimDigest});
    const installed=new Map([[key,harness("high","a")],[alias,harness("low","b")],[retired,harness("medium","c")]]);
    const g:Graph={branch,namespace,at:14,imported:null,fences:new Map(),nodes:new Map()};
    const put=(key:string,kind:string,parent:string|null,fields:Record<string,unknown>={})=>
      g.nodes.set(key,{key,kind,parent,links:[],refs:[],text:JSON.stringify({officeV1:fields})});
    put("house","organization",null);
    put("worker","matryoshka","house",{role:"worker",definitionRef:{id:"developer"}});
    put("work","order","worker");
    g.nodes.get("worker")!.model=modelId(key);
    g.nodes.set("wallet",{key:"wallet",kind:"budget",parent:"house",state:"funded",refs:[],links:[],
      text:JSON.stringify({officeBudget:{...account,key:"wallet",subject:"house"}})});
    const providers=[alias,key].map(instanceId=>Schema.decodeUnknownSync(ServerProvider)({
      instanceId,driver:"acpRegistry",models:[{slug:model,name:"test",isCustom:false,capabilities:null}],
      version:null,enabled:true,installed:true,status:"ready",auth:{status:"unknown"},
      checkedAt:new Date(nowMs).toISOString(),
    }));
    const grades=[key,alias].map(instance=>({memberId:id("worker"),modelId:modelId(instance),
      role:"developer",status:"PASS",producerWorkOrderId:id(instance),
      reviewerWorkOrderIds:[id(instance+"-BA"),id(instance+"-TA")]}));
    let seq=0;
    function turn(instance:string,work:string,tokens:number,posts=1){
      const h=installed.get(instance)!;
      const t="t"+seq,thread="h"+seq,run="r"+seq;
      const options=[{id:"effort",value:h.effort},{id:"sobolProfileDigest",value:h.profileDigest},
        {id:"sobolShimDigest",value:shimDigest}];
      db.prepare("INSERT INTO sobol_control_native_orders VALUES (?,?,?,?,?,?,?,'active',?,?)")
        .run(t,id(work),work,model,modelId(instance),instance,run,thread,tokens?1:0);
      db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,?)")
        .run(run,thread,JSON.stringify({modelSelection:{...selection(instance),options}}));
      for(let j=0;j<posts;j++){
        const post="a"+seq;
        const evidence=db.prepare("INSERT INTO sobol_control_charge_evidence VALUES (?,?,?,?,?,?,?)");
        evidence.run(post,branch,"wallet","reserve",JSON.stringify(amount(8)),++seq,work);
        if(tokens)evidence.run(post,branch,"wallet","settle",JSON.stringify(amount(tokens)),++seq,work);
        db.prepare("INSERT INTO sobol_control_charges VALUES (?,?,?,?,?)").run(post,branch,
          tokens?nowMs:nowMs-8*3600000,"wallet",tokens?JSON.stringify([tokens-1,1]):null);
        db.prepare("INSERT INTO sobol_control_native_physical VALUES (?,?,?, ?,1,6,2,?,?)")
          .run(post,"logical",t,"session"+t,id(work),model);
        db.prepare("INSERT INTO sobol_control_native_prices VALUES (?,?,1,1)").run(post,modelId(instance));
      }
    }
    for(const instance of [key,alias])for(const suffix of ["","-BA","-TA"])
      turn(instance,instance+suffix,instance===key?6:3);
    turn(retired,"old",4);
    turn(retired,"late",0,2);
    const allowance={seats:2,reserveSeats:1,windows:[{hours:1,requests:14,tokens:100}]};
    const tuning={allowances:new Map([[key,allowance]])};
    function project(policy:ResourcePolicy=tuning,catalog=providers,exams=grades){
      const profiles=ownerProfiles(catalog,installed);
      const data=runOrg(db,null,officeForecastPolicy(g,profiles,exams,catalog,nowMs,policy));
      const forecast=runOrg(db,null,forecastForOffice(g,1,data));
      return {...forecast,data,work:forecast.goals.find(w=>w.id===id("work"))!};
    }
    const result=project();
    assert.equal(result.data.pools?.length,1);
    assert.deepEqual(result.data.pools?.[0]?.limits.map(l=>[l.metric,l.used,l.committed]),
      [["requests",7,0],["tokens",31,0]]);
    assert.equal(result.work.decision,"switch");
    const options=result.work.alternatives;
    assert.deepEqual(options.map(x=>[x.poolId,x.kind,x.effort,x.high?.minorUnits]),
      [[key,"owner","high",36],[key,"owner","low",18]]);
    assert.equal(result.work.routeId,options[1]!.routeId);
    assert.equal(options[1]!.constraints[0]!.depletedAt,nowMs+3600000);
    assert.deepEqual(project(tuning,[...providers].reverse()).work,result.work);
    assert.equal(project(tuning,providers.slice(0,1)).work.routeId,result.work.routeId);
    assert.equal(project(tuning,providers,[grades[0]!,{...grades[1]!,producerWorkOrderId:id(key)}]).work.decision,"continue");
    assert.equal(project(tuning,providers,[grades[0]!,{...grades[1]!,status:"EXPIRED"}]).work.decision,"continue");
    // The low-effort producer now uses two high-effort reviewers. Reprice
    // its three tokens only, leaving both six-token reviews at their own rate.
    const mixed=[grades[0]!,{...grades[1]!,reviewerWorkOrderIds:grades[0]!.reviewerWorkOrderIds}];
    const wallet=g.nodes.get("wallet")!,original=wallet.text!;
    function reprice(inputTokenMinorUnits:number,outputTokenMinorUnits:number){
      wallet.text=JSON.stringify({officeBudget:{...account,key:"wallet",subject:"house",modelRates:{
        [modelId(alias)]:{inputTokenMinorUnits,outputTokenMinorUnits}}}});
      const {work}=project(tuning,providers,mixed);
      const next=work.alternatives[1]!;
      return [work.decision,next.low?.minorUnits,next.high?.minorUnits,next.reason];
    }
    assert.deepEqual(reprice(1,1),["switch",15,30,null]);
    assert.deepEqual(reprice(4,4),["continue",24,48,null]);
    assert.deepEqual(reprice(0,1),["switch",13,30,null]);
    assert.deepEqual(reprice(100,100),["continue",312,624,"budget"]);
    assert.deepEqual(reprice(-1,1),["continue",undefined,undefined,"unknown-estimate"]);
    wallet.text=original;
    assert.equal(project({}).work.decision,"unknown");
    assert.equal(project({allowances:new Map([[key,{...allowance,windows:[]}]])}).work.decision,"unknown");
    assert.equal(project({allowances:new Map([[key,allowance],[alias,{...allowance,seats:999}]])}).work.decision,"unknown");
    const stale={...providers[0]!,usageLimits:{checkedAt:new Date(nowMs-1).toISOString(),
      windows:[{id:"day",kind:"session" as const,label:"day",usedPercent:20}]}};
    assert.equal(project(tuning,[providers[1]!,stale]).work.decision,"unknown");
    g.at=seq;
    const held=project();
    assert.equal(held.data.pools?.[0]?.occupied,1);
    assert.deepEqual(held.data.pools?.[0]?.limits.map(l=>[l.metric,l.used,l.committed]),
      [["requests",7,2],["tokens",31,16]]);
    assert.deepEqual(held.work.alternatives.map(x=>x.reason),["limit","limit"]);
    assert.equal(held.work.decision,"escalate");
    assert.equal(held.windows[3]?.requests,9);
    assert.equal(held.data.measured?.usage?.filter(u=>u.instanceId===retired).length,3);
    const busy=project({allowances:new Map([[key,{...allowance,windows:[{hours:1,requests:15}]}]])});
    assert.equal(busy.work.decision,"wait");
    assert.deepEqual(busy.work.alternatives.map(x=>x.reason),["busy","busy"]);
    g.at=14;
    db.exec("UPDATE sobol_control_charge_evidence SET amount=json_set(amount,'$.money',NULL) WHERE action='settle'");
    assert.equal(project().work.decision,"unknown");
    const unpriced=(n:number)=>({...amount(n),money:null});
    g.nodes.get("wallet")!.text=JSON.stringify({officeBudget:{...account,key:"wallet",subject:"house",
      limit:unpriced(500),spent:unpriced(20),reserved:unpriced(30)}});
    assert.deepEqual(project().work.alternatives.map(x=>x.reason),["unknown-price","unknown-price"]);
  }finally{db.close();}
});

it("plans each measured producer and review pool once, even when two reviewer profiles share a gateway",()=>{
  const db=new DatabaseSync(":memory:");
  try{
    installMeter(db);
    const namespace="e".repeat(32),id=(key:string)=>instanceId(namespace,key);
    const g:Graph={branch,namespace,at:0,imported:null,fences:new Map(),nodes:new Map()};
    const put=(key:string,kind:string,parent:string|null,fields:Record<string,unknown>={})=>
      g.nodes.set(key,{key,kind,parent,links:[],refs:[],text:JSON.stringify({officeV1:fields})});
    put("house","organization",null);
    put("worker","matryoshka","house",{role:"worker",definitionRef:{id:"developer"}});
    put("first","order","worker",{priority:"urgent"});put("second","order","worker");
    g.nodes.set("wallet",{key:"wallet",kind:"budget",parent:"house",state:"funded",refs:[],links:[],
      text:JSON.stringify({officeBudget:{...account,key:"wallet",subject:"house"}})});
    const gateway="sobol-hermes",engine="opencode",model="model";
    const profiles=[engine,gateway,gateway+"-"+"a".repeat(16)].map((instanceId,i)=>({
      instanceId,model,modelId:nativeSelectionId({instanceId,model}),effort:i===2?"low":"high",
      harness:i===0?"opencode" as const:"hermes" as const
    }));
    const providers=profiles.map(({instanceId},i)=>Schema.decodeUnknownSync(ServerProvider)({
      instanceId,driver:i===0?"opencode":"acpRegistry",models:[{slug:model,name:"test",isCustom:false,capabilities:null}],
      version:null,enabled:true,installed:true,status:"ready",auth:{status:"authenticated",type:"api"},
      checkedAt:new Date(nowMs).toISOString(),
    }));
    for(const [i,key] of ["exam","review-a","review-b"].entries()){
      const {modelId,instanceId,effort}=profiles[i]!;
      const t="t"+i,thread="h"+i,run="r"+i;
      db.prepare("INSERT INTO sobol_control_native_orders VALUES (?,?,?,?,?,?,?,'active',?,1)")
        .run(t,id(key),key,model,modelId,instanceId,run,thread);
      db.prepare("INSERT INTO orchestration_v2_projection_runs VALUES (?,?,?)")
        .run(run,thread,JSON.stringify({modelSelection:{instanceId,model,options:[{id:"effort",value:effort}]}}));
      for(let j=0;j<(i===0?5:1);j++){
        const post="a"+g.at;
        for(const action of ["reserve","settle"])
          db.prepare("INSERT INTO sobol_control_charge_evidence VALUES (?,?,?,?,?,?,?)")
            .run(post,branch,"wallet",action,JSON.stringify(amount(action==="reserve"?8:4)),++g.at,key);
        db.prepare("INSERT INTO sobol_control_charges VALUES (?,?,?,?,?)").run(post,branch,nowMs,"wallet","[3,1]");
        db.prepare("INSERT INTO sobol_control_native_physical VALUES (?,?,?, ?,1,6,2,?,?)").run(post,"logical",t,"session"+i,id(key),model);
        db.prepare("INSERT INTO sobol_control_native_prices VALUES (?,?,1,1)").run(post,modelId);
      }
    }
    const exam={memberId:id("worker"),modelId:profiles[0]!.modelId,role:"developer",status:"PASS",
      producerWorkOrderId:id("exam"),reviewerWorkOrderIds:[id("review-a"),id("review-b")]};
    const evaluate=(produce:number,review:number,catalog=providers,reserveBps=0,reserveSeats=0)=>{
      const allowances=new Map([[engine,{seats:2,reserveSeats:0,windows:[{hours:1,requests:produce}]}],
        [gateway,{seats:2,reserveSeats,windows:[{hours:1,requests:review}]}]]);
      const policy=runOrg(db,null,officeForecastPolicy(g,profiles,[exam],catalog,nowMs,{allowances,reserveBps}));
      const queue=new Map(["second","first"].map(key=>[id(key),null]));
      return runOrg(db,null,forecastForOffice(g,1,policy,queue)).goals.map(w=>({
        decision:w.decision,reason:w.alternatives[0]?.reason,requests:w.alternatives[0]?.high?.requests
      }));
    };
    // Five producer calls plus two reviews already paid. Stress needs another ten plus four.
    assert.equal(evaluate(40,2)[0]!.reason,"limit");
    assert.deepEqual(evaluate(15,6)[0],{decision:"continue",reason:null,requests:14});
    assert.equal(evaluate(14,6)[0]!.reason,"limit");
    assert.equal(evaluate(40,5)[0]!.reason,"limit");
    assert.equal(evaluate(40,6,providers,1000)[0]!.reason,"limit");
    assert.equal(evaluate(40,7,providers,1000)[0]!.reason,null);
    assert.deepEqual(evaluate(40,9).map(x=>x.reason),[null,"limit"]);
    assert.deepEqual(evaluate(25,10).map(x=>x.reason),[null,null]);
    assert.deepEqual(evaluate(40,10,providers,0,1).map(x=>x.reason),[null,"busy"]);
    assert.equal(evaluate(40,10,providers.slice(0,2))[0]!.decision,"unknown");
  }finally{db.close();}
});

it("breaks a priority tie using the full set of pools needed by each feasible episode",()=>{
  const make=(id:string,poolId:string,reviewPool:string,inputs:number):PacerRoute=>{
    const metered=[poolId,reviewPool,reviewPool].map((poolId,i)=>({
      poolId,modelId:i?reviewPool+"-review-"+i:id,requests:i?1:2,inputTokens:i?1:inputs,
      outputTokens:i?1:2,wallTimeMs:i?1000:2000,observedMinorUnits:i?2:inputs+2
    }));
    return {id,poolId,modelId:id,harness:poolId==="oc"?"opencode":"hermes",effort:"high",
      qualified:true,permitted:true,available:true,
      estimate:{metered,requests:4,inputTokens:inputs+2,outputTokens:4,wallTimeMs:4000,
        observedMoney:{currency:"XTS",minorUnits:inputs+6},acceptanceBps:10000,uncertaintyBps:10000}};
  };
  const routes=[make("cheap","oc","h",2),make("alt","oc","oc",3),make("only","h","h",2)];
  const flexible={...goal,id:"a",routeIds:["cheap","alt"]};
  const fixed={...goal,id:"z",routeIds:["only"]};
  const pool=(id:string,seats:number,limit:number):PacerPool=>({...base,id,seats,limits:[{
    id:"hour",metric:"requests",limit,used:0,reserve:0,checkedAt:nowMs,committed:0,maxAgeMs:1000,resetAt:null
  }]});
  for(const mode of ["forecast","dispatch"] as const){
    for(const h of [pool("h",1,100),pool("h",2,8)]){
      const ids=(goals:Input["goals"])=>forecastPortfolio({
        branch,nowMs,routes,pools:[pool("oc",1,8),h],goals,usage:[]},mode).goals.map(g=>g.routeId);
      assert.deepEqual(ids([flexible]),["cheap"]);
      assert.deepEqual(ids([fixed,flexible]),["only","alt"]);
      assert.deepEqual(ids([flexible,fixed]),["only","alt"]);
      assert.deepEqual(ids([{...flexible,priority:"high"},fixed]),["cheap",null]);
    }
  }
});
