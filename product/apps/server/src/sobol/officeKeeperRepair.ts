import {remainingDelegatedAttempts} from "./delegation.ts";
import {authorize,contains,fail,keyOf,rows,type Actor,type Program,type Scope} from "./officeAuthority.ts";
import {delegatedKeeperChild} from "./officeKeeperReview.ts";
import {officeRepairEvidence} from "./officeRepairEvidence.ts";
import {managedWitness} from "./officeReviewerIdentity.ts";
import {parseInstanceId,type Graph,type OrgRow} from "./orgTime.ts";

export type ResumeAuthority={grantScope:Scope;priorModel:string|null;marker:string|null};

/** A guardian's grant stays on its own order. The only cross-order control is a signed return to the same producer. */
export function* authorizeResume(actor:Actor,branch:OrgRow,scope:Scope,g:Graph):Program<ResumeAuthority>{
  const own={...scope,rootId:actor.workOrder??null,extent:"subtree" as const};
  if(!actor.workOrder || parseInstanceId(actor.workOrder)?.namespace!==g.namespace || scope.extent!=="self" || !scope.rootId ||
     contains(g,keyOf(g,actor.workOrder),keyOf(g,scope.rootId)) ||
     !(yield* delegatedKeeperChild(actor,g,own,scope.rootId))){
    yield* authorize(actor,branch,scope,"sobol:control",g);
    return {grantScope:scope,priorModel:null,marker:null};
  }
  yield* authorize(actor,branch,own,"sobol:control",g);
  const [prior]=yield* rows(`SELECT j.thread,j.model_id,a.generation+1 AS generation FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation WHERE j.order_id=? AND a.branch=? AND j.settled=1
    AND j.sealed_tree IS NOT NULL ORDER BY j.rowid DESC LIMIT 1`,scope.rootId,g.branch);
  if(!prior || !(yield* managedWitness(scope.rootId,prior.thread,prior.generation)))
    fail("EVIDENCE_INVALID","The delegated producer has no completed native result.");
  const repair=yield* officeRepairEvidence(g,keyOf(g,scope.rootId)!,String(prior.thread));
  if(!repair)fail("EVIDENCE_INVALID","The delegated producer has no current independently signed return.");
  const remaining=yield* remainingDelegatedAttempts(scope.rootId);
  if(remaining===undefined || remaining<1)fail("INSUFFICIENT_BUDGET","The original delegated allowance is exhausted.");
  yield* authorize(actor,branch,own,"sobol:model:select:"+String(prior.model_id),g);
  return {grantScope:own,priorModel:String(prior.model_id),marker:repair.marker};
}
