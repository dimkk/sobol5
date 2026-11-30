import type {Graph} from "./orgTime.ts";
import {instanceId} from "./orgTime.ts";
import {rows,fail,type Program,type Scope} from "./officeAuthority.ts";
import {readDecision,nativeReview} from "./officeAcceptance.ts";
import {reviewObjectBytes} from "./officeReviewObjects.ts";
import {signedRepairImages,type RepairAsset} from "./officeSignedAssets.ts";
import {canonical} from "./reviewProof.ts";
import {isRecord} from "./intent.ts";

export type RepairEvidence={marker:string;report:string;assets:RepairAsset[]};

/** Called during native admission on the already authorized producer and sealed T3 thread. */
export function* officeRepairEvidence(g:Graph,producerKey:string,previousThread:string):Program<RepairEvidence|null>{
  const order=g.nodes.get(producerKey);
  if(!order||order.kind!=="order")return null;
  const [branch]=yield* rows("SELECT org FROM sobol_control_branches WHERE branch=?",g.branch);
  if(!branch)return null;
  const scope:Scope={organizationId:String(branch.org),branchId:g.branch,rootId:null,extent:"subtree"};
  const records=yield* rows(`SELECT r.marker_origin,r.event_id FROM sobol_office_review_requests q
    JOIN sobol_office_review_records r ON r.review_origin=q.review_origin
    JOIN orchestration_events e ON e.event_id=r.event_id
    WHERE q.producer_origin=? ORDER BY e.sequence DESC`,order.origin!);
  const markers=new Map([...g.nodes.values()].filter(e=>e.kind==="decision"&&e.parent===producerKey).map(e=>[e.origin,e]));
  for(const row of records){
    const marker=markers.get(String(row.marker_origin));
    if(!marker)continue;
    const native=yield* nativeReview(String(row.event_id));
    const {proof,cmd}=native;
    if(!isRecord(proof.evidence)||!isRecord(proof.evidence.producer)||proof.evidence.producer.threadId!==previousThread)continue;
    if(proof.workOrderId!==instanceId(g.namespace,producerKey)||cmd.branch!==g.branch)return null;
    const {data,active}=yield* readDecision(g,scope,marker);
    // A later valid terminal decision supersedes earlier complaints for this sealed attempt.
    if(!data.validForReadPoint||data.decision!=="rejected"||proof.decision!=="repair")return null;
    const [physical]=yield* rows("SELECT 1 FROM sobol_control_native_results WHERE thread=? AND artifact_key=? AND oid=?",previousThread,active.item.key,cmd.artifactOid);
    if(!physical)return fail("EVIDENCE_INVALID","The rejected bytes do not come from the previous sealed T3 thread.");
    const report=canonical(native.record.receipt);
    if(!reviewObjectBytes(cmd.receiptOid,65536).equals(Buffer.from(report)))
      return fail("EVIDENCE_INVALID","Signed native repair report differs from its pinned Git bytes.");
    const images=signedRepairImages(proof.evidence);
    for(const image of images)if(!marker.refs.some(ref=>ref.kind==="review-image"&&ref.oid===image.oid))
      return fail("EVIDENCE_INVALID","The repair screenshot is outside this committed review.");
    return {marker:instanceId(g.namespace,marker.key),report,assets:[{name:"review.json",oid:cmd.receiptOid,mediaType:"application/json"},...images]};
  }
  return null;
}
