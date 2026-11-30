import { nativeOfficeActor, nativeOwnerProvisioningActor } from "./officeNativeAdmission.ts";
import { officeDigestHex } from "./officePlatform.ts";
import {hostFenceReason} from "./officeHostGuard.ts";
import {canonical,historicalOrgGraph,instanceId,parseInstanceId,type OrgQuery,type OrgRow,type Graph} from "./orgTime.ts";

export type OfficeCaller = {channel:"office"|"mcp";sessionId:string}
  | {channel:"mcp";threadId:string;providerInstanceId:string;registryCredentialId:string}
  | {channel:"mcp";threadId:string;providerInstanceId:string;providerSessionId:string;nativeSessionId?:string;generation?:number;workOrderId?:string};
export type Program<T> = Generator<OrgQuery,T,OrgRow[]>;
export type Scope = {organizationId:string;branchId:string;rootId:string|null;extent:"self"|"subtree"};
export type Actor = {principal:string;owner:boolean;epoch:number;write:boolean;workOrder?:string;homeBranch?:string};
// The standalone SQLite executor throws the same typed fault before an Effect runtime exists.
// @effect-diagnostics-next-line extendsNativeError:off
export class OfficeFault extends Error {
  readonly _tag = "OfficeFault";
  readonly code:string;
  constructor(code:string,detail:string){super(detail);this.code=code;}
}
export function fail(code:string,detail:string):never{throw new OfficeFault(code,detail);}
export const hash=(value:unknown)=>officeDigestHex(canonical(value));
export function* rows(sql:string,...params:(string|number|null)[]):Program<OrgRow[]>{return yield {sql,params};}
// Durable receipt and charge times come from the connection holding the transaction.
export function* officeRecordedAt(): Program<string> {
  const [time] = yield* rows("SELECT strftime('%Y-%m-%dT%H:%M:%fZ','now') AS value");
  return String(time!.value);
}
export function* officeWallMillis(): Program<number> {
  const [time] = yield* rows("SELECT CAST(round(unixepoch('subsec') * 1000) AS INTEGER) AS value");
  return Number(time!.value);
}
export function* identify(caller:OfficeCaller, forOwnerProvisioning=false):Program<Actor>{
  if ("sessionId" in caller) {
    const [row]=yield* rows(`SELECT subject,scopes FROM auth_sessions WHERE session_id=?
      AND revoked_at IS NULL AND julianday(expires_at)>julianday('now')`,caller.sessionId);
    if(!row) fail("UNAUTHENTICATED","Native session expired or revoked.");
    const scopes=JSON.parse(String(row.scopes)) as string[];
    const owner=["desktop-bootstrap","administrative-bootstrap"].includes(String(row.subject))
      && scopes.includes("access:write");
    return {owner,epoch:0,write:owner||scopes.includes("orchestration:operate"),principal:owner?"installation-owner":"session:"+hash(caller.sessionId)};
  }
  if ("registryCredentialId" in caller) {
    const actor = yield* nativeOfficeActor(caller.threadId,caller.providerInstanceId,caller.registryCredentialId);
    return actor ?? fail("BINDING_STALE","No active managed work order for this T3 credential.");
  }
  if (forOwnerProvisioning) {
    const actor = yield* nativeOwnerProvisioningActor(caller.threadId,caller.providerInstanceId,caller.providerSessionId);
    if (actor) return actor;
  }
  if(!forOwnerProvisioning && (!caller.nativeSessionId || !caller.workOrderId || !Number.isSafeInteger(caller.generation)))
    fail("BINDING_STALE","Provider grant proof is incomplete.");
  const [b]=yield* rows(`SELECT b.command_digest,b.generation,b.work_order_id,b.native_session_id FROM sobol_bindings b
    JOIN orchestration_v2_projection_threads t ON t.thread_id=b.thread_id AND t.archived_at IS NULL
      AND t.deleted_at IS NULL AND t.active_provider_thread_id=b.provider_thread_id
    JOIN orchestration_v2_projection_runs r ON r.run_id=b.run_id AND r.thread_id=b.thread_id AND r.status='running'
    JOIN orchestration_v2_projection_run_attempts a ON a.run_id=r.run_id AND a.attempt_id=b.attempt_id
      AND a.attempt_id=json_extract(r.payload_json,'$.activeAttemptId') AND a.thread_id=b.thread_id
      AND a.provider_thread_id=b.provider_thread_id AND a.status='running'
    JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id=b.provider_thread_id
      AND p.thread_id=b.thread_id AND p.status='active' AND p.owner_node_id IS NULL
      AND json_extract(p.payload_json,'$.providerInstanceId')=b.provider_instance_id
      AND json_extract(p.payload_json,'$.nativeThreadRef.strength')='strong'
      AND json_extract(p.payload_json,'$.nativeThreadRef.nativeId')=b.native_session_id
    WHERE b.thread_id=? AND p.provider_session_id=? AND b.provider_instance_id=?`,
    caller.threadId,caller.providerSessionId,caller.providerInstanceId);
  if(!b || (!forOwnerProvisioning && (b.native_session_id!==caller.nativeSessionId || b.work_order_id!==caller.workOrderId || b.generation!==caller.generation))) fail("BINDING_STALE","No current native provider binding.");
  const parsed=parseInstanceId(String(b.work_order_id));
  if(parsed){
    const [branch]=yield* rows("SELECT branch FROM sobol_org_branches WHERE namespace=?",parsed.namespace);
    if(!branch || (yield* hostFenceReason(String(branch.branch))))fail("BINDING_STALE","Provider host authority is fenced");
  }
  return {owner:false,write:true,workOrder:String(b.work_order_id),epoch:Number(b.generation),principal:"binding:"+String(b.command_digest)};
}
export function keyOf(graph:Graph,id:string|null):string|null{
  if(id===null)return null;
  for(const key of graph.nodes.keys())if(instanceId(graph.namespace,key)===id)return key;
  return fail("NOT_FOUND","Entity is unavailable.");
}
export function contains(graph:Graph,root:string|null,subject:string|null){
  if(root===null)return true;
  let cursor=subject;
  while(cursor!==null){
    if(root===cursor)return true;
    cursor=graph.nodes.get(cursor)?.parent??null;
  }
  return false;
}
function classForPermission(permission:string):string|null {
  if(permission.endsWith(":read"))return "read";
  if(permission==="sobol:work:write"||permission==="sobol:structure:write")return "produce";
  if(permission==="sobol:work:delegate")return "delegate";
  if(permission==="sobol:acceptance:request")return "request_review";
  return null;
}
export function* boundPermission(actor:Actor,permission:string):Program<void>{
  if(!actor.workOrder)return;
  const [table]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_delegate_bounds'");
  if(!table)return;
  const [bound]=yield* rows("SELECT classes FROM sobol_control_delegate_bounds WHERE work=?",actor.workOrder);
  if(bound && !JSON.parse(String(bound.classes)).includes(classForPermission(permission)))
    fail("FORBIDDEN","Delegated native work does not admit this action class.");
}
const advisorReads=new Set(["sobol:read","sobol:history:read","sobol:resources:read"]);

// Owner provisioning can address an enrolled advisor's research mandate. Each
// use rechecks its current assigned work, the issuer's exact stored grant and,
// for a child, the immutable receipt of the same principal's own scoped fork.
export function* officeGrantFits(actor:Actor,branch:OrgRow,g:Graph,root:string|null,permission:string):Program<boolean>{
  if(!actor.workOrder)return true;
  const order=parseInstanceId(actor.workOrder);
  if(!order)return false;
  if(order.namespace===g.namespace&&g.nodes.has(order.key)&&contains(g,order.key,root))return true;
  if(!actor.homeBranch)return false;
  const [home]=yield* rows("SELECT branch,org,advisor FROM sobol_control_branches WHERE branch=?",actor.homeBranch);
  if(!home?.advisor||home.org!==branch.org)return false;
  const source=yield* historicalOrgGraph(actor.homeBranch);
  if(source.namespace!==order.namespace)return false;
  const work=source.nodes.get(order.key),advisor=source.nodes.get(String(home.advisor));
  const assignment=work?.links.filter(link=>link.rel==="assigned");
  if(work?.kind!=="order"||advisor?.kind!=="matryoshka"||assignment?.length!==1||assignment[0]!.external||assignment[0]!.to!==advisor.key)return false;
  const module=(key:string|null)=>{const node=key===null?undefined:source.nodes.get(key);return node?.kind==="organization"&&node.parent!==null;};
  if(g.branch===actor.homeBranch)return module(root)&&(advisorReads.has(permission)||permission==="sobol:branch:fork"||permission==="sobol:budget:allocate");
  if(!advisorReads.has(permission)&&!["sobol:branch:configure","sobol:budget:allocate","sobol:control"].includes(permission)&&
     !/^sobol:model:select:t3\.[a-f0-9]{64}$/.test(permission))return false;
  const [origin]=yield* rows(`SELECT p.root FROM sobol_control_lineage l
    JOIN sobol_control_points p ON p.id=l.checkpoint_id AND p.branch=l.parent_branch
    JOIN sobol_control_commits c ON c.operation_id=l.publication_id AND c.branch=l.branch AND c.operation='branch.fork'
    WHERE l.branch=? AND l.parent_branch=? AND c.principal=? AND json_extract(c.receipt,'$.status')='succeeded'`,
    g.branch,actor.homeBranch,actor.principal);
  if(!origin||origin.root===null||!source.nodes.has(String(origin.root)))return false;
  const parents=yield* rows("SELECT root FROM sobol_control_grants WHERE branch=? AND principal=? AND epoch=? AND permission='sobol:branch:fork'",
    actor.homeBranch,actor.principal,actor.epoch);
  return parents.some(p=>typeof p.root==="string"&&module(p.root)&&contains(source,p.root,String(origin.root)));
}
export function* authorize(actor:Actor,branch:OrgRow,scope:Scope,permission:string,g:Graph):Program<void>{
  yield* boundPermission(actor,permission);
  if(!actor.write && !permission.endsWith(":read"))fail("FORBIDDEN","The native session is read-only.");
  if(!permission.endsWith(":read") && (yield* hostFenceReason(scope.branchId))==="source-retired")fail("BINDING_STALE","source-retired");
  if(scope.organizationId!==branch.org)fail("FORBIDDEN","Scope is unavailable.");
  if(actor.owner && actor.principal===branch.creator){keyOf(g,scope.rootId);return;}
  const grants=yield* rows("SELECT root FROM sobol_control_grants WHERE principal=? AND branch=? AND epoch=? AND permission=?",
    actor.principal,scope.branchId,actor.epoch,permission);
  if(!grants.length)fail("FORBIDDEN","Permission is unavailable.");
  const key=keyOf(g,scope.rootId);
  for(const grant of grants){
    const root=grant.root===""?null:String(grant.root);
    if(contains(g,root,key)&&(!actor.homeBranch||(yield* officeGrantFits(actor,branch,g,root,permission))))return;
  }
  fail("FORBIDDEN","Permission is unavailable.");
}
