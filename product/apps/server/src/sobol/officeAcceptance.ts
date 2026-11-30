import {randomUUID} from "node:crypto";
import {readFileSync} from "node:fs";
import {installedVerifierKeys} from "./reviewVerifierKeys.ts";
import {isAbsolute} from "node:path";
import type {SobolInput,SobolOutput} from "@t3tools/contracts/sobol-office";
import {acceptedBinding, authorOfficeDraft, canonical, historicalOrgGraph, instanceId, parseInstanceId, recordOfficeReviewMarker, type Graph, type OrgRow} from "./orgTime.ts";
import {authorize,contains,fail,hash,keyOf,OfficeFault,rows,type Actor,type Program,type Scope} from "./officeAuthority.ts";
import {fact,reviewCommandId,shaBytes,canonical as reviewCanonical,type ReviewFact} from "./reviewProof.ts";
import {isRecord} from "./intent.ts";
import {reviewObject} from "./officeReviewObjects.ts";
import {managedWitness,managedCriterion} from "./officeManagedReview.ts";
import {signedRepairImages} from "./officeSignedAssets.ts";
import type {Change} from "./officeProgram.ts";

type Entity=NonNullable<ReturnType<Graph["nodes"]["get"]>>;
type Args<Op extends "acceptance.request"|"acceptance.record"|"acceptance.get"|"artifact.get">=SobolInput<Op>["args"];
type Decision=Extract<SobolOutput<"acceptance.get">,{data:unknown}>["data"]["decision"];
type Ref={id:string;digest:string};
type Transfer=Pick<SobolInput<"result.transfer">["args"],"artifactRef"|"acceptanceRef"|"criteriaRef">;
type ReviewRequest=Args<"acceptance.request">;
const id=(g:Graph,e:Entity)=>instanceId(g.namespace,e.key);
const seen=(g:Graph,s:Scope,key:string)=>s.extent==="self"?keyOf(g,s.rootId)===key:contains(g,keyOf(g,s.rootId),key);
function selected(g:Graph,s:Scope,ref:string,kind?:string) {
  const e=g.nodes.get(keyOf(g,ref)!);
  if(!e || !seen(g,s,e.key)) return fail("FORBIDDEN","Review entity is outside the authorized scope.");
  if(kind && e.kind!==kind)return fail("INVALID_ARGUMENT","Review entity has another kind.");
  return e;
}
function owningOrder(g:Graph,e:Entity) {
  let key:string|null=e.parent;
  while(key){const p=g.nodes.get(key);if(!p)break;if(p.kind==="order")return p;key=p.parent;}
  return fail("EVIDENCE_INVALID","Artifact has no retained producer.");
}
function oid(e:Entity,kind:string) {
  const refs=e.refs.filter(r=>r.kind===kind);
  if(refs.length!==1)return fail("EVIDENCE_INVALID","An unambiguous pinned "+kind+" object is required.");
  return refs[0]!.oid;
}
function meta(e:Entity):Record<string,unknown> {
  if(!e.text?.startsWith('{"officeV1":'))return {};
  const data=JSON.parse(e.text).officeV1;
  return isRecord(data)?data:{};
}
export function* criteriaVersion(g:Graph,e:Entity):Program<{id:string;revision:number;digest:string}> {
  const local=meta(e).criteriaRef;
  if(isRecord(local)&&typeof local.digest==="string"&&Number.isSafeInteger(local.revision)){
    return {id:id(g,e),digest:local.digest,revision:Number(local.revision)};
  }
  const digest=reviewObject(oid(e,"criteria"),65536).digest;
  const origin=yield* rows(`SELECT b.namespace,MIN(e.rev) AS revision FROM sobol_org_events e
    JOIN sobol_org_branches b ON b.branch=e.branch WHERE e.kind='put' AND e.subject=? AND e.value=? GROUP BY b.namespace`,e.key,hash(e));
  const row=origin.find(r=>instanceId(String(r.namespace),e.key)===e.origin);
  if(!row || !Number.isSafeInteger(row.revision))return fail("HISTORY_UNAVAILABLE","Original criteria revision is unavailable.");
  return {id:id(g,e),digest,revision:Number(row.revision)};
}
function producerOutput(e:Entity){
  return e.kind==="artifact" && e.state!=="input" && meta(e).role!=="input";
}
function* source(g:Graph,s:Scope,args:ReviewRequest,fresh:boolean) {
  const order=selected(g,s,args.producerWorkOrderId,"order"),item=selected(g,s,args.artifactRef.id,"artifact"),criteria=selected(g,s,args.criteriaRef.id,"criteria");
  if(!producerOutput(item))return fail("EVIDENCE_INVALID","A staged input cannot be accepted as a produced result.");
  if(owningOrder(g,item).key!==order.key || owningOrder(g,criteria).key!==order.key)
    return fail("EVIDENCE_INVALID","The native result or criteria belong to another work order.");
  const object=reviewObject(oid(item,"artifact"),12*1024*1024,fresh);
  if(object.digest!==args.artifactRef.digest)return fail("ARTIFACT_CHANGED","The result bytes differ.");
  const expected=yield* criteriaVersion(g,criteria);
  if(expected.digest!==args.criteriaRef.digest || expected.revision!==args.criteriaRef.revision)
    return fail("CRITERIA_CHANGED","The criteria version differs.");
  return {order,item,criteria,object};
}

/** The independent verifier signs this witness inside the existing verdict's evidence object. */
export type OfficeReviewerWitness={workOrderId:string;generation:number;runId:string;attemptId:string;threadId:string;nativeSessionId:string};
function owner(g:Graph,e:Entity):Entity|undefined{
  const assigned=e.links.filter(l=>l.rel==="assigned");
  if(assigned.length>1||assigned[0]?.external)return fail("EVIDENCE_INVALID","Native work order assignment is ambiguous.");
  if(assigned[0])return g.nodes.get(assigned[0].to);
  let p=e.parent;
  while(p){const entry=g.nodes.get(p);if(!entry)return;if(entry.kind==="matryoshka")return entry;p=entry.parent;}
}
function* independent(g:Graph,producer:Entity,reviewer:Entity,record:ReviewFact) {
  const {proof}=fact(record);
  if(!isRecord(proof.evidence)||!isRecord(proof.evidence.reviewer))return fail("EVIDENCE_INVALID","The signed verdict lacks an independent native reviewer binding.");
  const witness=proof.evidence.reviewer,producingRun=proof.evidence.producer;
  const producerId=id(g,producer),reviewerId=id(g,reviewer);
  if(producerId===reviewerId||witness.workOrderId===producerId)return fail("SELF_ACCEPTANCE_FORBIDDEN","The producer cannot review its own result.");
  if(witness.workOrderId!==reviewerId || proof.workOrderId!==producerId)return fail("EVIDENCE_INVALID","The signed work order identities differ.");
  const p=owner(g,producer),r=owner(g,reviewer);
  if(!p||!r||p.kind!=="matryoshka"||r.kind!=="matryoshka")return fail("EVIDENCE_INVALID","Organizational reviewer lineage is unavailable.");
  if(p.origin===r.origin || contains(g,producer.key,reviewer.key)||contains(g,reviewer.key,producer.key)||
    contains(g,p.key,r.key)||contains(g,r.key,p.key))return fail("LINEAGE_ACCEPTANCE_FORBIDDEN","Reviewer and producer share an execution lineage.");
  const bindings=yield* rows(`SELECT work_order_id,generation,worker_id,thread_id,run_id,attempt_id,native_session_id,provider_thread_id,
    provider_instance_id FROM sobol_bindings WHERE work_order_id IN (?,?)`,producerId,reviewerId);
  let a=bindings.find(x=>x.work_order_id===producerId),b=bindings.find(x=>x.work_order_id===reviewerId);
  if(!a&&!b&&isRecord(producingRun)){
    const stock=function*(orderId:string,e:Entity,who:Record<string,unknown>){
      const j=yield* managedWitness(orderId,who.threadId,who.generation);
      return j?{work_order_id:j.order_id,generation:j.generation,worker_id:e.origin!,thread_id:j.thread,run_id:j.run,attempt_id:j.attempt,
        native_session_id:j.native_session,provider_thread_id:j.provider_thread,provider_instance_id:j.instance}:undefined;
    };
    a=yield* stock(producerId,p,producingRun);
    b=yield* stock(reviewerId,r,witness);
  }
  if(!isRecord(producingRun)||!a||producingRun.workOrderId!==producerId||producingRun.generation!==proof.generation ||
    producingRun.runId!==a.run_id||producingRun.attemptId!==a.attempt_id||producingRun.threadId!==a.thread_id||producingRun.nativeSessionId!==a.native_session_id)
    return fail("EVIDENCE_INVALID","The signed producer run does not match native admission.");
  if(!b||a.generation!==proof.generation||b.generation!==witness.generation||b.run_id!==witness.runId||
    b.thread_id!==witness.threadId||b.attempt_id!==witness.attemptId||b.native_session_id!==witness.nativeSessionId)
    return fail("EVIDENCE_INVALID","The signed reviewer run does not match native admission.");
  if(["worker_id","thread_id","run_id","attempt_id","provider_thread_id"].some(k=>a[k]===b[k]) ||
    (a.provider_instance_id===b.provider_instance_id&&a.native_session_id===b.native_session_id))
    return fail("SELF_ACCEPTANCE_FORBIDDEN","Producer and reviewer share a native execution identity.");
  const [match]=yield* rows(`WITH RECURSIVE parents(work,ancestor) AS
    (SELECT work_order,parent_order FROM sobol_delegation_grants WHERE work_order IN (?,?) UNION
     SELECT parents.work,g.parent_order FROM parents JOIN sobol_delegation_grants g ON g.work_order=parents.ancestor)
    SELECT 1 FROM parents WHERE (work=? AND ancestor=?) OR (work=? AND ancestor=?) LIMIT 1`,producerId,reviewerId,producerId,reviewerId,reviewerId,producerId);
  if(match)return fail("LINEAGE_ACCEPTANCE_FORBIDDEN","Native delegation places the reviewer in the producer's lineage.");
  return String(b.worker_id);
}
export function* nativeReview(eventId:string) {
  const [row]=yield* rows(`SELECT e.event_id,e.payload_json,e.metadata_json,e.occurred_at,e.correlation_id,e.command_id,r.sobol_command_digest
    FROM orchestration_events e JOIN orchestration_command_receipts r ON r.command_id=e.command_id AND r.result_sequence=e.sequence
    WHERE e.event_id=? AND e.event_type='sobol.review.recorded' AND e.aggregate_kind IN ('sobol','sobol-office-review') AND r.command_type='sobol.review.submit'
      AND r.status='accepted'`,eventId);
  if(!row)return fail("EVIDENCE_INVALID","The signed native review has no committed event and receipt.");
  try{
    const record=JSON.parse(String(row.payload_json)).record as ReviewFact;
    const {cmd,proof}=fact(record);
    if(row.command_id!==reviewCommandId(cmd.request)||row.correlation_id!==record.workOrderId||
      JSON.parse(String(row.metadata_json)).principal!==proof.principal||row.sobol_command_digest!==shaBytes(reviewCanonical(record)))
      throw Error("receipt mismatch");
    return {record,cmd,proof,recordedAt:String(row.occurred_at)};
  }catch{return fail("EVIDENCE_INVALID","The native signature or committed evidence binding is invalid.");}
}
function requireVerifier(spki:string) {
  try{
    const path=process.env.SOBOL_VERIFIER_PUBLIC_KEY;
    if(!path||!isAbsolute(path))throw Error("key");
    if(!installedVerifierKeys(readFileSync(path)).includes(spki))throw Error("key");
  }catch{return fail("EVIDENCE_INVALID","The signing identity is outside installed verifier authority.");}
}

function byOrigin(g:Graph,origin:unknown,kind?:string) {
  const found=[...g.nodes.values()].filter(e=>e.origin===origin && (!kind || e.kind===kind));
  if(found.length!==1)return fail("EVIDENCE_INVALID","Immutable review provenance is unavailable or ambiguous.");
  return found[0]!;
}
function* reviewed(g:Graph,s:Scope,reviewer:Entity,request:OrgRow,eventId:string,frozenReviewer?:string) {
  const native=yield* nativeReview(eventId);
  const {cmd,proof,record}=native;
  const producer=byOrigin(g,request.producer_origin,"order"),item=byOrigin(g,request.artifact_origin,"artifact"),criteria=byOrigin(g,request.criteria_origin,"criteria");
  for(const entity of [producer,reviewer,item,criteria])if(!seen(g,s,entity.key))return fail("FORBIDDEN","The review crosses the selected scope.");
  const original=yield* historicalOrgGraph(cmd.branch,cmd.expected+1);
  const originalReviewer=byOrigin(original,reviewer.origin,"order"),originalProducer=byOrigin(original,producer.origin,"order");
  if(originalProducer.key!==cmd.order || original.nodes.get(cmd.result)?.origin!==item.origin || original.nodes.get(cmd.criteria)?.origin!==criteria.origin)
    return fail("EVIDENCE_INVALID","Native result provenance does not match the requested review.");
  const reviewerIdentityRef=frozenReviewer ?? (yield* independent(original,originalProducer,originalReviewer,record));
  const decision=byOrigin(g,original.nodes.get(cmd.key)?.origin);
  if(!seen(g,s,decision.key))return fail("FORBIDDEN","Native decision is outside the selected scope.");
  if(oid(decision,"evidence")!==cmd.receiptOid || proof.criteria!==String(request.criteria_digest).slice(7) ||
    proof.artifact!==String(request.artifact_digest).slice(7) || oid(item,"artifact")!==cmd.artifactOid || !(criteria.refs.length?oid(criteria,"criteria")===cmd.criteriaOid:decision.refs.some(ref=>ref.kind==="criteria"&&ref.oid===cmd.criteriaOid)&&managedCriterion(g,criteria,cmd.criteriaOid)))
    return fail("EVIDENCE_INVALID","Native evidence no longer matches the requested versions.");
  if(proof.decision==="accepted"){
    try{
      const binding=yield* acceptedBinding(g,item.key,decision.key);
      if(binding.criteria.key!==criteria.key || binding.proof.mode!=="verified" || binding.proof.verifiedReceipt!==proof.proof)throw Error("binding");
    }catch{return fail("EVIDENCE_INVALID","No local native attestation for the selected immutable decision.");}
  }else if(decision.kind!=="decision"||decision.state!==proof.decision||decision.text!=="sha256:"+proof.proof ||
    !decision.links.some(l=>l.rel==="result"&&!l.external&&l.to===item.key)||!decision.links.some(l=>l.rel==="criteria"&&!l.external&&l.to===criteria.key)) {
    return fail("EVIDENCE_INVALID","Native rejection does not bind the selected versions.");
  }
  return {producer,reviewer,item,criteria,decision,reviewerIdentityRef,...native};
}

export function* requestAcceptance(g:Graph,scope:Scope,args:Args<"acceptance.request">):Program<Change> {
  const input=yield* source(g,scope,args,true);
  const organizations=[...g.nodes.values()].filter(e=>e.kind==='organization'&&e.parent===null);
  const parent=input.order.parent ?? (organizations.length===1?organizations[0]!.key:null);
  if(scope.extent==="self"||!parent||!seen(g,scope,parent))return fail("SCOPE_MISMATCH","Independent review needs an authorized sibling work order.");
  const saved=yield* authorOfficeDraft(g,{key:randomUUID(),kind:"order",parent,links:[],refs:[],text:JSON.stringify({officeV1:{
    title:"Review "+(String(meta(input.order).title??input.order.key)).slice(0,145),description:"Verify the pinned result against its criteria.",priority:"normal",criteriaRef:args.criteriaRef
  }})});
  yield* rows("INSERT INTO sobol_office_review_requests VALUES(?,?,?,?,?,?,?)",saved.id,input.order.origin!,input.item.origin!,input.criteria.origin!,args.artifactRef.digest,args.criteriaRef.digest,args.criteriaRef.revision);
  return {scope,rev:saved.at,kind:"workOrder",id:saved.id,key:saved.key,digest:"sha256:"+saved.digest,event:"acceptance.requested",phase:null};
}
export function* recordAcceptance(actor:Actor,g:Graph,scope:Scope,args:Args<"acceptance.record">):Program<Change>{
  const {order,item,criteria}=yield* source(g,scope,args,true);
  if(actor.workOrder===args.producerWorkOrderId || args.reviewWorkOrderId===args.producerWorkOrderId)
    return fail("SELF_ACCEPTANCE_FORBIDDEN","The producer cannot record acceptance.");
  const reviewer=selected(g,scope,args.reviewWorkOrderId,"order");
  if(actor.workOrder && actor.workOrder!==args.reviewWorkOrderId)return fail("FORBIDDEN","A runtime may only publish its own independently signed review.");
  const [req]=yield* rows("SELECT * FROM sobol_office_review_requests WHERE review_origin=?",reviewer.origin!);
  if(!req || req.producer_origin!==order.origin || req.artifact_origin!==item.origin||req.criteria_origin!==criteria.origin||req.artifact_digest!==args.artifactRef.digest||
    req.criteria_digest!==args.criteriaRef.digest||req.criteria_revision!==args.criteriaRef.revision)return fail("EVIDENCE_INVALID","No matching independent review request.");
  if((yield* rows("SELECT 1 FROM sobol_office_review_records WHERE review_origin=? OR event_id=?",reviewer.origin!,args.signedEvidenceRef.id)).length)
    return fail("EVIDENCE_INVALID","This review or signed evidence already has a terminal decision.");
  const active=yield* reviewed(g,scope,reviewer,req,args.signedEvidenceRef.id);
  requireVerifier(active.record.spki);
  if(args.signedEvidenceRef.digest!=="sha256:"+active.proof.proof || (active.proof.decision==="accepted"?"accepted":"rejected")!==args.verdict)
    return fail("EVIDENCE_INVALID","The signed verdict or evidence digest differs.");
  const images=active.proof.decision==="repair"?signedRepairImages(active.proof.evidence):[];
  const result=yield* recordOfficeReviewMarker(g,order.key,reviewer.key,active.decision.key,args.signedEvidenceRef.id,args.signedEvidenceRef.digest,active.cmd.receiptOid,args.verdict,images.map(a=>a.oid));
  yield* rows("INSERT INTO sobol_office_review_records VALUES(?,?,?,?,?,?)",String(result.id),String(result.digest),reviewer.origin!,args.signedEvidenceRef.id,active.decision.origin!,active.reviewerIdentityRef);
  return {scope,rev:Number(result.at),kind:"acceptance",id:String(result.id),key:result.key,digest:"sha256:"+result.digest,event:"acceptance.recorded",phase:null};
}

export function* readDecision(g:Graph,s:Scope,marker:Entity) {
  const [row]=yield* rows(`SELECT r.*,q.producer_origin,q.artifact_origin,q.criteria_origin,q.artifact_digest,q.criteria_digest,q.criteria_revision
    FROM sobol_office_review_records r JOIN sobol_office_review_requests q ON q.review_origin=r.review_origin WHERE r.marker_origin=?`,marker.origin!);
  if(!row||row.marker_digest!==hash(marker))return fail("NOT_FOUND","Independent decision is unavailable at this cut.");
  const reviewer=byOrigin(g,row.review_origin,"order"),producer=byOrigin(g,row.producer_origin,"order");
  const item=byOrigin(g,row.artifact_origin,"artifact"),criteria=byOrigin(g,row.criteria_origin,"criteria"),decision=byOrigin(g,row.native_decision_origin);
  for(const e of [reviewer,producer,item,criteria,decision])if(!seen(g,s,e.key))return fail("FORBIDDEN","Review is outside the selected scope.");
  const native=yield* nativeReview(String(row.event_id));
  const data:Decision={
    id:id(g,marker),producerWorkOrderId:id(g,producer),reviewWorkOrderId:id(g,reviewer),artifactRef:{id:id(g,item),digest:String(row.artifact_digest)},
    criteriaRef:{id:id(g,criteria),digest:String(row.criteria_digest),revision:Number(row.criteria_revision)},evidenceRef:{id:String(row.event_id),digest:"sha256:"+native.proof.proof},
    decision:native.proof.decision==="accepted"?"accepted":"rejected",mode:"independent",independence:"verified",reviewerIdentityRef:String(row.reviewer_identity),
    recordedAt:native.recordedAt,validForReadPoint:true,
  };
  try{
    yield* reviewed(g,s,reviewer,row,String(row.event_id),String(row.reviewer_identity));
    yield* source(g,s,data,true);
  }catch(e){if(!(e instanceof OfficeFault) || e.code==="FORBIDDEN")throw e;data.validForReadPoint=false;}
  const active={item,decision,criteria};
  return {data,active};
}
export function* acceptanceView(g:Graph,s:Scope,args:Args<"acceptance.get">) {
  const marker=selected(g,s,args.acceptanceId,"decision");
  return {decision:(yield* readDecision(g,s,marker)).data};
}
export function* resolveAcceptedResult(actor:Actor,s:Scope,g:Graph,args:Transfer):Program<{itemKey:string;decisionKey:string;criteriaKey:string;artifactDigest:string}>{
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",s.branchId,s.organizationId);
  if(!branch||g.branch!==s.branchId)return fail("FORBIDDEN","Source branch is unavailable.");
  yield* authorize(actor,branch,s,"sobol:evidence:read",yield* historicalOrgGraph(s.branchId));
  yield* authorize(actor,branch,s,"sobol:evidence:read",g);
  const marker=selected(g,s,args.acceptanceRef.id,"decision");
  if("sha256:"+hash(marker)!==args.acceptanceRef.digest)return fail("EVIDENCE_INVALID","Immutable decision digest differs.");
  const {data,active}=yield* readDecision(g,s,marker);
  if(data.decision!=="accepted"||!data.validForReadPoint||canonical(data.artifactRef)!==canonical(args.artifactRef)||
    canonical(data.criteriaRef)!==canonical(args.criteriaRef))return fail("EVIDENCE_INVALID","Decision does not accept this source result and criteria.");
  return {itemKey:active.item.key,decisionKey:active.decision.key,criteriaKey:active.criteria.key,artifactDigest:data.artifactRef.digest};
}
function* markers(g:Graph,visible:Set<string>,origin:string) {
  const list=yield* rows(`SELECT marker_origin FROM sobol_office_review_records r JOIN sobol_office_review_requests q ON q.review_origin=r.review_origin
    WHERE q.artifact_origin=? ORDER BY marker_origin`,origin);
  const origins=new Set(list.map(r=>r.marker_origin));
  return [...g.nodes.values()].filter(e=>visible.has(e.key)&&origins.has(e.origin));
}
export function* artifactView(g:Graph,s:Scope,args:Args<"artifact.get">,visible:Set<string>) {
  const e=selected(g,s,args.artifactRef.id,"artifact");
  const info=reviewObject(oid(e,"artifact"),12*1024*1024,true);
  if(info.digest!==args.artifactRef.digest)return fail("ARTIFACT_CHANGED","Pinned artifact bytes differ.");
  if(/^p\.[a-f0-9]{38}$/.test(e.key)&&e.state==="published"){
    let body:unknown;
    try{body=JSON.parse(e.text??"");}catch{return fail("EVIDENCE_INVALID","Publication provenance is malformed.");}
    if(!isRecord(body)||body.format!=="sobol.office.publication.v1"||typeof body.sourceProducerWorkOrderId!=="string"||
      typeof body.sourceNamespace!=="string"||!/^[a-f0-9]{32}$/.test(body.sourceNamespace)||
      typeof body.sourceOrigin!=="string"||parseInstanceId(body.sourceProducerWorkOrderId)?.namespace!==body.sourceNamespace||
      body.artifactDigest!==info.digest||e.key!=="p."+hash([body.sourceNamespace,body.sourceOrigin,e.parent]).slice(0,38)||
      !["published-from","source-acceptance","source-criteria"].every(rel=>e.links.some(l=>l.rel===rel&&l.external===body.sourceNamespace)))
      return fail("EVIDENCE_INVALID","The immutable publication does not bind these bytes to a source order.");
    return {artifact:{id:id(g,e),...info,name:e.key,mediaType:"application/octet-stream",producerWorkOrderId:body.sourceProducerWorkOrderId,
      createdAt:null,acceptanceIds:[],availability:"available",linkRef:null}};
  }
  const producer=owningOrder(g,e);
  if(!seen(g,s,producer.key))return fail("FORBIDDEN","Producer identity is outside the selected scope.");
  const decisions=yield* markers(g,visible,e.origin!);
  if(decisions.length>50)return fail("PAYLOAD_TOO_LARGE","Artifact has more review bindings than this contract version can return.");
  return {artifact:{id:id(g,e),...info,name:String(meta(e).title??e.key).slice(0,160),mediaType:"application/octet-stream",
    producerWorkOrderId:id(g,producer),createdAt:null,acceptanceIds:decisions.map(d=>id(g,d)),availability:"available",linkRef:null}};
}
export function* orderEvidence(g:Graph,s:Scope,e:Entity,visible:Set<string>) {
  const resultRefs:Ref[]=[];
  let acceptanceState:Extract<SobolOutput<"workOrders.list">,{data:unknown}>["data"]["items"][number]["acceptanceState"]="none";
  const artifacts=[...g.nodes.values()].filter(i=>producerOutput(i) && !(i.key.startsWith("n.")&&!i.refs.some(ref=>ref.kind==="artifact")) && visible.has(i.key)&&contains(g,e.key,i.key)&&owningOrder(g,i).key===e.key);
  if(artifacts.length>20)return fail("PAYLOAD_TOO_LARGE","A work order exceeds this contract's artifact count.");
  for(const item of artifacts){
    try{
      resultRefs.push({id:id(g,item),digest:reviewObject(oid(item,"artifact"),12*1024*1024).digest});
      const reviews=yield* markers(g,visible,item.origin!);
      for(const marker of reviews){
        const verified=yield* readDecision(g,s,marker);
        acceptanceState=verified.data.validForReadPoint?(verified.data.decision==="accepted"?"independently_accepted":"rejected"):"stale";
      }
      if(!reviews.length){
        const requests=yield* rows("SELECT review_origin FROM sobol_office_review_requests WHERE artifact_origin=?",item.origin!);
        if(requests.some(r=>[...g.nodes.values()].some(n=>visible.has(n.key)&&n.origin===r.review_origin)))acceptanceState="requested";
      }
    }catch(error){if(!(error instanceof OfficeFault))throw error;acceptanceState="unavailable";}
  }
  return {resultRefs,acceptanceState};
}

/** Resolve a resource descriptor at its already selected cut on the same connection. */
export function* resolveArtifactResource(actor:Actor,scope:Scope,graph:Graph,subjectId:string):Program<Ref>{
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",scope.branchId,scope.organizationId);
  if(!branch || scope.branchId!==graph.branch)return fail("FORBIDDEN","Artifact scope is unavailable.");
  yield* authorize(actor,branch,scope,"sobol:evidence:read",yield* historicalOrgGraph(scope.branchId));
  yield* authorize(actor,branch,scope,"sobol:evidence:read",graph);
  const entity=selected(graph,scope,subjectId,"artifact");
  return {id:id(graph,entity),digest:reviewObject(oid(entity,"artifact"),12*1024*1024,true).digest};
}
