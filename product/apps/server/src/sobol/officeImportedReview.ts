import type {SobolOutput} from "@t3tools/contracts/sobol-office";
import {acceptedBinding,canonical as graphJson,instanceId,type Graph} from "./orgTime.ts";
import {contains,fail,hash,keyOf,OfficeFault,rows,type Program,type Scope} from "./officeAuthority.ts";
import type {ReattestationEnvelope} from "./reviewReattest.ts";
import {reviewObject} from "./officeReviewObjects.ts";
import {fact,signed} from "./reviewProof.ts";
import {isRecord} from "./intent.ts";

type Entity=NonNullable<ReturnType<Graph["nodes"]["get"]>>;
type Decision=Extract<SobolOutput<"acceptance.get">,{data:unknown}>["data"]["decision"];
function check(value:unknown,message:string):asserts value {
  if(!value)fail("EVIDENCE_INVALID",message);
}
function linked(g:Graph,e:Entity,relation:string){
  const links=e.links.filter(l=>l.rel===relation);
  return links.length===1&&!links[0]!.external?g.nodes.get(links[0]!.to):undefined;
}
export function isTransportedMarker(g:Graph,marker:Entity){
  const decision=g.imported&&linked(g,marker,"native-review");
  return !!decision&&g.imported!.decisions.has(hash(decision));
}
function elements(g:Graph,decision:Entity){
  const item=linked(g,decision,"result"),criteria=linked(g,decision,"criteria");
  check(decision.kind==="acceptance"&&decision.state==="verified-accepted"&&decision.text&&item?.kind==="artifact"&&criteria?.kind==="criteria",
    "The archive lacks the native accepted decision, artifact or criteria.");
  const binding:unknown=JSON.parse(decision.text);
  check(isRecord(binding)&&isRecord(binding.managed),"There is no managed review in this archived decision.");
  const m=binding.managed;
  check(m.format==="sobol.office.managed-review.v1"&&typeof m.spki==="string"&&typeof m.producerOrigin==="string"&&typeof m.reviewerOrigin==="string"&&
    typeof m.reviewerIdentity==="string"&&typeof m.eventId==="string"&&typeof m.recordedAt==="string"&&Number.isSafeInteger(m.criteriaRevision)&&
    isRecord(m.plan)&&typeof m.plan.digest==="string"&&Array.isArray(m.plan.steps)&&m.plan.digest==="sha256:"+hash({steps:m.plan.steps}),
    "The sealed issuer's managed plan or identities are unavailable.");
  const members=(origin:unknown)=>[...g.nodes.values()].filter(e=>e.origin===origin);
  const producers=members(m.producerOrigin),reviewers=members(m.reviewerOrigin),workers=members(m.reviewerIdentity);
  const producer=producers[0],reviewer=reviewers[0];
  check(producers.length===1&&reviewers.length===1&&workers.length===1&&workers[0]!.kind==="matryoshka"&&
    producer?.kind==="order"&&reviewer?.kind==="order"&&producer.origin!==reviewer.origin&&decision.parent===producer.key&&
    contains(g,producer.key,item.key)&&contains(g,producer.key,criteria.key)&&item.state!=="input",
    "The archive lacks the independent work orders or result provenance.");
  const markerKey="d."+hash(["sobol.office.review.v1",producer.origin,reviewer.origin,m.eventId,"sha256:"+binding.verifiedReceipt]).slice(0,38);
  const marker=g.nodes.get(markerKey);
  check(marker?.kind==="decision"&&marker.state==="accepted"&&marker.parent===producer.key&&linked(g,marker,"native-review")?.key===decision.key&&
    linked(g,marker,"review-order")?.key===reviewer.key&&marker.text===graphJson({officeV1:{review:{id:m.eventId,digest:"sha256:"+binding.verifiedReceipt}}}),
    "The independent Office decision does not bind the archived native verdict.");
  return {decision,item,criteria,producer,reviewer,worker:workers[0]!,marker,binding,m};
}

export function* verifyManagedReattestation(g:Graph,snapshot:Record<string,unknown>,envelope:ReattestationEnvelope){
  const {cmd,proof}=fact(envelope.record),decision=g.nodes.get(cmd.key);
  check(decision && envelope.sourceReceiptOid && envelope.sourceReceipt,"Missing original independent signed result.");
  const x=elements(g,decision),{item,criteria,producer,reviewer,marker,m,binding}=x;
  const [origin]=yield* rows("SELECT source_branch,source_namespace,native_digest,manifest_digest FROM sobol_control_restores WHERE branch=?",g.branch);
  check(origin && origin.native_digest===envelope.checkpoint&&snapshot.sourceId===origin.source_namespace&&snapshot.source===origin.source_branch&&g.imported?.checkpoint===envelope.checkpoint,
    "The receiving branch has no verified local import of this checkpoint.");
  const original=signed(envelope.sourceReceipt,String(m.spki));
  const attestation=isRecord(proof.evidence)?proof.evidence.reattest:null;
  const observations=isRecord(proof.evidence)?proof.evidence.observations:null;
  check(isRecord(attestation)&&isRecord(observations)&&Object.keys(observations).length>0&&attestation.format==="sobol.office.managed-reattest.v1"&&
    attestation.sourceReceiptDigest==="sha256:"+original.proof&&attestation.sourceSigner===original.principal&&
    attestation.sourceDecisionOrigin===decision.origin&&attestation.receiverBranch===g.branch&&attestation.checkpoint===envelope.checkpoint&&
    attestation.manifestDigest===origin.manifest_digest&&/^sha256:[a-f0-9]{64}$/.test(String(origin.manifest_digest))&&original.principal!==proof.principal,
    "The new verifier must sign its observation, the original proof and the exact receiving branch and manifest.");
  check(proof.decision==="accepted"&&original.decision==="accepted"&&proof.generation===original.generation&&
    proof.workOrderId===original.workOrderId&&proof.artifact===original.artifact&&proof.input===original.input&&proof.criteria===original.criteria&&proof.plan===original.plan&&
    typeof m.issuerNamespace==="string"&&instanceId(m.issuerNamespace,producer.key)===original.workOrderId&&item.key===cmd.result&&criteria.key===cmd.criteria&&producer.key===cmd.order&&
    isRecord(m.plan)&&m.plan.revision===cmd.expectedPlanRevision&&m.plan.digest==="sha256:"+original.plan,
    "The receiving verifier measured a different native result tuple.");
  const w=isRecord(original.evidence)?original.evidence.producer:null,r=isRecord(original.evidence)?original.evidence.reviewer:null;
  check(isRecord(w)&&isRecord(r)&&w.workOrderId===original.workOrderId&&r.workOrderId===instanceId(m.issuerNamespace,reviewer.key)&&
    w.threadId!==r.threadId&&w.attemptId!==r.attemptId&&w.runId!==r.runId,"The original signature lacks two independent native runs.");
  const pins=[{kind:"evidence",oid:envelope.sourceReceiptOid},{kind:"criteria",oid:cmd.criteriaOid},{kind:"input",oid:cmd.inputOid}];
  check(binding.format==="sobol.org.acceptance.v1"&&binding.mode==="verified"&&binding.result===item.origin&&binding.criteria===criteria.origin&&
    binding.artifactVersion===hash(item)&&binding.criteriaVersion===hash(criteria)&&binding.verifiedReceipt===original.proof&&
    graphJson(binding.artifactRefs)===graphJson(item.refs)&&graphJson(binding.criteriaRefs)===graphJson([pins[1]])&&
    graphJson(binding.evidence)===graphJson(pins[0])&&graphJson(decision.refs)===graphJson(pins)&&graphJson(marker.refs)===graphJson([pins[0]])&&
    item.refs.filter(v=>v.kind==="artifact").length===1&&item.refs.some(v=>v.kind==="artifact"&&v.oid===cmd.artifactOid),
    "The archived source does not own these exact Git evidence objects.");
  check(Array.isArray(snapshot.entities),"Missing canonical snapshot entities.");
  const originals=new Map(snapshot.entities.filter(isRecord).map(e=>[e.key,e]));
  for(const e of [decision,item,criteria,producer,reviewer,marker,x.worker]){
    const archived=originals.get(e.key);
    check(archived&&hash(archived)===hash(e),"The immutable source review differs from the verified checkpoint.");
  }
  return x;
}

export function* importedDecision(g:Graph,s:Scope,marker:Entity){
  const decision=linked(g,marker,"native-review");
  check(g.imported&&decision,"No imported review at this cut.");
  const x=elements(g,decision),{producer,reviewer,item,criteria,binding,m}=x;
  check(x.marker.key===marker.key,"Invalid imported Office marker.");
  for(const e of [producer,reviewer,item,criteria,decision,marker]){
    const root=keyOf(g,s.rootId);
    if(s.extent==="self"?root!==e.key:!contains(g,root,e.key))return fail("FORBIDDEN","The review crosses the authorized scope.");
  }
  const [ack]=yield* rows(`SELECT reply FROM sobol_org_receipts WHERE request GLOB 'sobol.reattest:*' AND json_extract(reply,'$.namespace')=?
    AND json_extract(reply,'$.checkpoint')=? AND json_extract(reply,'$.digest')=? AND json_type(reply,'$.envelope.sourceReceiptOid')='text' LIMIT 1`,
    g.namespace,g.imported.checkpoint,hash(decision));
  check(ack,"No receiver-local independent reattestation exists for these bytes.");
  const event=JSON.parse(String(ack.reply));
  const {cmd,proof}=fact(event.envelope.record);
  check(event.result==="verified"&&event.proof===proof.proof&&event.principal===proof.principal&&proof.decision==="accepted","Invalid receiver-local proof.");
  yield* acceptedBinding(g,item.key,decision.key);
  const id=(e:Entity)=>instanceId(g.namespace,e.key);
  const data:Decision={id:id(marker),producerWorkOrderId:id(producer),reviewWorkOrderId:id(reviewer),artifactRef:{id:id(item),digest:"sha256:"+proof.artifact},
    criteriaRef:{id:id(criteria),revision:Number(m.criteriaRevision),digest:"sha256:"+proof.criteria},evidenceRef:{id:String(m.eventId),digest:"sha256:"+binding.verifiedReceipt},
    decision:"accepted",mode:"independent",independence:"verified",reviewerIdentityRef:String(m.reviewerIdentity),recordedAt:String(m.recordedAt),validForReadPoint:true};
  try{
    for(const [oid,limit,sha] of [[cmd.artifactOid,12*1024*1024,proof.artifact],[cmd.criteriaOid,65536,proof.criteria],[cmd.inputOid,262144,proof.input],
      [String(event.envelope.sourceReceiptOid),65536,String(binding.verifiedReceipt)],[cmd.receiptOid,65536,proof.proof]] as const){
      if(reviewObject(oid,limit,true).digest!=="sha256:"+sha)data.validForReadPoint=false;
    }
  }catch(e){if(!(e instanceof OfficeFault))throw e;data.validForReadPoint=false;}
  return {data,active:{item,criteria,decision}};
}

export function* importedMarkers(g:Graph,visible:Set<string>,origin:string):Program<Entity[]>{
  if(!g.imported)return [];
  const result:Entity[]=[];
  for(const marker of g.nodes.values()){
    if(!visible.has(marker.key)||marker.kind!=="decision"||marker.state!=="accepted"||!/^d\.[0-9a-f]{38}$/.test(marker.key))continue;
    const decision=linked(g,marker,"native-review"),item=decision&&linked(g,decision,"result");
    if(!decision||item?.origin!==origin)continue;
    const [ack]=yield* rows(`SELECT 1 FROM sobol_org_receipts WHERE request GLOB 'sobol.reattest:*' AND json_extract(reply,'$.namespace')=?
      AND json_extract(reply,'$.checkpoint')=? AND json_extract(reply,'$.digest')=? AND json_type(reply,'$.envelope.sourceReceiptOid')='text' LIMIT 1`,
      g.namespace,g.imported.checkpoint,hash(decision));
    if(ack)result.push(marker);
  }
  return result;
}
