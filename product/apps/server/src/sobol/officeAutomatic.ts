import { fail, hash, type Program } from "./officeAuthority.ts";
import { inheritedOfficeModel, instanceId, officeMemberProfile, type Graph, type OrgRow } from "./orgTime.ts";
import { reviewWorker } from "./officeReviewerIdentity.ts";

// Only the internal forecast can issue this decision. The model receives an
// opaque digest and expiry, never a review record, another goal or a grant.
export type AutomaticRoute={modelId:string;memberId:string;examDigest:string;expiresAtMs:number};
export type RouteChoice=string|null|AutomaticRoute;
// Writer-only set of pending physical orders. A non-null model constrains a
// manual appointment or signed return. This is neither a grant nor a ledger.
export type RouteBatch=ReadonlyMap<string,string|null>;
export type RoutePlan=(g:Graph,batch:RouteBatch)=>Program<ReadonlyMap<string,RouteChoice>>;

export function automaticMember(g:Graph,key:string) {
  const order=g.nodes.get(key);
  if(order?.kind!=="order")return;
  const profile=officeMemberProfile(g,key);
  if(!profile?.automatic && !order.links.some(link=>link.rel==="assigned" && !link.external &&
      officeMemberProfile(g,link.to)?.automatic))return;
  if(!profile?.automatic || reviewWorker(g,order)?.key!==profile.memberKey || inheritedOfficeModel(g,key))
    fail("MODEL_NOT_ALLOWED","Automatic routing conflicts with this assignment or an inherited model.");
  return instanceId(g.namespace,profile.memberKey);
}

export function automaticDecision(memberId:string,orderId:string,route:RouteChoice|undefined,nowMs:number) {
  if(!route || typeof route==="string" || route.memberId!==memberId || !/^t3\.[a-f0-9]{64}$/.test(route.modelId) ||
      !/^[a-f0-9]{64}$/.test(route.examDigest) || !Number.isSafeInteger(route.expiresAtMs) || route.expiresAtMs<=nowMs)
    fail("MODEL_NOT_ALLOWED","Automatic routing requires a current, measured qualification for this member.");
  return {digest:hash({orderId,route}),expiresAtMs:route.expiresAtMs};
}

export function automaticReceipt(job:OrgRow) {
  return typeof job.prompt==="string" && job.prompt.startsWith("{") ? JSON.parse(job.prompt).automaticRoute : undefined;
}

export function queuedAutomatic(g:Graph,job:OrgRow) {
  const member=automaticMember(g,String(job.order_key));
  const decision=automaticReceipt(job);
  if(!member && decision===undefined)return;
  if(!member || !decision || !Number.isSafeInteger(decision.expiresAtMs) || decision.expiresAtMs<=Date.now() ||
      !/^[a-f0-9]{64}$/.test(decision.digest))
    fail("MODEL_NOT_ALLOWED","The automatic assignment was changed or expired.");
  return {member,decision};
}
