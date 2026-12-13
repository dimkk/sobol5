import { isHermesInstance } from "./nativeModelSelection.ts";
import {createHash} from "node:crypto";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import {contains,fail,keyOf,rows,type Program} from "./officeAuthority.ts";
import {advisorExamGrant, parseAdvisorExam} from "./officeAdvisorExam.ts";
import {localFileWorkspace,localProducerWorkspace} from "./officeOwnerAllowance.ts";
import {nativeOfficeActor} from "./officeNativeAdmission.ts";
import {publishNative} from "./officeNativeHistory.ts";
import {officePlanAt} from "./officePlans.ts";
import {canonicalPlan,opaqueAttempt,planIdentifier} from "./planFormat.ts";
import {historicalOrgGraph,recordManagedPlan,type Graph,type OrgRow} from "./orgTime.ts";
import {execute} from "./orgRuntime.ts";
import {isRecord} from "./intent.ts";

const digest=(text:string)=>createHash("sha256").update(text).digest("hex");
const denied={allowed:false} as const;
type Snapshot={revision:number;digest:string|null;body:string|null};
const empty:Snapshot={revision:0,digest:null,body:null};
const snapshot=(r:OrgRow):Snapshot=>({revision:Number(r.revision),digest:r.digest===null?null:String(r.digest),body:r.body===null?null:String(r.body)});
const invalid=(message:string):never=>fail("EVIDENCE_INVALID",message);

function current(graph:Graph,orderKey:string):Snapshot {
  const order=graph.nodes.get(orderKey);
  if(order?.kind!=="order")return invalid("Missing managed plan producer.");
  const retained=officePlanAt(graph,order);
  if(!retained.planVersion)return empty;
  const body=canonicalPlan({steps:retained.steps.map(({text,verify})=>({text,verify}))});
  return {revision:retained.planVersion,digest:digest(body),body};
}

function* planEnrollment(job:OrgRow){
  const prompt=JSON.parse(String(job.prompt));
  const input=prompt?.reviewInput;
  if(!isRecord(input)||typeof input.path!=="string"||typeof input.oid!=="string"||typeof input.digest!=="string")return false;
  const [optIn]=yield* rows(`SELECT json_extract(response,'$.purpose') AS purpose,
      json_extract(response,'$.advisorExam') AS exam FROM sobol_control_input_imports
    WHERE json_extract(response,'$.purpose') IN ('managed-work-plan','advisor-qualification') AND json_extract(response,'$.workOrderId')=?
      AND json_extract(response,'$.reviewInputPath')=?
      AND EXISTS(SELECT 1 FROM json_each(response,'$.inputs') f WHERE json_extract(f.value,'$.path')=?
        AND json_extract(f.value,'$.oid')=? AND json_extract(f.value,'$.digest')=?)`,
    String(job.order_id),input.path,input.path,input.oid,input.digest);
  return optIn?.purpose==="advisor-qualification" ? parseAdvisorExam(JSON.parse(String(optIn.exam))) : !!optIn;
}

export function* managedPlanInput(job:OrgRow):Program<boolean>{
  return !!(yield* planEnrollment(job));
}

export function* managedProducer(job:OrgRow){
  const actor=yield* nativeOfficeActor(String(job.thread),String(job.instance),String(job.credential_id));
  if(!actor?.workOrder || actor.workOrder!==job.order_id)return invalid("Stale managed producer.");
  const graph=yield* historicalOrgGraph(String(job.branch));
  const enrollment=yield* planEnrollment(job);
  if(!enrollment)return invalid("Missing managed input.");
  if(typeof enrollment!=="boolean"){
    const examGrant=yield* advisorExamGrant(graph,String(job.order_key),actor.workOrder,enrollment);
    return {graph,examGrant};
  }
  const [d]=yield* rows("SELECT target,classes FROM sobol_control_delegate_bounds WHERE work=?",String(job.order_id));
  if(!d || !JSON.parse(String(d.classes)).includes("produce"))return invalid("A delegated producer grant is required.");
  const target=JSON.parse(String(d.target));
  if(target.organizationId!==job.org||target.branchId!==graph.branch||!target.rootId||target.extent!=="subtree"||
     !contains(graph,keyOf(graph,target.rootId),String(job.order_key)))return invalid("Producer is outside its delegated scope.");
  return {graph,examGrant:undefined};
}

export function* recordManagedPlanPost(job:OrgRow,attempt:string,session:string,kind:string,stamp:unknown):Program<void>{
  const root=kind==="primary" && session===job.native_session;
  if(!root || !(yield* managedPlanInput(job))){
    if(stamp!==undefined && stamp!==null)invalid("Unexpected managed plan stamp.");
    return;
  }
  if(!isRecord(stamp)||!planIdentifier(stamp.context))return invalid("Missing native plan context for this primary request.");
  const [captured]=yield* rows("SELECT revision,digest FROM sobol_control_plan_snapshots WHERE thread=? AND context=?",String(job.thread),stamp.context);
  if(!captured || stamp.revision!==captured.revision || stamp.digest!==captured.digest)
    return invalid("Physical request differs from its captured plan.");
  yield* rows("INSERT INTO sobol_control_native_plan_posts VALUES(?,?,?)",attempt,String(job.thread),stamp.context);
}

export function* nativeWorkPlan(bearer:string,b:Record<string,unknown>){
  if(!/^[0-9a-f]{64}$/.test(bearer)|| !planIdentifier(b.context)||!planIdentifier(b.rootSession)||
     b.sessionID!==b.rootSession || !opaqueAttempt(b.turnAttempt) || typeof b.model!=="string")return denied;
  const [job]=yield* rows(`SELECT j.*,a.branch,a.org,a.generation+1 AS generation FROM sobol_control_native_grants n
    JOIN sobol_control_native_orders j ON j.thread=n.thread AND j.attempt=n.turn_attempt
    JOIN sobol_control_activations a ON a.id=j.activation WHERE n.bearer_sha=? AND n.turn_attempt=?
    AND j.native_session=? AND j.model=?`,digest(bearer),b.turnAttempt,b.rootSession,b.model);
  if(!job)return denied;
  const enabled=yield* managedPlanInput(job);
  if(!enabled)return b.kind==="office.plan.capture"?{allowed:true,enabled:false}:denied;
  const {graph,examGrant}=yield* managedProducer(job),thread=String(job.thread);
  const [prior]=yield* rows("SELECT * FROM sobol_control_plan_snapshots WHERE thread=? AND context=?",thread,b.context);
  const live=current(graph,String(job.order_key));
  if(b.kind==="office.plan.capture"){
    const captured=prior?snapshot(prior):live;
    if(!prior)yield* rows("INSERT INTO sobol_control_plan_snapshots VALUES(?,?,?,?,?)",thread,b.context,captured.revision,captured.digest,captured.body);
    const already=yield* rows("SELECT 1 FROM sobol_control_plan_versions WHERE thread=? AND revision<=? LIMIT 1",thread,captured.revision);
    const workspace=b.workspaceTools===true && !isHermesInstance(job.instance) &&
      JSON.parse(String(job.prompt)).reviewInput.path==="goal.md"
      ? (examGrant ? localFileWorkspace(thread,true) : yield* localProducerWorkspace(String(job.order_id),thread)) : undefined;
    return {allowed:true,enabled:true,requiresPlan:!already.length,context:b.context,revision:captured.revision,digest:captured.digest,
      ...(workspace?{workspace}:{}),steps:captured.body?JSON.parse(captured.body).steps:[]};
  }
  if(!prior || !planIdentifier(b.callID) || !Number.isSafeInteger(b.expectedRevision) ||
     b.expectedRevision!==prior.revision || b.expectedDigest!==prior.digest || !["office.plan.record","office.plan.receipt"].includes(String(b.kind)))return denied;
  const body=canonicalPlan(b.plan),sha=digest(body);
  const [saved]=yield* rows("SELECT * FROM sobol_control_plan_versions WHERE thread=? AND call_id=?",thread,b.callID);
  if(saved && (saved.context!==b.context || saved.digest!==sha || saved.body!==body))return denied;
  if(!saved){
    if(b.kind!=="office.plan.record" || live.revision!==prior.revision || live.digest!==prior.digest)return denied;
    const [emitted]=yield* rows("SELECT 1 FROM sobol_control_native_plan_posts WHERE thread=? AND context=? LIMIT 1",thread,b.context);
    if(!emitted)return denied;
    const revision=live.revision+1;
    const node=yield* recordManagedPlan(graph,String(job.order_key),Number(job.generation),revision,sha,JSON.parse(body));
    yield* rows("INSERT INTO sobol_control_plan_versions VALUES(?,?,?,?,?,?,?,?)",thread,b.context,b.callID,String(job.order_id),revision,sha,body,node.key);
    yield* publishNative(graph.branch);
  }
  return {allowed:true,enabled:true,context:b.context,callID:b.callID,revision:Number(prior.revision)+1,digest:sha};
}

export const admitManagedPlan=(sql:SqlClient.SqlClient,auth:string,b:Record<string,unknown>)=>
  sql.withTransaction(execute(sql,nativeWorkPlan(auth.slice(7),b))).pipe(Effect.catchCause(()=>Effect.succeed(denied)));
