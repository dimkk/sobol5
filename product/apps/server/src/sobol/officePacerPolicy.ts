import { isRecord, readPrivateRecord } from "./intent.ts";
import type { PacerPool, PacerUsage } from "./officePacer.ts";

const metrics=["requests","tokens","wallTimeMs"] as const;
type Window={hours:number}&Partial<Record<typeof metrics[number],number>>;
type Allowance={seats:number;reserveSeats:number;windows:Window[]};
export type ResourcePolicy={
  providers?:ReadonlyMap<string,PacerPool>;
  reserveBps?:number;
  maxAgeMs?:number;
  quotaReserveBps?:number;
  allowances?:ReadonlyMap<string,Allowance>;
  invalid?:boolean;
};
const count=(n:unknown):n is number=>typeof n==="number"&&Number.isSafeInteger(n)&&n>=0;
const only=(o:Record<string,unknown>,keys:string[])=>Object.keys(o).every(k=>keys.includes(k));

// The installation can add planning ceilings. It cannot supply observations,
// prices, permissions, profile grades or a claim that a gateway is free.
export function readResourcePolicy(path=process.env.SOBOL_PACER_POLICY):ResourcePolicy{
  if(path===undefined)return {};
  const invalid={invalid:true};
  let raw:unknown;
  try{raw=readPrivateRecord(path);}
  catch(error){return isRecord(error)&&error.code==="ENOENT"?{}:invalid;}
  if(!isRecord(raw)||!only(raw,["version","reserveBps","quotaReserveBps","maxAgeMs","providers"])||
      raw.version!==1||!count(raw.reserveBps)||raw.reserveBps>10000||!count(raw.quotaReserveBps)||
      raw.quotaReserveBps>10000||!count(raw.maxAgeMs)||!Array.isArray(raw.providers))return invalid;
  const allowances=new Map<string,Allowance>();
  for(const p of raw.providers){
    if(!isRecord(p)||!only(p,["instanceId","seats","reserveSeats","windows"])||
        typeof p.instanceId!=="string"||!p.instanceId.trim()||allowances.has(p.instanceId)||
        !count(p.seats)||!count(p.reserveSeats)||p.reserveSeats>p.seats||!Array.isArray(p.windows))return invalid;
    const windows:Window[]=[];
    for(const entry of p.windows){
      if(!isRecord(entry)||!only(entry,["hours",...metrics])||!count(entry.hours)||
         ![1,3,6,12].includes(entry.hours)||windows.some(w=>w.hours===entry.hours)||
         !metrics.some(m=>m in entry))return invalid;
      const window:Window={hours:entry.hours};
      for(const metric of metrics)if(metric in entry){
        const n=entry[metric];
        if(!count(n))return invalid;
        window[metric]=n;
      }
      windows.push(window);
    }
    allowances.set(p.instanceId,{seats:p.seats,reserveSeats:p.reserveSeats,windows});
  }
  return {allowances,reserveBps:raw.reserveBps,maxAgeMs:raw.maxAgeMs,quotaReserveBps:raw.quotaReserveBps};
}

export function constrainProvider(pool:PacerPool,policy:ResourcePolicy,usage:readonly PacerUsage[]|null,nowMs:number):PacerPool{
  if(policy.invalid)return {...pool,telemetryUnknown:true};
  const allowance=policy.allowances?.get(pool.id);
  if(!allowance)return pool;
  const limits=[...pool.limits];
  const facts=usage?.filter(c=>c.instanceId===pool.id);
  const unknown={...pool,telemetryUnknown:true};
  if(!facts||facts.some(c=>!count(c.started)||c.started>nowMs))return unknown;
  for(const window of allowance.windows){
    const from=nowMs-window.hours*3600000;
    for(const metric of metrics){
      const limit=window[metric];
      if(limit===undefined)continue;
      const id="owner."+window.hours+"h."+metric;
      if(limits.some(l=>l.id===id))return unknown;
      let used=0,committed=0;
      for(const c of facts){
        // A pending physical liability survives the end of a rolling window.
        if(!c.pending&&c.started<=from)continue;
        const n=metric==="requests"?1:metric==="tokens"&&!c.pending&&c.inputTokens!==null&&c.outputTokens!==null?
          c.inputTokens+c.outputTokens:c.amount[metric];
        if(!count(n))return unknown;
        if(c.pending)committed+=n;
        else used+=n;
      }
      if(!count(used)||!count(committed))return unknown;
      const reserve=Number((BigInt(limit)*BigInt(policy.reserveBps??0)+9999n)/10000n);
      limits.push({id,metric,limit,used,committed,reserve,checkedAt:nowMs,maxAgeMs:0,resetAt:null});
    }
  }
  return {...pool,seats:allowance.seats,reserveSeats:allowance.reserveSeats,limits};
}
