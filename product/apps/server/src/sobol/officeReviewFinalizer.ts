import {createHash} from "node:crypto";
import type {SobolInput} from "@t3tools/contracts/sobol-office";
import {canonical,type Graph} from "./orgTime.ts";
import {fail,keyOf,rows,type Actor,type Program,type Scope} from "./officeAuthority.ts";
import {isRecord} from "./intent.ts";
import {reviewWorker} from "./officeReviewerIdentity.ts";
import {reviewObjectBytes} from "./officeReviewObjects.ts";

export const reviewFinalizationPath="sobol-review-finalization.json";

export function finalizerInput(prompt:unknown){
  if(typeof prompt!=="string" || !prompt.startsWith("{"))return null;
  const body:unknown=JSON.parse(prompt);
  const input=isRecord(body)?body.reviewInput:null;
  return isRecord(input) && input.path===reviewFinalizationPath?input:null;
}

export function* designatedFinalizer(order:string,prompt:unknown):Program<boolean>{
  const input=finalizerInput(prompt);
  if(!input || typeof input.oid!=="string" || typeof input.digest!=="string")return false;
  const [imported]=yield* rows(`SELECT 1 FROM sobol_control_input_imports WHERE json_extract(response,'$.workOrderId')=?
    AND json_extract(response,'$.purpose')='review-finalization' AND json_extract(response,'$.reviewInputPath')=? AND EXISTS(SELECT 1 FROM json_each(response,'$.inputs') f
    WHERE json_extract(f.value,'$.path')=? AND json_extract(f.value,'$.oid')=? AND json_extract(f.value,'$.digest')=?) LIMIT 1`,
    order,reviewFinalizationPath,reviewFinalizationPath,input.oid,input.digest);
  return !!imported;
}

export function* emptyNativeToolEscrow(order:string):Program<boolean>{
  if(!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_delegation_grants'")).length)return false;
  const [grant]=yield* rows("SELECT actions,state FROM sobol_delegation_grants WHERE work_order=?",order);
  return grant?.state==="active" && grant.actions==="[]";
}

export function* pinnedFinalizerIdentity(actor:Actor,g:Graph,scope:Scope,args:SobolInput<"acceptance.record">["args"]):Program<string|undefined>{
  if(!actor.finalizationThread)return;
  if(!actor.workOrder||scope.rootId!==actor.workOrder||actor.principal!=="native:"+actor.finalizationThread)
    fail("FORBIDDEN","Finalization requires its own live managed work-order scope.");
  const [job]=yield* rows(`SELECT j.prompt FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
    WHERE j.thread=? AND j.order_id=? AND a.branch=? AND j.attempt IS NOT NULL AND j.settled=0`,actor.finalizationThread,actor.workOrder,g.branch);
  const input=finalizerInput(job?.prompt);
  if(!input || typeof input.oid!=="string" || typeof input.digest!=="string")fail("EVIDENCE_INVALID","Finalization lacks an immutable designated input.");
  if(!(yield* designatedFinalizer(actor.workOrder,job?.prompt)))fail("EVIDENCE_INVALID","The owner did not designate this terminal tuple for the live order.");
  const bytes=reviewObjectBytes(input.oid,32768);
  if(input.digest!=="sha256:"+createHash("sha256").update(bytes).digest("hex") ||
     !bytes.equals(Buffer.from(canonical({format:"sobol.review-finalization.v1",args}))))
    fail("EVIDENCE_INVALID","The requested decision differs from the sealed terminal tuple.");
  const finalizer=g.nodes.get(keyOf(g,actor.workOrder)!)!,reviewer=g.nodes.get(keyOf(g,args.reviewWorkOrderId)!)!;
  const parents=finalizer.links.filter(l=>l.rel==="parent-order");
  const original=reviewWorker(g,reviewer),current=reviewWorker(g,finalizer);
  if(reviewer.kind!=="order"||parents.length!==1||parents[0]!.external||parents[0]!.to!==reviewer.key||
     !original?.origin||original.kind!=="matryoshka"||current?.origin!==original.origin)
    fail("FORBIDDEN","Finalization must be assigned to the original reviewer's independent identity.");
  return original.origin;
}
