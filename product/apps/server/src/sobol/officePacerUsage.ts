import type { OwnerProfile } from "@t3tools/contracts/sobol-office";
import type { RouteBatch } from "./officeAutomatic.ts";
import type { ServerProvider } from "@t3tools/contracts";
import { isHermesInstance, nativeSelectionCatalog, nativeSelectionId } from "./nativeModelSelection.ts";
import { officeReviewState } from "./officeAcceptance.ts";
import { constrainProvider, readResourcePolicy, type ResourcePolicy } from "./officePacerPolicy.ts";
import { reviewWorker } from "./officeReviewerIdentity.ts";
import { validGoalDeadline } from "./officeGoalInput.ts";
import { rows, hash, OfficeFault, type Program } from "./officeAuthority.ts";
import { dispatchAccount, officeAccounts, validAmount } from "./officeBudget.ts";
import { instanceId, officeEntityModel, type Graph } from "./orgTime.ts";
import { forecastPortfolio, quotaPool, type PacerUsage, type MeteredPart, type PacerWork, type PacerPool, type PacerRoute } from "./officePacer.ts";

function record(o:unknown):o is Record<string,unknown> {
  return typeof o==="object" && !!o && !Array.isArray(o);
}

export function measuredEffort(selection:unknown) {
  const values=new Set<string|null>();
  function visit(o:unknown,depth:number) {
    if(depth>4){values.add(null);return;}
    if(Array.isArray(o)){
      for(const pair of o){
        if(!record(pair)){values.add(null);continue;}
        const key=pair.id??pair.name;
        if(typeof key==="string")visit({[key]:pair.value},depth+1);
      }
    }else if(record(o)){
      for(const [key,value] of Object.entries(o)){
        if(["model","modelSelection","options","reasoning"].includes(key)&&typeof value==="object")
          visit(value,depth+1);
        if(["effort","reasoningEffort","reasoning_effort","variant","thought_level"].includes(key))
          values.add(typeof value==="string"&&/^[a-zA-Z0-9._-]{1,48}$/.test(value)?value:null);
      }
    }
  }
  visit(selection,0);
  if(!values.size && record(selection)&&typeof selection.model==="string"&&typeof selection.instanceId==="string" &&
    !isHermesInstance(selection.instanceId) &&
    (selection.options===undefined || Array.isArray(selection.options)&&selection.options.length===0))return "default";
  return values.size===1?[...values][0]??null:null;
}

// Never reconstruct yesterday's profile from today's launcher configuration.
// Historical two-option turns retain v1. A v1 observation cannot qualify v2.
export function measuredHermesContext(selection:unknown,modelId:string) {
  if(!record(selection)||!isHermesInstance(selection.instanceId)||typeof selection.model!=="string"||
    nativeSelectionId({instanceId:selection.instanceId,model:selection.model})!==modelId||
    !Array.isArray(selection.options)||![2,3].includes(selection.options.length))return null;
  const effort=measuredEffort(selection);
  const source=selection.options.find(o=>record(o)&&o.id==="sobolProfileDigest")?.value;
  if(!effort||!["none","low","medium","high"].includes(effort)||
     !selection.options.some(o=>record(o)&&o.id==="effort"&&o.value===effort)||
     typeof source!=="string"||!/^[a-f0-9]{64}$/.test(source)||
     (selection.instanceId!=="sobol-hermes"&&selection.instanceId!=="sobol-hermes-"+source.slice(0,16)))return null;
  if(selection.options.length===2)return selection.instanceId==="sobol-hermes"?
    hash({harness:"hermes",modelId,effort,version:1,source}):null;
  const shim=selection.options.find(o=>record(o)&&o.id==="sobolShimDigest")?.value;
  return typeof shim==="string" && /^[a-f0-9]{64}$/.test(shim)
    ?hash({harness:"hermes",modelId,effort,version:2,source,shim}):null;
}

const count=(n:unknown):n is number=>typeof n==="number"&&Number.isSafeInteger(n)&&n>=0;

// Turn telemetry is cumulative. Only assign its cache to a physical request
// when exactly one request and one reconciled turn correspond.
function cached(raw:unknown,input:number|null,output:number|null) {
  if(typeof raw!=="string"||input===null)return null;
  const u:unknown=JSON.parse(raw);
  if(!record(u)||u.usageStatus!=="complete"||u.usageScope!=="main_agent"||
     u.otherUsage||u.hasSubagents||u.localCommand||input!==u.inputTokens||output!==u.outputTokens||
     !count(u.cachedInputTokens)||u.cachedInputTokens>input)return null;
  return u.cachedInputTokens;
}

export function* readPacerUsage(branch:string,revision:number):Program<PacerUsage[]|null>{
  const tables=yield* rows(`SELECT name FROM sqlite_schema WHERE type='table' AND name IN (
    'sobol_control_charge_evidence','sobol_control_charges','sobol_control_native_physical',
    'sobol_control_native_orders','sobol_control_activations','sobol_control_native_prices',
    'orchestration_v2_projection_runs','orchestration_v2_projection_provider_turns')`);
  if(tables.length!==8)return null;
  const [untracked]=yield* rows(`SELECT 1 FROM sobol_control_charges c
    WHERE c.branch=? AND NOT EXISTS(SELECT 1 FROM sobol_control_charge_evidence h
      WHERE h.branch=c.branch AND h.attempt=c.attempt AND h.account=c.account AND h.action='reserve') LIMIT 1`,branch);
  if(untracked)return null;
  const facts=yield* rows(`SELECT c.attempt,c.started,c.account,a.id AS activation,h.amount AS hold,s.amount AS spend,
      CASE WHEN s.rev IS NOT NULL THEN c.settlement END AS settlement,
      p.logical_id,p.turn_attempt,p.session_id,p.generation,p.max_input,p.max_output,
      j.order_id,j.instance,j.run,j.model,j.model_id,price.input_rate,price.output_rate,
      CASE WHEN json_valid(r.payload_json) THEN json_extract(r.payload_json,'$.modelSelection') END AS selection,
      CASE WHEN s.rev IS NOT NULL AND j.settled=1 AND
        (SELECT COUNT(*) FROM sobol_control_native_physical other WHERE other.turn_attempt=p.turn_attempt)=1 THEN
        (SELECT CASE WHEN COUNT(*)=1 AND t.status='completed' AND json_valid(t.payload_json)
                 THEN json_extract(t.payload_json,'$.turnTokenUsage') END
         FROM orchestration_v2_projection_provider_turns t WHERE t.thread_id=j.thread AND t.run_attempt_id=p.turn_attempt)
      END AS turn_usage
    FROM sobol_control_charge_evidence h
    JOIN sobol_control_charges c ON c.attempt=h.attempt AND c.branch=h.branch AND c.account=h.account
    LEFT JOIN sobol_control_charge_evidence s ON s.attempt=h.attempt AND s.branch=h.branch
      AND s.action='settle' AND s.rev<=? AND s.work=h.work AND s.account=h.account
    LEFT JOIN sobol_control_native_physical p ON p.attempt=c.attempt
    LEFT JOIN sobol_control_native_prices price ON price.attempt=p.attempt
    LEFT JOIN sobol_control_native_orders j ON j.attempt=p.turn_attempt AND j.order_id=p.work_order_id
      AND j.order_key=h.work AND j.model=p.model AND j.model_id=price.model_id
    LEFT JOIN sobol_control_activations a ON a.id=j.activation AND a.branch=h.branch AND a.generation+1=p.generation
    LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread AND a.id IS NOT NULL
    WHERE h.branch=? AND h.action='reserve' AND h.rev<=? ORDER BY h.rev`,revision,branch,revision);
  const usage:PacerUsage[]=[];
  for(const f of facts){
    if(!f.activation||!f.order_id||!f.run||typeof f.instance!=="string"||typeof f.model!=="string"||
       nativeSelectionId({instanceId:f.instance,model:f.model})!==f.model_id||
       !count(f.started)||!count(f.generation))return null;
    const pending=f.spend===null;
    const amount:unknown=JSON.parse(String(pending?f.hold:f.spend));
    if(!validAmount(amount))return null;
    let inputTokens:number|null=null,outputTokens:number|null=null;
    if(!pending){
      const pair:unknown=JSON.parse(String(f.settlement));
      if(!Array.isArray(pair)||pair.length!==2||!count(pair[0])||!count(pair[1])||
          pair[0]>Number(f.max_input)||pair[1]>Number(f.max_output)||
          (amount.tokens!==null&&amount.tokens!==pair[0]+pair[1])||
          (amount.money&&amount.money.minorUnits!==pair[0]*Number(f.input_rate)+pair[1]*Number(f.output_rate)))return null;
      inputTokens=pair[0];outputTokens=pair[1];
    }
    const selection:unknown=typeof f.selection==="string"?JSON.parse(f.selection):null;
    const effort=record(selection)&&selection.instanceId===f.instance&&selection.model===f.model?
      measuredEffort(selection):null;
    usage.push({branch,started:f.started,accountId:String(f.account),goalId:String(f.order_id),
      attempt:String(f.attempt),logicalId:String(f.logical_id),turnAttempt:String(f.turn_attempt),
      runId:String(f.run),sessionId:String(f.session_id),instanceId:String(f.instance),modelId:String(f.model_id),
      effort,generation:f.generation,pending,inputTokens,outputTokens,
      ...(isHermesInstance(f.instance)?{managedContextDigest:measuredHermesContext(selection,String(f.model_id))}:{}),
      cachedInputTokens:cached(f.turn_usage,inputTokens,outputTokens),amount});
  }
  return usage;
}

export type OfficePacerPolicy = {
  nowMs?:number;
  routes?:readonly PacerRoute[];
  pools?:readonly PacerPool[];
  work?:readonly PacerWork[];
  reserveBps?:number;
  measured?:{branch:string;revision:number;usage:PacerUsage[]|null};
};

// Called inside the authenticated owner facade on its authorized branch graph.
// Never infer completion from an ended run or an arbitrary number of plan items.
export function* forecastForOffice(g:Graph,commitSeq:number,policy:OfficePacerPolicy={},dispatch?:RouteBatch){
  const usage=policy.measured?.branch===g.branch && policy.measured.revision===g.at?policy.measured.usage:
    yield* readPacerUsage(g.branch,g.at);
  const reviews=yield* officeReviewState(g,commitSeq);
  const wallets=officeAccounts(g);
  const accounts=wallets.map(w=>({...w,key:instanceId(g.namespace,w.key)}));
  const accountByKey=new Map(wallets.map((w,index)=>[w.key,accounts[index]!]));
  const work=new Map(policy.work?.map(v=>[v.id,v]));
  const models=new Map(policy.routes?.map(r=>[r.id,r.modelId]));
  const goals:Array<Parameters<typeof forecastPortfolio>[0]["goals"][number]>=[];
  for(const node of g.nodes.values()){
    if(node.kind!=="order")continue;
    const id=instanceId(g.namespace,node.key);
    // Keep all physical usage, occupied seats and wallet holds at the
    // branch cut, even when dispatching only one order from the queue.
    if(dispatch && !dispatch.has(id))continue;
    let account=null;
    try{account=accountByKey.get(dispatchAccount(g,node.key,wallets).key)??null;}
    catch(error){if(!(error instanceof OfficeFault&&error.code==="INSUFFICIENT_BUDGET"))throw error;}
    let parent=node.parent===null?null:g.nodes.get(node.parent);
    while(parent&&parent.kind!=="organization")parent=parent.parent===null?null:g.nodes.get(parent.parent);
    const authored:unknown=node.text?.startsWith('{"officeV1":')?JSON.parse(node.text).officeV1:null;
    const priority=record(authored)?authored.priority:null;
    const deadlineMs=record(authored)&&validGoalDeadline(authored.deadlineMs)?authored.deadlineMs:null;
    const goal=work.get(id)??{id,remaining:null,routeIds:[]};
    const remaining=reviews.accepted.has(node.key)?0:goal.remaining===0?null:goal.remaining;
    const fixed=dispatch?.get(id);
    const routeIds=fixed==null?goal.routeIds:goal.routeIds.filter(r=>models.get(r)===fixed);
    goals.push({...goal,routeIds,remaining,deadlineMs,houseId:parent?instanceId(g.namespace,parent.key):null,account,
      priority:priority==="urgent"||priority==="high"||priority==="low"?priority:"normal" as const});
  }
  return {...forecastPortfolio({branch:g.branch,nowMs:policy.nowMs??Date.now(),accounts,goals,usage,
    routes:policy.routes??[],pools:policy.pools??[],reserveBps:policy.reserveBps??0},dispatch?"dispatch":"forecast"),commitSeq,reviews};
}

type Exam = {
  modelId:string; role:string; status:string; memberId:string;
  producerWorkOrderId?:string;
  reviewerWorkOrderIds?:readonly string[];
};
function estimateEpisode(byGoal:ReadonlyMap<string,PacerUsage[]>,exam:Exam,profile:OwnerProfile,
    poolByModel:ReadonlyMap<string,string>):PacerRoute["estimate"] {
  const producer=exam.producerWorkOrderId,reviewers=exam.reviewerWorkOrderIds;
  if(!producer || !reviewers || reviewers.length<2 ||
     new Set([producer,...reviewers]).size!==reviewers.length+1)return null;
  let inputTokens=0,outputTokens=0,wallTimeMs=0,requests=0;
  let currency:string|undefined,minorUnits=0,priced=true;
  const metered=new Map<string,MeteredPart>();
  for(const id of [producer,...reviewers]){
    const charges=byGoal.get(id);
    if(!charges?.length)return null;
    for(const c of charges){
      if(c.pending || c.inputTokens===null||c.outputTokens===null||c.amount.wallTimeMs===null)return null;
      if(id===producer&&(profile.modelId!==c.modelId||profile.effort!==c.effort||profile.instanceId!==c.instanceId||
        (profile.harness==="hermes"&&(!c.managedContextDigest||c.managedContextDigest!==profile.qualification?.contextDigest))))return null;
      if(!c.amount.money)priced=false;
      else{
        currency??=c.amount.money.currency;
        if(currency!==c.amount.money.currency)return null;
        minorUnits+=c.amount.money.minorUnits;
      }
      // Do not transfer a retired reviewer's measured cost to the producer.
      const poolId=poolByModel.get(c.modelId);
      if(!poolId)return null;
      const part=metered.get(c.modelId)??{modelId:c.modelId,poolId,inputTokens:0,outputTokens:0,
        requests:0,wallTimeMs:0,observedMinorUnits:0};
      part.requests++;part.wallTimeMs+=c.amount.wallTimeMs;
      part.observedMinorUnits+=c.amount.money?.minorUnits??0;
      part.inputTokens+=c.inputTokens;part.outputTokens+=c.outputTokens;metered.set(c.modelId,part);
      inputTokens+=c.inputTokens;outputTokens+=c.outputTokens;wallTimeMs+=c.amount.wallTimeMs;requests++;
    }
  }
  // One reviewed episode is a planning analogue. Surface a stress case of a
  // second full episode, without claiming a calibrated success probability.
  return {inputTokens,outputTokens,wallTimeMs,requests,acceptanceBps:10_000,uncertaintyBps:10_000,
    metered:[...metered.values()],observedMoney:priced&&currency?{currency,minorUnits}:null};
}

// Inputs are already authenticated by the owner facade. Native catalog, verified
// grades and physical settlement are independent requirements for a usable route.
export function* officeForecastPolicy(g:Graph,profiles:readonly OwnerProfile[],exams:readonly Exam[],
    providers:readonly ServerProvider[],nowMs:number,tuning:ResourcePolicy=readResourcePolicy()):Program<OfficePacerPolicy>{
  const usage=yield* readPacerUsage(g.branch,g.at);
  const history=new Map<string,PacerUsage[]>();
  for(const c of usage??[]){
    const records=history.get(c.goalId)??[];
    records.push(c);history.set(c.goalId,records);
  }
  const catalog=nativeSelectionCatalog(providers);
  const pools=new Map<string,PacerPool>();
  const poolFor=new Map<string,string>();
  const drivers=new Map<string,string>();
  // All installed Hermes profiles share one gateway. Keep the actual instance
  // on evidence and grades, grouping only capacity and physical liabilities.
  const primary="sobol-hermes";
  const endpoint=(id:string)=>isHermesInstance(id)?primary:id;
  const groups=new Map<string,ServerProvider[]>();
  for(const provider of providers){
    drivers.set(provider.instanceId,provider.driver);
    const key=endpoint(provider.instanceId);
    const group=groups.get(key)??[];
    group.push(provider);groups.set(key,group);
  }
  for(const [key,group] of groups){
    const configured=tuning.providers?.get(key);
    const id=configured?.id??key;
    const models=group.flatMap(provider=>profiles.filter(p=>p.instanceId===provider.instanceId).map(p=>({
      slug:p.model,modelId:p.modelId,providerId:provider.models.find(m=>m.slug===p.model)?.subProvider??key
    })));
    if(!models.length)continue;
    // Include withdrawn profiles. A held turn occupies one seat even if more
    // than one physical request within it is awaiting settlement.
    const facts=usage?.filter(c=>endpoint(c.instanceId)===key)??null;
    const defaults={id,seats:1,occupied:new Set(facts?.filter(c=>c.pending).map(c=>c.turnAttempt)).size,
      reserveSeats:0,usageModelIds:[...new Set(facts?.map(c=>c.modelId))]};
    const snapshots=group.flatMap(p=>p.usageLimits?[p.usageLimits]:[]);
    const limits=snapshots[0];
    // ACP discovery does not disclose billing. Only an explicit owner window
    // and measured prices can support a local planning ceiling in its absence.
    // A provider snapshot (including stale or unavailable) always takes priority.
    const api=group.every(p=>p.auth.type==="api");
    const owner=key===primary&&!api&&!!tuning.allowances?.get(primary)?.windows.length&&
      group.every(p=>p.driver==="acpRegistry"&&p.auth.type===undefined);
    const base:PacerPool=limits?
      quotaPool(defaults,limits,{reserveBps:tuning.quotaReserveBps??0,maxAgeMs:tuning.maxAgeMs??0},models):
      {...defaults,kind:owner?"owner":"api",limits:[],telemetryUnknown:!api&&!owner};
    const normalized=facts?.map(c=>c.instanceId===key?c:{...c,instanceId:key})??null;
    const measured=configured??constrainProvider(base,tuning,normalized,nowMs);
    const conflict=key===primary&&(
      [...tuning.providers?.keys()??[],...tuning.allowances?.keys()??[]].some(k=>k!==primary&&isHermesInstance(k))||
      snapshots.some(s=>JSON.stringify(s)!==JSON.stringify(limits)));
    const pool=conflict?{...measured,telemetryUnknown:true}:measured;
    const prior=pools.get(id);
    if(prior&&prior!==pool)throw new Error("Ambiguous shared provider pool.");
    pools.set(id,pool);
    for(const provider of group)poolFor.set(provider.instanceId,id);
  }
  const poolByModel=new Map<string,string>();
  for(const p of profiles){
    const poolId=poolFor.get(p.instanceId);
    if(poolId&&catalog.get(p.modelId)?.instanceId===p.instanceId)poolByModel.set(p.modelId,poolId);
  }
  const routes=new Map<string,PacerRoute>();
  const work:PacerWork[]=[];
  const grades=new Map<string,Exam[]>();
  for(const exam of exams){
    const list=grades.get(exam.memberId)??[];list.push(exam);grades.set(exam.memberId,list);
  }
  const byModel=new Map(profiles.map(p=>[p.modelId,p]));
  for(const node of g.nodes.values()){
    if(node.kind!=="order")continue;
    const id=instanceId(g.namespace,node.key);
    const member=reviewWorker(g,node);
    if(member?.kind!=="matryoshka" || member.state==="inactive")continue;
    const fields:unknown=member.text?.startsWith('{"officeV1":')?JSON.parse(member.text).officeV1:null;
    if(!record(fields)||fields.inactive||!record(fields.definitionRef))continue;
    const role=fields.role==="guardian"?"keeper":fields.role==="advisor"?"advisor":
      fields.role==="worker"&&typeof fields.definitionRef.id==="string"?
        fields.definitionRef.id.replace(/^sobol\.role\./,""):null;
    const memberId=instanceId(g.namespace,member.key);
    const current=officeEntityModel(g,node.key);
    const routeIds:string[]=[];
    const memberGrades=grades.get(memberId)??[];
    for(const exam of memberGrades){
      if(exam.role!==role || (exam.status==="NOT_RUN"&&current!==exam.modelId))continue;
      const p=byModel.get(exam.modelId);
      if(!p)continue;
      const routeId=memberId+"/"+p.modelId;
      if(!routes.has(routeId)){
        const selected=catalog.get(p.modelId),poolId=poolFor.get(p.instanceId);
        const driver=drivers.get(p.instanceId);
        const matchingHarness=p.harness==="hermes"?driver==="acpRegistry"&&isHermesInstance(p.instanceId):driver==="opencode";
        const qualified=exam.status==="PASS"&&matchingHarness&&memberGrades.filter(x=>x.modelId===p.modelId).length===1;
        routes.set(routeId,{id:routeId,modelId:p.modelId,harness:p.harness,effort:p.effort,
          poolId:poolId??p.instanceId,qualified,permitted:!!selected,available:!!poolId&&!!selected&&
          selected.instanceId===p.instanceId&&selected.model===p.model,
          estimate:qualified?estimateEpisode(history,exam,p,poolByModel):null});
      }
      routeIds.push(routeId);
    }
    work.push({id,remaining:1,critical:role==="BA"||role==="TA",routeIds,
      currentRouteId:current?memberId+"/"+current:null});
  }
  return {nowMs,work,routes:[...routes.values()],pools:[...pools.values()],reserveBps:tuning.reserveBps??0,
    measured:{branch:g.branch,revision:g.at,usage}};
}
