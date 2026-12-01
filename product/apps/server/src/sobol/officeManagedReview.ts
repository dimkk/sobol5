import {managedPlanInput} from "./officeNativePlan.ts";
import {canonicalPlan} from "./planFormat.ts";
import {managedWitness,independentReviewIdentity} from "./officeReviewerIdentity.ts";
import {randomUUID} from "node:crypto";
import {canonical as graphJson,historicalOrgGraph,instanceId,recordManagedReviewDecision,type Graph,type OrgRow} from "./orgTime.ts";
import {fail,hash,rows,type Program} from "./officeAuthority.ts";
import {fact,reviewCommandId,canonical,shaBytes,type ReviewFact} from "./reviewProof.ts";
import {isRecord} from "./intent.ts";
import {reviewObject,reviewObjectBytes} from "./officeReviewObjects.ts";

type Entity=NonNullable<ReturnType<Graph["nodes"]["get"]>>;
const invalid=(message:string):never=>fail("EVIDENCE_INVALID",message);
function fields(e:Entity){
  const result=e.text?.startsWith('{"officeV1":')?JSON.parse(e.text).officeV1:null;
  return isRecord(result)?result:{};
}
function origin(g:Graph,value:unknown,kind:string){
  const all=[...g.nodes.values()].filter(e=>e.kind===kind&&e.origin===value);
  if(all.length!==1)return invalid("Managed review source provenance is unavailable.");
  return all[0]!;
}
function work(g:Graph,e:Entity){
  let parent=e.parent;while(parent){const next=g.nodes.get(parent);if(!next)break;if(next.kind==="order")return next;parent=next.parent;}
  return invalid("Managed result has no producing order.");
}
export function orderCriterion(g:Graph,order:Entity,criterion:Entity):boolean{
  if(criterion.kind!=="criteria")return false;
  const expected=fields(order).criteriaRef;
  if(!isRecord(expected))return work(g,criterion).key===order.key;
  const {criteriaRef,draft}=fields(criterion);
  return isRecord(criteriaRef) && criteriaRef.id===criterion.origin && expected.id===criteriaRef.id &&
    expected.revision===criteriaRef.revision && expected.digest===criteriaRef.digest &&
    !!draft && expected.digest==="sha256:"+hash(draft);
}
export function managedCriterion(g:Graph,criterion:Entity,oid:string):boolean{
  const data=fields(criterion),r=data.criteriaRef;
  if(!data.draft||!isRecord(r))return false;
  const body=graphJson(data.draft);
  return r.digest==="sha256:"+shaBytes(body)&&reviewObjectBytes(oid,65536).equals(Buffer.from(body));
}
const installed=function*():Program<boolean>{
  return !!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_orders'")).length;
};
export function* producerPlan(g:Graph,order:Entity,job:OrgRow,pl:unknown){
  if(yield* managedPlanInput(job)){
    const [version]=yield* rows(`SELECT * FROM sobol_control_plan_versions WHERE thread=? AND order_id=? ORDER BY revision DESC LIMIT 1`,
      String(job.thread),String(job.order_id));
    if(!version)return invalid("No plan was written by the actual managed producer.");
    const [seen]=yield* rows(`SELECT 1 FROM sobol_control_native_plan_posts p
      JOIN sobol_control_plan_snapshots s ON s.thread=p.thread AND s.context=p.context
      JOIN sobol_control_native_physical a ON a.attempt=p.attempt
      JOIN sobol_control_charges c ON c.attempt=a.attempt
      WHERE p.thread=? AND s.revision=? AND s.digest=? AND a.work_order_id=? AND c.settlement IS NOT NULL LIMIT 1`,
      String(job.thread),Number(version.revision),String(version.digest),String(job.order_id));
    const node=g.nodes.get(String(version.graph_key)), body=String(version.body);
    const native=JSON.parse(node?.text??"null");
    if(!seen || node?.kind!=="plan" || node.parent!==order.key || node.state!=="committed" ||
       native?.orderOrigin!==order.origin || native.revision!==version.revision || native.sha256!==version.digest ||
       canonicalPlan(native.plan)!==body || shaBytes(body)!==version.digest)
      return invalid("The producer's plan lacks a matching settled physical request or retained graph version.");
    return {revision:Number(version.revision),steps:JSON.parse(body).steps as unknown[],digest:"sha256:"+version.digest};
  }
  if(!isRecord(pl)||!Number.isSafeInteger(pl.revision)||!Array.isArray(pl.steps)||!pl.steps.length||pl.digest!=="sha256:"+hash({steps:pl.steps}))
    return invalid("The issued T3 prompt has no immutable plan version.");
  const plan=[...g.nodes.values()].find(e=>e.kind==="plan"&&e.parent===order.key&&fields(e).version===pl.revision&&
    graphJson(fields(e).steps)===graphJson(pl.steps));
  if(!plan)return invalid("The issued plan is outside the producer's retained graph.");
  return {revision:Number(pl.revision),steps:pl.steps as unknown[],digest:String(pl.digest)};
}
function* sourceContext(g:Graph,order:Entity,item:Entity,criterion:Entity,job:OrgRow){
  if(item.kind!=="artifact"||work(g,item).key!==order.key||!orderCriterion(g,order,criterion)||item.state==="input"||fields(item).role==="input")
    return invalid("The managed source is outside the issuer's produced result and criteria.");
  const itemRefs=item.refs.filter(r=>r.kind==="artifact");
  if(itemRefs.length!==1)return invalid("A sealed result blob is required.");
  const resultOid=itemRefs[0]!.oid;
  const [result]=yield* rows("SELECT path FROM sobol_control_native_results WHERE thread=? AND artifact_key=? AND oid=?",String(job.thread),item.key,resultOid);
  if(!result)return invalid("The artifact was not frozen by this T3 thread.");
  const prompt=JSON.parse(String(job.prompt)),draft=fields(criterion),c=prompt.criteria,pl=prompt.plan,input=prompt.reviewInput;
  if(prompt.workOrderId!==job.order_id||prompt.workspaceTree!==(job.tree_oid??null)||!isRecord(c)||!isRecord(draft.criteriaRef)||
    c.id!==instanceId(g.namespace,criterion.key)||c.revision!==draft.criteriaRef.revision||c.digest!==draft.criteriaRef.digest||
    !c.draft||!draft.draft||graphJson(c.draft)!==graphJson(draft.draft)||c.digest!=="sha256:"+hash(c.draft))
    return invalid("Issued T3 criteria no longer match the immutable review request.");
  const plan=yield* producerPlan(g,order,job,pl);
  if(!isRecord(input)||typeof input.path!=="string"||typeof input.oid!=="string"||typeof input.digest!=="string")
    return invalid("Choose one admitted immutable input for independent review.");
  const [imports]=yield* rows(`SELECT response FROM sobol_control_input_imports WHERE json_extract(response,'$.workOrderId')=?
    AND EXISTS(SELECT 1 FROM json_each(response,'$.inputs') i WHERE json_extract(i.value,'$.path')=?
      AND json_extract(i.value,'$.oid')=? AND json_extract(i.value,'$.digest')=?) LIMIT 1`,String(job.order_id),input.path,input.oid,input.digest);
  if(!imports||reviewObject(input.oid,262144,true).digest!==input.digest)
    return invalid("Designated input differs from the installation owner's retained import.");
  return {producerWorkOrderId:String(job.order_id),artifact:{id:instanceId(g.namespace,item.key),oid:resultOid,
    digest:reviewObject(resultOid,12*1024*1024,true).digest,name:String(result.path)},criteria:{id:String(c.id),revision:Number(c.revision),digest:String(c.digest),body:graphJson(c.draft)},
    input:{path:input.path,oid:input.oid,digest:input.digest},plan};
}
export function* officeReviewerContext(g:Graph,orderKey:string){
  const reviewer=g.nodes.get(orderKey);
  if(!reviewer||reviewer.kind!=="order"||!(yield* installed()))return null;
  const [request]=yield* rows("SELECT * FROM sobol_office_review_requests WHERE review_origin=?",reviewer.origin!);
  if(!request)return null;
  const order=origin(g,request.producer_origin,"order"),item=origin(g,request.artifact_origin,"artifact"),criteria=origin(g,request.criteria_origin,"criteria");
  const jobs=yield* rows(`SELECT j.* FROM sobol_control_native_results r JOIN sobol_control_native_orders j USING(thread)
    WHERE j.order_id=? AND r.artifact_key=? AND r.oid=? AND j.sealed_tree IS NOT NULL ORDER BY j.rowid DESC`,instanceId(g.namespace,order.key),item.key,item.refs.find(r=>r.kind==="artifact")?.oid??"");
  if(!jobs[0])return invalid("No sealed managed producing thread for the requested independent review.");
  const context=yield* sourceContext(g,order,item,criteria,jobs[0]);
  if(context.artifact.digest!==request.artifact_digest||context.criteria.digest!==request.criteria_digest||context.criteria.revision!==request.criteria_revision)
    return invalid("The original requested versions cannot be supplied.");
  return context;
}

/** Authenticate actual stock T3 projections and register a signed fact in the existing T3 event log. */
export function* submitManagedReview(record:ReviewFact):Program<{decision:string;request:string;receiptRef:string;eventId:string}|null>{
  const {cmd,proof}=fact(record);
  if(!(yield* installed())||!(yield* rows("SELECT 1 FROM sobol_control_native_orders WHERE order_id=? LIMIT 1",record.workOrderId)).length)return null;
  const w=isRecord(proof.evidence)?proof.evidence.producer:null,r=isRecord(proof.evidence)?proof.evidence.reviewer:null;
  if(!isRecord(w)||!isRecord(r)||typeof r.workOrderId!=="string"||w.workOrderId!==proof.workOrderId||r.workOrderId===proof.workOrderId)
    return invalid("Stock reviews require two independent native run witnesses.");
  const p=yield* managedWitness(record.workOrderId,w.threadId,w.generation),v=yield* managedWitness(r.workOrderId,r.threadId,r.generation);
  if(!p||!v||p.branch!==cmd.branch||v.branch!==cmd.branch||p.generation!==proof.generation||p.order_key!==cmd.order||
    p.run!==w.runId||p.attempt!==w.attemptId||p.native_session!==w.nativeSessionId||v.run!==r.runId||v.attempt!==r.attemptId||
    v.native_session!==r.nativeSessionId||p.thread===v.thread||p.run===v.run||p.attempt===v.attempt||p.provider_thread===v.provider_thread||
    (p.instance===v.instance&&p.native_session===v.native_session))return invalid("The signed native identities do not match two separately completed T3 attempts.");
  const g=yield* historicalOrgGraph(cmd.branch),order=g.nodes.get(cmd.order),item=g.nodes.get(cmd.result),criterion=g.nodes.get(cmd.criteria);
  if(g.at!==cmd.expected||!order||!item||criterion?.kind!=="criteria")return invalid("Stale managed review tuple.");
  const reviewer=g.nodes.get(String(v.order_key));
  if(reviewer?.kind!=="order")return invalid("Missing independent native reviewer order.");
  const reviewerIdentity=yield* independentReviewIdentity(g,order,reviewer,record);
  const [req]=yield* rows(`SELECT 1 FROM sobol_office_review_requests WHERE review_origin=? AND producer_origin=? AND artifact_origin=?
    AND criteria_origin=? AND artifact_digest=? AND criteria_digest=?`,g.nodes.get(String(v.order_key))?.origin??"",order.origin!,item.origin!,criterion.origin!,
    "sha256:"+proof.artifact,"sha256:"+proof.criteria);
  if(!req)return invalid("The reviewer has no matching independent work request.");
  const tuple=yield* sourceContext(g,order,item,criterion,p);
  if(tuple.artifact.oid!==cmd.artifactOid||tuple.artifact.digest!=="sha256:"+proof.artifact||tuple.input.oid!==cmd.inputOid||
    tuple.input.digest!=="sha256:"+proof.input||tuple.plan.revision!==cmd.expectedPlanRevision||tuple.plan.digest!=="sha256:"+proof.plan||
    tuple.criteria.digest!=="sha256:"+proof.criteria||!managedCriterion(g,criterion,cmd.criteriaOid))return invalid("Submitted digests differ from sealed input, plan, criteria or output.");
  const eventId="managed-review."+randomUUID(),nativeId=reviewCommandId(cmd.request),date=new Date().toISOString();
  const [same]=yield* rows("SELECT 1 FROM orchestration_events WHERE aggregate_kind='sobol-office-review' AND correlation_id=? AND json_extract(payload_json,'$.record.command.receiptOid')=? LIMIT 1",record.workOrderId,cmd.receiptOid);
  if(same)return invalid("The signed independent decision already exists.");
  yield* recordManagedReviewDecision(g,cmd,proof.decision,proof.proof,{
    format:"sobol.office.managed-review.v1",issuerBranch:g.branch,issuerNamespace:g.namespace,
    spki:record.spki,producerOrigin:order.origin,reviewerOrigin:reviewer.origin,reviewerIdentity,
    inputPath:tuple.input.path,criteriaRevision:tuple.criteria.revision,plan:tuple.plan,eventId,recordedAt:date,
  });
  const [e]=yield* rows(`INSERT INTO orchestration_events
    (event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,command_id,correlation_id,actor_kind,payload_json,metadata_json,application_event_version)
    SELECT ?,'sobol-office-review',?,COALESCE(MAX(stream_version),0)+1,'sobol.review.recorded',?,?,?,'server',?,?,2
    FROM orchestration_events WHERE aggregate_kind='sobol-office-review' AND stream_id=? RETURNING sequence`,
    eventId,record.workOrderId,date,nativeId,record.workOrderId,JSON.stringify({schemaVersion:1,record}),JSON.stringify({origin:"live",principal:proof.principal}),record.workOrderId);
  yield* rows(`INSERT INTO orchestration_command_receipts(command_id,aggregate_kind,aggregate_id,command_type,accepted_at,result_sequence,status,error,sobol_command_digest)
    VALUES(?,'thread',?,'sobol.review.submit',?,?,'accepted',NULL,?)`,nativeId,String(p.thread),date,Number(e!.sequence),shaBytes(canonical(record)));
  return {eventId,decision:proof.decision,request:cmd.request,receiptRef:"sha256:"+proof.proof};
}
