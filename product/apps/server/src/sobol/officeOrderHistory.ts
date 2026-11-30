import { newOfficeId } from "./officePlatform.ts";
import { historicalOrgGraph } from "./orgTime.ts";
import {officeRecordedAt, hash, rows, type Program } from "./officeAuthority.ts";

type State="ready"|"running"|"completed"|"failed"|"paused"|"unknown";
export type OrderObservation={
  state:State; thread:string; modelId:string; nativeSession:string|null; tokens:number|null;
  evidence:{id:string;digest:string}; seq:number
};
const publicId=(s:unknown)=>typeof s==="string" && /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/.test(s)?s:null;

export function* observeNativeOrder(thread:string,state:State,tokens:number|null=null):Program<void>{
  const [job]=yield* rows(`SELECT j.thread,j.order_key,j.order_id,j.run,j.attempt,j.model_id,j.native_session,a.branch,b.generation,
    (SELECT policy FROM sobol_control_authority WHERE singleton=1) AS policy
    FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
    JOIN sobol_control_branches b ON b.branch=a.branch WHERE j.thread=?`,thread);
  if(!job)return;
  const body={state,thread,modelId:String(job.model_id),nativeSession:publicId(job.native_session),tokens,
    run:job.run,attempt:job.attempt,workOrder:job.order_id};
  const digest="sha256:"+hash(body),branch=String(job.branch),key=String(job.order_key);
  const [old]=yield* rows("SELECT digest FROM sobol_control_native_observations WHERE thread=? ORDER BY seq DESC LIMIT 1",thread);
  if(old?.digest===digest)return;
  const g=yield* historicalOrgGraph(branch), id=newOfficeId();
  const [commit]=yield* rows(`INSERT INTO sobol_control_commits(branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,?,?,?,'native-writer',?,?,?,'native.order',?,'workOrder.changed') RETURNING seq`,
    branch,g.at,Number(job.generation),Number(job.policy),(yield* officeRecordedAt()),id,id,digest,key);
  yield* rows("INSERT INTO sobol_control_native_observations VALUES(?,?,?,?,?,?)",
    Number(commit!.seq),thread,branch,key,digest,JSON.stringify(body));
}
export function* orderObservationsAt(branch:string,cut:number):Program<Map<string,OrderObservation>>{
  const out=new Map<string,OrderObservation>();
  if(!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_observations'")).length)return out;
  const points=yield* rows(`SELECT o.* FROM sobol_control_native_observations o JOIN
    (SELECT subject,MAX(seq) AS seq FROM sobol_control_native_observations WHERE branch=? AND seq<=? GROUP BY subject) p
    ON o.seq=p.seq`,branch,cut);
  for(const p of points) out.set(String(p.subject),{...JSON.parse(String(p.body)),seq:Number(p.seq),
    evidence:{id:"native."+p.seq,digest:String(p.digest)}});
  return out;
}
