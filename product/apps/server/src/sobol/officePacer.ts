import type { ServerProviderUsageLimits } from "@t3tools/contracts";
import type { OwnerOverview, SobolInput } from "@t3tools/contracts/sobol-office";

// All inputs come from one authorized read point. A recommendation carries no
// admission rights and running this calculation cannot release a reservation.
type Amount = SobolInput<"budget.allocate">["args"]["amount"];
type Rates = { inputTokenMinorUnits:number; outputTokenMinorUnits:number };
type Wallet = {
  key:string; branch:string; limit:Amount; reserved:Amount; spent:Amount;
  inputRate:number; outputRate:number; modelRates?:Readonly<Record<string,Rates>>;
};
type Metric = "tokens"|"requests"|"minorUnits"|"quotaBps"|"cpuMs"|"gpuMs"|"wallTimeMs";
type Limit = {
  id:string; metric:Metric; currency?:string; limit:number; used:number; committed:number;
  reserve:number; checkedAt:number; maxAgeMs:number; resetAt:number|null;
  modelIds?:readonly string[];
};
export type PacerPool = {
  id:string; kind:"subscription"|"api"|"local"|"free"|"owner";
  seats:number; occupied:number; reserveSeats:number; limits:readonly Limit[];
  telemetryUnknown?:boolean;
  // Metered profiles that may no longer be present in the live route catalog.
  usageModelIds?:readonly string[];
};
// Estimate the entire episode per work unit, including review, failed attempts,
// corrections and time. p(accept) converts that episode to cost per accepted unit.
export type MeteredPart = {
  modelId:string; poolId:string; inputTokens:number; outputTokens:number;
  requests:number; wallTimeMs:number; observedMinorUnits:number;
};
type Estimate = {
  observedMoney?:Amount["money"];
  metered?:readonly MeteredPart[];
  inputTokens:number; outputTokens:number; wallTimeMs:number; requests:number;
  acceptanceBps:number; uncertaintyBps:number; quotaBps?:number; gpuMs?:number; cpuMs?:number;
};
export type PacerRoute = {
  id:string; modelId:string; harness:"opencode"|"hermes"; effort:string; poolId:string;
  qualified:boolean; permitted:boolean; available:boolean; estimate:Estimate|null;
};
export type PacerWork = {
  id:string; remaining:number|null; deadlineMs?:number|null; routeIds:readonly string[];
  critical?:boolean; currentRouteId?:string|null;
};
type Goal = PacerWork & {
  account:Wallet|null; houseId:string|null; priority:"low"|"normal"|"high"|"urgent";
};
export type PacerUsage = {
  branch:string; accountId:string; goalId:string; started:number;
  attempt:string; logicalId:string; turnAttempt:string; runId:string; sessionId:string;
  instanceId:string; modelId:string; effort:string|null; generation:number;
  managedContextDigest?:string|null;
  inputTokens:number|null; outputTokens:number|null; cachedInputTokens:number|null;
  amount:Amount; pending:boolean;
};
type Proposal = {
  nowMs:number; branch:string; goals:readonly Goal[]; routes:readonly PacerRoute[];
  pools:readonly PacerPool[]; usage:readonly PacerUsage[]|null;
  // Retained globally for review/recovery, independently of any per-pool holds.
  reserveBps?:number;
  accounts?:readonly Wallet[];
};
const BPS = 10_000;
const hour = 3_600_000;
const count = (value:unknown):value is number =>
  typeof value==="number" && Number.isSafeInteger(value) && value>=0;

export function usageWindows(usage:readonly PacerUsage[]|null, nowMs:number) {
  return [1,3,6,12].map(hours=>{
    const window=usage?.filter(u=>u.started>nowMs-hours*hour && u.started<=nowMs);
    const sum=(key:"inputTokens"|"outputTokens"|"cachedInputTokens")=>{
      let n=0;
      if(!window)return null;
      for(const row of window){
        const value=row[key];
        if(!count(value) || !count(n+=value))return null;
      }
      return n;
    };
    return {hours, requests:window?.length??null, pending:window?.filter(u=>u.pending).length??null,
      inputTokens:sum("inputTokens"),outputTokens:sum("outputTokens"),
      cachedInputTokens:sum("cachedInputTokens")};
  });
}

export function quotaPool(pool: Omit<PacerPool,"kind"|"limits">,
    snapshot:ServerProviderUsageLimits|undefined, policy:{reserveBps:number;maxAgeMs:number},
    models:readonly {modelId:string;slug:string;providerId:string}[]):PacerPool {
  const limits:Limit[]=[];
  let unknown=!snapshot || !!snapshot.unavailable || !!snapshot.needsUsageAccess ||
    !!snapshot.zeroSpendCap || !snapshot.windows.length;
  for(const window of snapshot?.windows??[]){
    const modelIds=models.filter(m=>(!window.modelIds || window.modelIds.includes(m.slug)) &&
      (!window.providerIds || window.providerIds.includes(m.providerId))).map(m=>m.modelId);
    if(!modelIds.length)continue;
    if(!count(policy.reserveBps)||!Number.isFinite(window.usedPercent)||
       window.usedPercent<0||window.usedPercent>100)unknown=true;
    limits.push({id:window.id,metric:"quotaBps",modelIds,limit:BPS,used:Math.ceil(window.usedPercent*100),
      committed:0,reserve:policy.reserveBps,checkedAt:Date.parse(snapshot!.checkedAt),
      maxAgeMs:policy.maxAgeMs,resetAt:window.resetsAt?Date.parse(window.resetsAt):null});
  }
  return {...pool,kind:"subscription",limits,telemetryUnknown:unknown};
}

function balance(w:Wallet) {
  function subtract(limit:number|null,spent:number|null,reserved:number|null) {
    if(limit===null&&spent===null&&reserved===null)return null;
    if(!count(limit)||!count(spent)||!count(reserved)||!count(limit-spent-reserved))
      throw new Error("Unreconciled wallet.");
    return limit-spent-reserved;
  }
  const {limit,spent,reserved}=w;
  if(limit.money?.currency!==spent.money?.currency||limit.money?.currency!==reserved.money?.currency)
    throw new Error("Inconsistent wallet currency.");
  return {
    money:limit.money?{currency:limit.money.currency,
      minorUnits:subtract(limit.money.minorUnits,spent.money!.minorUnits,reserved.money!.minorUnits)!}:null,
    tokens:subtract(limit.tokens,spent.tokens,reserved.tokens),
    wallTimeMs:subtract(limit.wallTimeMs,spent.wallTimeMs,reserved.wallTimeMs),
  };
}

function costs(w:Wallet,route:PacerRoute,remaining:number) {
  const e=route.estimate;
  if(!e || ![e.inputTokens,e.outputTokens,e.wallTimeMs,e.requests,e.acceptanceBps,e.uncertaintyBps,
      e.quotaBps??0,e.gpuMs??0,e.cpuMs??0].every(count) || !e.requests || !e.wallTimeMs ||
      !e.acceptanceBps || e.acceptanceBps>BPS || e.uncertaintyBps>BPS ||
      !count(remaining) || !remaining)return null;
  if(e.observedMoney!==undefined&&e.observedMoney?.currency!==w.limit.money?.currency)return null;
  // Reprice producer and review calls using the target wallet. Historical
  // payment is a floor for the stress case, never a second invoice.
  const parts=e.metered??[{modelId:route.modelId,poolId:route.poolId,inputTokens:e.inputTokens,
    outputTokens:e.outputTokens,requests:e.requests,wallTimeMs:e.wallTimeMs,
    observedMinorUnits:e.observedMoney?.minorUnits??0}];
  if(!parts.some(p=>p.modelId===route.modelId&&p.poolId===route.poolId))return null;
  let money=0,input=0,output=0,requests=0,elapsed=0,paid=0;
  const prices=new Map<MeteredPart,number>();
  for(const part of parts){
    const rate=w.modelRates?.[part.modelId];
    const inputRate=rate?.inputTokenMinorUnits??w.inputRate,outputRate=rate?.outputTokenMinorUnits??w.outputRate;
    if(!part.poolId||!part.modelId||!part.requests||![inputRate,outputRate,part.inputTokens,part.outputTokens,
        part.requests,part.wallTimeMs,part.observedMinorUnits].every(count))return null;
    const price=part.inputTokens*inputRate+part.outputTokens*outputRate;
    prices.set(part,price);
    money+=price;input+=part.inputTokens;output+=part.outputTokens;
    requests+=part.requests;elapsed+=part.wallTimeMs;paid+=part.observedMinorUnits;
  }
  const observed=e.observedMoney?.minorUnits??money;
  if(input!==e.inputTokens||output!==e.outputTokens||requests!==e.requests||elapsed!==e.wallTimeMs||
    (e.observedMoney&&paid!==observed)||![money,observed,input+output,paid].every(count))return null;
  function scale(ratio:number,price:number,usage:Pick<Estimate,"requests"|"inputTokens"|"outputTokens"|"wallTimeMs"|
    "cpuMs"|"gpuMs"|"quotaBps">) {
    const units=(n:number)=>{
      const numerator=BigInt(n)*BigInt(remaining)*BigInt(ratio);
      return Number((numerator+BigInt(e!.acceptanceBps-1))/BigInt(e!.acceptanceBps));
    };
    return {requests:units(usage.requests),tokens:units(usage.inputTokens+usage.outputTokens),
      wallTimeMs:units(usage.wallTimeMs),minorUnits:units(price),
      cpuMs:usage.cpuMs===undefined?null:units(usage.cpuMs),gpuMs:usage.gpuMs===undefined?null:units(usage.gpuMs),
      quotaBps:usage.quotaBps===undefined?null:units(usage.quotaBps)};
  }
  const high=scale(BPS+e.uncertaintyBps,Math.max(money,observed),e);
  if(!Object.values(high).every(v=>v===null||count(v)))return null;
  // The wallet pays the whole episode once. Provider ceilings apply only to
  // matching calls. Sum aliases before rounding, never infer a share of an
  // aggregate subscription quota or accelerator observation.
  const poolIds=new Set(parts.map(p=>p.poolId));
  function windowCost(poolId:string,limit:Limit){
    const selected=parts.filter(p=>p.poolId===poolId&&(!limit.modelIds||limit.modelIds.includes(p.modelId)));
    if(!selected.length)return undefined;
    if(selected.length===parts.length)return high[limit.metric];
    const usage={inputTokens:0,outputTokens:0,requests:0,wallTimeMs:0};
    let price=0,observed=0;
    for(const part of selected){
      usage.inputTokens+=part.inputTokens;usage.outputTokens+=part.outputTokens;
      usage.requests+=part.requests;usage.wallTimeMs+=part.wallTimeMs;
      price+=prices.get(part)!;observed+=part.observedMinorUnits;
    }
    return scale(BPS+e!.uncertaintyBps,Math.max(price,observed),usage)[limit.metric];
  }
  return {low:scale(Math.max(e.acceptanceBps,BPS-e.uncertaintyBps),money,e),high,poolIds,windowCost};
}
type Cost = NonNullable<ReturnType<typeof costs>>["high"];

function unique<T extends {id:string}>(values:readonly T[]) {
  const map=new Map(values.map(v=>[v.id,v]));
  if(map.size!==values.length)throw new Error("Ambiguous resource identity.");
  return map;
}

function peakRate(limit:Limit,poolUsage:readonly PacerUsage[]|null,nowMs:number) {
  if(!poolUsage || !["requests","tokens","minorUnits","wallTimeMs"].includes(limit.metric))return null;
  let peak=0;
  for(const hours of [1,3,6,12]){
    let used=0;
    for(const u of poolUsage){
      if(u.started<=nowMs-hours*hour || u.started>nowMs || (limit.modelIds&&!limit.modelIds.includes(u.modelId)))continue;
      if(u.pending)return null;
      const n=limit.metric==="requests"?1:limit.metric==="tokens"?
        (u.inputTokens===null||u.outputTokens===null?null:u.inputTokens+u.outputTokens):
        limit.metric==="minorUnits"?(u.amount.money&&u.amount.money.currency===limit.currency?u.amount.money.minorUnits:null):
        u.amount.wallTimeMs;
      if(!count(n)||!count(used+=n))return null;
    }
    peak=Math.max(peak,used/hours);
  }
  return peak;
}
function depletion(peak:number|null|undefined,nowMs:number,available:number) {
  const at=peak?nowMs+Math.floor(Math.max(0,available)*hour/peak):null;
  return count(at)?at:null;
}

export function missesDeadline(deadlineMs:number|null|undefined,nowMs:number,elapsedMs:number) {
  return deadlineMs!=null && elapsedMs>deadlineMs-nowMs;
}

export function forecastPortfolio(input:Proposal,mode:"forecast"|"dispatch"="forecast") {
  const {nowMs,branch,goals}=input;
  const reserve=input.reserveBps??0;
  if(!count(nowMs)||!count(reserve)||reserve>BPS)throw new Error("Invalid policy cut.");
  const routes=unique(input.routes),pools=unique(input.pools);
  unique(goals);
  const wallets=new Map<string,Wallet>();
  for(const w of [...input.accounts??[],...goals.map(goal=>goal.account)]){
    if(!w)continue;
    if(w.branch!==branch)throw new Error("Foreign wallet.");
    const prior=wallets.get(w.key);
    if(prior && prior!==w && JSON.stringify(prior)!==JSON.stringify(w))throw new Error("Conflicting wallet.");
    wallets.set(w.key,w);
  }
  const accounts=[...wallets.values()].map(w=>({id:w.key,limit:w.limit,spent:w.spent,
    reserved:w.reserved,available:balance(w)}));
  const headroom=new Map(accounts.map(a=>[a.id,a.available]));
  const usage=input.usage?.filter(u=>u.branch===branch)??null;
  if(usage && new Set(usage.map(u=>u.attempt)).size!==usage.length)
    throw new Error("Duplicate physical attempt.");
  const usedSeats=new Map<PacerPool,number>(), allocated=new Map<Limit,number>();
  const commitments=new Map<string,Cost>();
  // Historical rates and pending work are invariant within this read cut.
  // Available capacity still changes after each proposed allocation.
  const unresolved=new Set(usage?.filter(u=>u.pending).map(u=>u.goalId));
  const rates=new Map<PacerPool,Map<Limit,number|null>>();
  for(const pool of pools.values()){
    unique(pool.limits);
    const modelIds=new Set(input.routes.filter(r=>r.poolId===pool.id).map(r=>r.modelId));
    for(const id of pool.usageModelIds??[])modelIds.add(id);
    const ambiguous=input.routes.some(r=>r.poolId!==pool.id&&modelIds.has(r.modelId));
    const observations=ambiguous?null:usage?.filter(u=>modelIds.has(u.modelId))??null;
    rates.set(pool,new Map(pool.limits.map(l=>[l,peakRate(l,observations,nowMs)])));
  }
  const assess=(goal:Goal)=>{
    const w=goal.account,remaining=goal.remaining;
    // The owner needs a visible missed target. At dispatch, still evaluate
    // every resource constraint and prefer an on-time route, then the fastest
    // permitted late route. Never turn a deadline into a revocation.
    const lateRank=(ms:number)=>missesDeadline(goal.deadlineMs,nowMs,ms) ? Math.max(ms,1) : 0;
    const pending=unresolved.has(goal.id);
    const resettable=new Set<string>();
    const allocations=new Map<string,{groups:PacerPool[];windows:{limit:Limit;required:number|null}[]}>();
    const check=(route:PacerRoute)=>{
      const pool=pools.get(route.poolId);
      const cost=w&&remaining?costs(w,route,remaining):null;
      const ids=cost?.poolIds??new Set([route.poolId]);
      const groups=[...ids].flatMap(id=>pools.has(id)?[pools.get(id)!]:[]);
      const windows=groups.flatMap(group=>group.limits.flatMap(limit=>{
        const required=cost?cost.windowCost(group.id,limit):
          (!limit.modelIds||limit.modelIds.includes(route.modelId)?null:undefined);
        return required===undefined?[]:[{group,limit,required}];
      }));
      const constraints=windows.map(({group,limit:l,required})=>{
        const remaining=l.limit-l.used-l.committed-(goal.critical?0:l.reserve)-(allocated.get(l)??0);
        const depletedAt=depletion(rates.get(group)?.get(l),nowMs,remaining);
        return {id:l.id,poolId:group.id,metric:l.metric,required,remaining,resetAt:l.resetAt,depletedAt};
      });
      function reason(){
        if(!route.permitted)return "forbidden";
        if(!route.qualified)return "unqualified";
        if(!usage)return "unknown-history";
        if(!route.available)return "offline";
        if(!w)return "unfunded";
        if(pending)return "reconcile";
        if(!cost)return "unknown-estimate";
        if(groups.length!==ids.size||groups.some(p=>p.telemetryUnknown||
          ![p.seats,p.occupied,p.reserveSeats].every(count)||(p.kind==="subscription"&&
          !windows.some(w=>w.group===p&&w.limit.metric==="quotaBps"))))return "unknown-telemetry";
        if(goal.deadlineMs!=null && (!count(goal.deadlineMs) ||
            (mode==="forecast" && missesDeadline(goal.deadlineMs,nowMs,cost.high.wallTimeMs))))return "deadline";
        const a=headroom.get(w.key)!;
        const assigned=commitments.get(w.key);
        if(groups.some(p=>p.kind==="owner")&&(!a.money||!route.estimate?.observedMoney))return "unknown-price";
        if(!a.money&&(cost.high.minorUnits>0||groups.some(p=>p.kind==="api")))return "unknown-price";
        for(const metric of ["tokens","minorUnits","wallTimeMs"] as const){
          const available=metric==="minorUnits"?a.money?.minorUnits:a[metric];
          const limit=metric==="minorUnits"?w.limit.money?.minorUnits:w.limit[metric];
          if(available==null||limit==null)continue;
          const protectedUnits=goal.critical?0:Number((BigInt(limit)*BigInt(reserve)+9999n)/10000n);
          if(cost.high[metric]>available-(assigned?.[metric]??0)-protectedUnits)return "budget";
        }
        // A stale second window must not look usable just because the first
        // window is exhausted. Validate the entire observation before ranking.
        for(const {limit:l,required} of windows){
          if(![l.limit,l.used,l.committed,l.reserve,l.checkedAt,l.maxAgeMs].every(count) ||
              l.checkedAt>nowMs || nowMs-l.checkedAt>l.maxAgeMs ||
              l.resetAt!==null&&(!count(l.resetAt)||l.resetAt<=nowMs) ||
              l.metric==="minorUnits"&&(!l.currency||l.currency!==a.money?.currency) ||
              !count(required))return "unknown-telemetry";
        }
        const blocked=windows.filter(({required},i)=>required!>constraints[i]!.remaining);
        if(blocked.length){
          // A reset may clear prior usage, never holds, reserved capacity or
          // commitments to higher-priority goals. Every shortfall must clear.
          if(blocked.every(({limit:l,required})=>l.resetAt!==null &&
              (goal.deadlineMs==null || l.resetAt<=goal.deadlineMs-cost.high.wallTimeMs) &&
              required!<=l.limit-l.committed-(goal.critical?0:l.reserve)-(allocated.get(l)??0)))
            resettable.add(route.id);
          return "limit";
        }
        for(const {depletedAt:at,resetAt} of constraints){
          if(at!==null && (resetAt===null||at<resetAt) && at-nowMs<cost.high.wallTimeMs)return "pace";
        }
        if(groups.some(p=>p.occupied+(usedSeats.get(p)??0)>=p.seats-(goal.critical?0:p.reserveSeats)))return "busy";
        allocations.set(route.id,{groups,windows});
        return null;
      }
      return {routeId:route.id,modelId:route.modelId,harness:route.harness,effort:route.effort,
        poolId:route.poolId,kind:pool?.kind??null,reason:reason(),low:cost?.low??null,high:cost?.high??null,
        acceptanceBps:route.estimate?.acceptanceBps??null,constraints};
    };
    const alternatives=[...new Set(goal.routeIds)].flatMap(id=>routes.has(id)?[check(routes.get(id)!)]:[]);
    const best=alternatives.filter(a=>a.reason===null).sort((a,b)=>
      lateRank(a.high!.wallTimeMs)-lateRank(b.high!.wallTimeMs) ||
      a.high!.minorUnits-b.high!.minorUnits || a.high!.wallTimeMs-b.high!.wallTimeMs ||
      b.acceptanceBps!-a.acceptanceBps! || a.high!.tokens-b.high!.tokens ||
      a.routeId.localeCompare(b.routeId,"en"))[0];
    const decision:OwnerOverview["goals"][number]["decision"]=remaining===0&&!pending?"complete":pending?"wait":
      !w?"escalate":best?(goal.currentRouteId&&goal.currentRouteId!==best.routeId?"switch":"continue"):
      !alternatives.length||alternatives.some(a=>a.reason?.startsWith("unknown"))?"unknown":
      alternatives.some(a=>a.reason==="busy"||resettable.has(a.routeId))?"wait":"escalate";
    return {best,alternatives,decision,allocations};
  };
  // Only break equal priority/deadline ties by scarcity. Profiles sharing one
  // producer can still differ in whether they need a scarce reviewer pool.
  // This pass has no side effects. Recheck after each higher-ranked allocation.
  const scarcity=new Map<Goal,number>();
  const choices=(goal:Goal)=>{
    if(goal.routeIds.length<2)return goal.routeIds.length || Infinity;
    let n=scarcity.get(goal);
    if(n===undefined){
      const viable=assess(goal).allocations.values();
      n=new Set(Array.from(viable,({groups})=>JSON.stringify(groups.map(p=>p.id).sort()))).size || Infinity;
      scarcity.set(goal,n);
    }
    return n;
  };
  const priority={low:0,normal:1,high:2,urgent:3};
  const ordered=[...goals].sort((a,b)=>Number(!!b.critical)-Number(!!a.critical)||
    priority[b.priority]-priority[a.priority]||
    (a.deadlineMs??Infinity)-(b.deadlineMs??Infinity)||choices(a)-choices(b)||a.id.localeCompare(b.id,"en"));
  const recommendations=ordered.map(goal=>{
    const {best,alternatives,decision,allocations}=assess(goal);
    const allocation=best?allocations.get(best.routeId):undefined;
    const w=goal.account,remaining=goal.remaining;
    if(best && w && allocation){
      // A shared gateway needs one seat per episode, not one per alias.
      for(const pool of allocation.groups)usedSeats.set(pool,(usedSeats.get(pool)??0)+1);
      const high=best.high!;
      for(const {limit,required} of allocation.windows)allocated.set(limit,(allocated.get(limit)??0)+required!);
      const assigned=commitments.get(w.key);
      commitments.set(w.key,{...high,minorUnits:high.minorUnits+(assigned?.minorUnits??0),
        tokens:high.tokens+(assigned?.tokens??0),wallTimeMs:high.wallTimeMs+(assigned?.wallTimeMs??0)});
    }
    return {id:goal.id,houseId:goal.houseId,accountId:w?.key??null,remaining,
      deadlineMs:goal.deadlineMs??null,decision,routeId:best?.routeId??null,alternatives};
  });
  return {branch,nowMs,accounts,goals:recommendations,windows:usageWindows(usage,nowMs)};
}
