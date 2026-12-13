import {keeperReviewScope} from "./officeKeeperReview.ts";
import {pinnedFinalizerIdentity} from "./officeReviewFinalizer.ts";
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
import {independentReviewIdentity} from "./officeReviewerIdentity.ts";
import {importedDecision,importedMarkers,isTransportedMarker} from "./officeImportedReview.ts";
import {managedCriterion,orderCriterion} from "./officeManagedReview.ts";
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
  if(owningOrder(g,item).key!==order.key || !orderCriterion(g,order,criteria))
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
  const reviewerIdentityRef=frozenReviewer ?? (yield* independentReviewIdentity(original,originalProducer,originalReviewer,record));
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

export function* requestAcceptance(g:Graph,scope:Scope,args:Args<"acceptance.request">,actor?:Actor):Program<Change> {
  const selection=actor?yield* keeperReviewScope(actor,g,scope,args.producerWorkOrderId,args.artifactRef.id):scope;
  const input=yield* source(g,selection,args,true);
  const organizations=[...g.nodes.values()].filter(e=>e.kind==='organization'&&e.parent===null);
  const parent=input.order.parent ?? (organizations.length===1?organizations[0]!.key:null);
  if(selection.extent==="self"||!parent||!seen(g,selection,parent))return fail("SCOPE_MISMATCH","Independent review needs an authorized sibling work order.");
  const saved=yield* authorOfficeDraft(g,{key:randomUUID(),kind:"order",parent,links:[],refs:[],text:JSON.stringify({officeV1:{
    title:"Review "+(String(meta(input.order).title??input.order.key)).slice(0,145),description:"Verify the pinned result against its criteria.",priority:"normal",criteriaRef:args.criteriaRef
  }})});
  yield* rows("INSERT INTO sobol_office_review_requests VALUES(?,?,?,?,?,?,?)",saved.id,input.order.origin!,input.item.origin!,input.criteria.origin!,args.artifactRef.digest,args.criteriaRef.digest,args.criteriaRef.revision);
  return {scope,rev:saved.at,kind:"workOrder",id:saved.id,key:saved.key,digest:"sha256:"+saved.digest,event:"acceptance.requested",phase:null};
}
export function* recordAcceptance(actor:Actor,g:Graph,scope:Scope,args:Args<"acceptance.record">):Program<Change>{
  const finalizer=yield* pinnedFinalizerIdentity(actor,g,scope,args);
  // A sealed finalizer may resolve only the exact signed tuple retained by its owner import.
  const proofScope=finalizer?{...scope,rootId:null,extent:"subtree" as const}:scope;
  const {order,item,criteria}=yield* source(g,proofScope,args,true);
  if(actor.workOrder===args.producerWorkOrderId || args.reviewWorkOrderId===args.producerWorkOrderId)
    return fail("SELF_ACCEPTANCE_FORBIDDEN","The producer cannot record acceptance.");
  const reviewer=selected(g,proofScope,args.reviewWorkOrderId,"order");
  if(actor.workOrder && actor.workOrder!==args.reviewWorkOrderId && !finalizer)return fail("FORBIDDEN","A runtime may only publish its own independently signed review.");
  const [req]=yield* rows("SELECT * FROM sobol_office_review_requests WHERE review_origin=?",reviewer.origin!);
  if(!req || req.producer_origin!==order.origin || req.artifact_origin!==item.origin||req.criteria_origin!==criteria.origin||req.artifact_digest!==args.artifactRef.digest||
    req.criteria_digest!==args.criteriaRef.digest||req.criteria_revision!==args.criteriaRef.revision)return fail("EVIDENCE_INVALID","No matching independent review request.");
  if((yield* rows("SELECT 1 FROM sobol_office_review_records WHERE review_origin=? OR event_id=?",reviewer.origin!,args.signedEvidenceRef.id)).length)
    return fail("EVIDENCE_INVALID","This review or signed evidence already has a terminal decision.");
  const active=yield* reviewed(g,proofScope,reviewer,req,args.signedEvidenceRef.id);
  if(finalizer && (active.reviewerIdentityRef!==finalizer || active.cmd.branch!==g.branch))
    fail("FORBIDDEN","The terminal signed verdict belongs to another reviewer identity or branch.");
  requireVerifier(active.record.spki);
  if(args.signedEvidenceRef.digest!=="sha256:"+active.proof.proof || (active.proof.decision==="accepted"?"accepted":"rejected")!==args.verdict)
    return fail("EVIDENCE_INVALID","The signed verdict or evidence digest differs.");
  const images=active.proof.decision==="repair"?signedRepairImages(active.proof.evidence):[];
  const result=yield* recordOfficeReviewMarker(g,order.key,reviewer.key,active.decision.key,args.signedEvidenceRef.id,args.signedEvidenceRef.digest,active.cmd.receiptOid,args.verdict,images.map(a=>a.oid));
  yield* rows("INSERT INTO sobol_office_review_records VALUES(?,?,?,?,?,?)",String(result.id),String(result.digest),reviewer.origin!,args.signedEvidenceRef.id,active.decision.origin!,active.reviewerIdentityRef);
  return {scope,rev:Number(result.at),kind:"acceptance",id:String(result.id),key:result.key,digest:"sha256:"+result.digest,event:"acceptance.recorded",phase:null};
}

export function* readDecision(g:Graph,s:Scope,marker:Entity,cut=0) {
  if(isTransportedMarker(g,marker))return yield* importedDecision(g,s,marker,cut);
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
type AcceptedResult={artifactKey:string;oid:string;eventId:string};
export type OfficeReviewState={accepted:Map<string,AcceptedResult>;rejected:Set<string>;stale:Set<string>};

// The owner decision, work list and feedback must agree at the same cut.
export function* officeReviewState(g:Graph,cut:number):Program<OfficeReviewState>{
  const accepted=new Map<string,AcceptedResult>(),rejected=new Set<string>(),stale=new Set<string>();
  const producers=new Set<string>();
  for(const n of g.nodes.values())if(n.kind==="decision"&&n.parent&&
      n.links.some(l=>l.rel==="native-review"&&!l.external))producers.add(n.parent);
  if(!producers.size)return {accepted,rejected,stale};
  const [branch]=yield* rows("SELECT org FROM sobol_control_branches WHERE branch=?",g.branch);
  const scope:Scope={organizationId:String(branch?.org),branchId:g.branch,rootId:null,extent:"subtree"};
  const visible=new Set(g.nodes.keys());
  for(const key of producers){
    const order=g.nodes.get(key);
    if(order?.kind!=="order")continue;
    try{
      const review=yield* projectOrderReview(g,scope,order,visible,cut);
      if(review.accepted)accepted.set(key,review.accepted);
      if(review.acceptanceState==="rejected")rejected.add(key);
      if(review.acceptanceState==="stale"||review.acceptanceState==="unavailable")stale.add(key);
    }catch(error){if(!(error instanceof OfficeFault))throw error;stale.add(key);}
  }
  return {accepted,rejected,stale};
}
export function* acceptanceView(g:Graph,s:Scope,args:Args<"acceptance.get">,cut=0) {
  const marker=selected(g,s,args.acceptanceId,"decision");
  return {decision:(yield* readDecision(g,s,marker,cut)).data};
}
export function* resolveAcceptedResult(actor:Actor,s:Scope,g:Graph,args:Transfer,cut=0):Program<{itemKey:string;decisionKey:string;criteriaKey:string;artifactDigest:string}>{
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",s.branchId,s.organizationId);
  if(!branch||g.branch!==s.branchId)return fail("FORBIDDEN","Source branch is unavailable.");
  yield* authorize(actor,branch,s,"sobol:evidence:read",yield* historicalOrgGraph(s.branchId));
  yield* authorize(actor,branch,s,"sobol:evidence:read",g);
  const marker=selected(g,s,args.acceptanceRef.id,"decision");
  if("sha256:"+hash(marker)!==args.acceptanceRef.digest)return fail("EVIDENCE_INVALID","Immutable decision digest differs.");
  const {data,active}=yield* readDecision(g,s,marker,cut);
  if(data.decision!=="accepted"||!data.validForReadPoint||canonical(data.artifactRef)!==canonical(args.artifactRef)||
    canonical(data.criteriaRef)!==canonical(args.criteriaRef))return fail("EVIDENCE_INVALID","Decision does not accept this source result and criteria.");
  return {itemKey:active.item.key,decisionKey:active.decision.key,criteriaKey:active.criteria.key,artifactDigest:data.artifactRef.digest};
}
function* markers(g:Graph,visible:Set<string>,origin:string,cut:number) {
  const list=yield* rows(`SELECT marker_origin FROM sobol_office_review_records r JOIN sobol_office_review_requests q ON q.review_origin=r.review_origin
    WHERE q.artifact_origin=? ORDER BY marker_origin`,origin);
  const origins=new Set(list.map(r=>r.marker_origin));
  const locals=[...g.nodes.values()].filter(e=>visible.has(e.key)&&origins.has(e.origin)&&!isTransportedMarker(g,e));
  const imported=yield* importedMarkers(g,visible,origin,cut);
  return [...new Map([...locals,...imported].map(e=>[e.key,e])).values()];
}
export function* artifactView(g:Graph,s:Scope,args:Args<"artifact.get">,visible:Set<string>,cut=0) {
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
  const decisions=yield* markers(g,visible,e.origin!,cut);
  if(decisions.length>50)return fail("PAYLOAD_TOO_LARGE","Artifact has more review bindings than this contract version can return.");
  return {artifact:{id:id(g,e),...info,name:String(meta(e).title??e.key).slice(0,160),mediaType:"application/octet-stream",
    producerWorkOrderId:id(g,producer),createdAt:null,acceptanceIds:decisions.map(d=>id(g,d)),availability:"available",linkRef:null}};
}
type AcceptanceState=Extract<SobolOutput<"workOrders.list">,{data:unknown}>["data"]["items"][number]["acceptanceState"];

// Keep all earlier result references browsable. When a native repair creates a
// new set of results, only the attempt observed at the selected cut can close
// this order. A retry may even produce the same file bytes on a new thread.
function* observedResults(g:Graph,order:Entity,cut:number){
  if(!cut||!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_observations'")).length)return;
  const [current]=yield* rows(`SELECT thread FROM sobol_control_native_observations
    WHERE branch=? AND subject=? AND seq<=? ORDER BY seq DESC LIMIT 1`,g.branch,order.key,cut);
  if(!current)return;
  const thread=String(current.thread);
  const files=yield* rows("SELECT artifact_key,oid FROM sobol_control_native_results WHERE thread=?",thread);
  return {thread,files:new Map(files.map(f=>[String(f.artifact_key),String(f.oid)]))};
}

function* projectOrderReview(g:Graph,s:Scope,e:Entity,visible:Set<string>,cut:number):Program<{
    resultRefs:Ref[];acceptanceState:AcceptanceState;accepted?:AcceptedResult}>{
  const resultRefs:Ref[]=[];
  const artifacts=[...g.nodes.values()].filter(i=>producerOutput(i) && !(i.key.startsWith("n.")&&!i.refs.some(ref=>ref.kind==="artifact")) && visible.has(i.key)&&contains(g,e.key,i.key)&&owningOrder(g,i).key===e.key);
  if(artifacts.length>20)return fail("PAYLOAD_TOO_LARGE","A work order exceeds this contract's artifact count.");
  if(!artifacts.length)return {resultRefs,acceptanceState:"none"};
  const current=yield* observedResults(g,e,cut);
  const states=new Set<AcceptanceState>();
  let accepted:AcceptedResult|undefined,acceptedAt=-1,matched=0;
  for(const item of artifacts){
    try{
      const object=oid(item,"artifact");
      resultRefs.push({id:id(g,item),digest:reviewObject(object,12*1024*1024).digest});
      if(current&&current.files.get(item.key)!==object)continue;
      matched++;
      const reviews=yield* markers(g,visible,item.origin!,cut);
      const reviewed=new Set<string>();
      let latest=-1,state:AcceptanceState="none";
      for(const marker of reviews){
        const {data,active}=yield* readDecision(g,s,marker,cut);
        const time=Date.parse(data.recordedAt??"");
        if(!data.validForReadPoint||!Number.isFinite(time)||data.independence!=="verified"||
            data.producerWorkOrderId!==id(g,e)||active.item.key!==item.key||marker.parent!==e.key){
          states.add("stale");continue;
        }
        reviewed.add(data.reviewWorkOrderId);
        if(current){
          const {proof}=yield* nativeReview(data.evidenceRef.id);
          const producer=isRecord(proof.evidence)?proof.evidence.producer:null;
          if(!isRecord(producer)||producer.threadId!==current.thread)continue;
        }
        if(time<latest)continue;
        if(time===latest){states.add("stale");continue;}
        latest=time;
        state=data.decision==="accepted"?"independently_accepted":"rejected";
        if(data.decision==="accepted"&&time>acceptedAt){
          accepted={artifactKey:item.key,oid:object,eventId:data.evidenceRef.id};acceptedAt=time;
        }
      }
      const requests=yield* rows("SELECT review_origin FROM sobol_office_review_requests WHERE artifact_origin=?",item.origin!);
      if(requests.some(r=>[...g.nodes.values()].some(n=>visible.has(n.key)&&n.origin===r.review_origin&&!reviewed.has(id(g,n)))))
        states.add("requested");
      states.add(state);
    }catch(error){if(!(error instanceof OfficeFault))throw error;states.add("unavailable");}
  }
  if(current&&(!matched||matched!==current.files.size))states.add("stale");
  if(states.has("independently_accepted")&&states.has("none")&&!states.has("requested"))states.add("stale");
  for(const status of ["unavailable","stale","rejected","requested","none"] as const)
    if(states.has(status))return {resultRefs,acceptanceState:status};
  return accepted?{resultRefs,acceptanceState:"independently_accepted",accepted}:{resultRefs,acceptanceState:"none"};
}

export function* orderEvidence(g:Graph,s:Scope,e:Entity,visible:Set<string>,cut:number) {
  const {resultRefs,acceptanceState}=yield* projectOrderReview(g,s,e,visible,cut);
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
