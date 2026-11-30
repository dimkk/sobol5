import {checkDelegatedOrder} from "./delegation.ts";
import {contains,fail,keyOf,rows,type Actor,type Program,type Scope} from "./officeAuthority.ts";
import {managedWitness,reviewWorker} from "./officeReviewerIdentity.ts";
import {instanceId,type Graph} from "./orgTime.ts";
import {isRecord} from "./intent.ts";

/** Resolve a keeper's own direct delegation for a typed operation on that child. */
export function* delegatedKeeperChild(actor:Actor,g:Graph,scope:Scope,childId:string):Program<boolean>{
  if(!actor.workOrder || scope.rootId!==actor.workOrder || scope.extent!=="subtree" ||
     !actor.principal.startsWith("native:"))return false;
  const actorKey=keyOf(g,actor.workOrder)!,childKey=keyOf(g,childId)!;
  const child=g.nodes.get(childKey),work=g.nodes.get(actorKey);
  if(child?.kind!=="order"||work?.kind!=="order" || contains(g,actorKey,childKey))return false;
  if(!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_delegate_bounds'")).length)return false;
  const [bound]=yield* rows(`SELECT b.parent,b.target,d.lineage FROM sobol_control_delegate_bounds b
    JOIN sobol_delegation_grants d ON d.work_order=b.work AND d.parent_order=b.parent
    WHERE b.work=? AND d.state='active'`,childId);
  if(!bound)return false;
  const target=JSON.parse(String(bound.target)),line=JSON.parse(String(bound.lineage));
  if(!isRecord(line)||typeof line.keeper!=="string"||typeof line.module!=="string"||
    target.organizationId!==scope.organizationId||target.branchId!==g.branch||target.extent!=="subtree"||
    !contains(g,keyOf(g,target.rootId),childKey))return false;
  const parentKey=keyOf(g,String(bound.parent))!,parent=g.nodes.get(parentKey);
  if(parent?.kind!=="order")return false;
  const edges=child.links.filter(l=>l.rel==="parent-order"),from=work.links.filter(l=>l.rel==="parent-order");
  const keeper=reviewWorker(g,parent),current=reviewWorker(g,work);
  if(edges.length!==1||edges[0]!.external||edges[0]!.to!==parentKey||
     (work.key!==parentKey && (from.length!==1||from[0]!.external||from[0]!.to!==parentKey))||
     !keeper||!current||current.key!==keeper.key||instanceId(g.namespace,keeper.key)!==line.keeper)return false;
  return yield* checkDelegatedOrder(g.branch,childKey,childId);
}

/** The public grant stays on the keeper order. Only a settled result of its own direct child is visible here. */
export function* keeperReviewScope(actor:Actor,g:Graph,scope:Scope,order:string,artifact:string):Program<Scope>{
  if(!actor.workOrder || contains(g,keyOf(g,scope.rootId),keyOf(g,order)) ||
     !(yield* delegatedKeeperChild(actor,g,scope,order)))return scope;
  const item=g.nodes.get(keyOf(g,artifact)!);
  const refs=item?.refs.filter(r=>r.kind==="artifact");
  const [sealed]=refs?.length===1?yield* rows(`SELECT j.thread,a.generation+1 AS generation FROM sobol_control_native_results r
    JOIN sobol_control_native_orders j USING(thread) JOIN sobol_control_activations a ON a.id=j.activation
    WHERE j.order_id=? AND a.branch=? AND r.artifact_key=? AND r.oid=?
      AND j.settled=1 AND j.sealed_tree IS NOT NULL ORDER BY j.rowid DESC LIMIT 1`,order,g.branch,item!.key,refs[0]!.oid):[];
  if(!sealed || !(yield* managedWitness(order,sealed.thread,sealed.generation)))fail("EVIDENCE_INVALID","The keeper can request review only for its own child's sealed native result.");
  return {...scope,rootId:null,extent:"subtree"};
}
