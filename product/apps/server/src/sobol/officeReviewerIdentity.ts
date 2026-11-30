import {instanceId,type Graph,type OrgRow} from "./orgTime.ts";
import {rows,contains,fail,type Program} from "./officeAuthority.ts";
import {fact,type ReviewFact} from "./reviewProof.ts";
import {isRecord} from "./intent.ts";
type Entity=NonNullable<ReturnType<Graph["nodes"]["get"]>>;
const id=(g:Graph,e:Entity)=>instanceId(g.namespace,e.key);
export function* managedWitness(orderId:string,thread:unknown,generation:unknown):Program<OrgRow|undefined>{
  if(!thread||typeof thread!=="string"||!Number.isSafeInteger(generation)||!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_orders'")).length)return;
  const [job]=yield* rows(`SELECT j.*,a.branch,a.revision AS issued_revision,a.generation+1 AS generation FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation
    JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread AND r.status='completed'
    JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=j.attempt AND t.run_id=j.run AND t.thread_id=j.thread
      AND t.provider_thread_id=j.provider_thread AND t.status='completed'
    JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id=j.provider_thread AND p.thread_id=j.thread
      AND json_extract(p.payload_json,'$.providerInstanceId')=j.instance
      AND json_extract(p.payload_json,'$.nativeThreadRef.nativeId')=j.native_session
      AND json_extract(p.payload_json,'$.nativeThreadRef.strength')='strong'
    WHERE j.order_id=? AND j.thread=? AND a.generation+1=? AND j.prepared=1 AND j.submitted=1 AND j.settled=1 AND j.sealed_tree IS NOT NULL`,
    orderId,thread,Number(generation));
  return job;
}

function owner(g:Graph,e:Entity):Entity|undefined{
  const assigned=e.links.filter(l=>l.rel==="assigned");
  if(assigned.length>1||assigned[0]?.external)return fail("EVIDENCE_INVALID","Native work order assignment is ambiguous.");
  if(assigned[0])return g.nodes.get(assigned[0].to);
  let p=e.parent;
  while(p){const entry=g.nodes.get(p);if(!entry)return;if(entry.kind==="matryoshka")return entry;p=entry.parent;}
}
export function* independentReviewIdentity(g:Graph,producer:Entity,reviewer:Entity,record:ReviewFact) {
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
