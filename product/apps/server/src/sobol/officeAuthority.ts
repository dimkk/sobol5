import { nativeOfficeActor, nativeOwnerProvisioningActor } from "./officeNativeAdmission.ts";
import { advisorGrant, inIssuedOrder } from "./officeAdvisorGrant.ts";
import {checkDelegatedOrder,enrolledAdvisorExam} from "./delegation.ts";
import {createHash} from "node:crypto";
import {hostFenceReason} from "./officeHostGuard.ts";
import {canonical,instanceId,orgAdmissionProgram,type OrgQuery,type OrgRow,type Graph} from "./orgTime.ts";

export type OfficeCaller = {channel:"office"|"mcp";sessionId:string}
  | {channel:"mcp";threadId:string;providerInstanceId:string;registryCredentialId:string}
  | {channel:"mcp";threadId:string;providerInstanceId:string;providerSessionId:string;nativeSessionId?:string;generation?:number;workOrderId?:string};
export type Program<T> = Generator<OrgQuery,T,OrgRow[]>;
export type Scope = {organizationId:string;branchId:string;rootId:string|null;extent:"self"|"subtree"};
export type Actor = {principal:string;owner:boolean;epoch:number;write:boolean;workOrder?:string;finalizationThread?:string};
export class OfficeFault extends Error {
  readonly code:string;
  constructor(code:string,detail:string){super(detail);this.code=code;}
}
export function fail(code:string,detail:string):never{throw new OfficeFault(code,detail);}
export const hash=(value:unknown)=>createHash("sha256").update(canonical(value)).digest("hex");
export function* rows(sql:string,...params:(string|number|null)[]):Program<OrgRow[]>{return yield {sql,params};}
export function* identify(caller:OfficeCaller, forOwnerProvisioning=false, pendingResume?:string):Program<Actor>{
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
    const actor = yield* nativeOfficeActor(caller.threadId,caller.providerInstanceId,caller.registryCredentialId,false,pendingResume);
    if(actor?.workOrder && (yield* enrolledAdvisorExam(actor.workOrder)))fail("FORBIDDEN","No Office operations during an advisor exam.");
    return actor ?? fail("BINDING_STALE","No active managed work order for this T3 credential.");
  }
  if (forOwnerProvisioning) {
    const actor = yield* nativeOwnerProvisioningActor(caller.threadId,caller.providerInstanceId,caller.providerSessionId);
    if(actor?.workOrder && (yield* enrolledAdvisorExam(actor.workOrder)))fail("FORBIDDEN","No grants during an advisor exam.");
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
  const workOrder=String(b.work_order_id);
  if(yield* enrolledAdvisorExam(workOrder))fail("FORBIDDEN","No Office operations during an advisor exam.");
  const member=yield* orgAdmissionProgram(workOrder);
  if(member.tracked && (!member.allowed || !member.branch || !member.key ||
      !(yield* checkDelegatedOrder(member.branch,member.key,workOrder))))
    fail("BINDING_STALE","Bound work is no longer admitted by the organization or delegation.");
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
export function* requireDelegatedBounds(workOrder:string|undefined, classes:readonly (string|null)[], scope:Scope, graph:Graph):Program<void>{
  if(!workOrder)return;
  const [table]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_delegate_bounds'");
  if(!table)return;
  // Include every recorded ancestor, including grants created before this check.
  const chain=yield* rows(`WITH RECURSIVE bounds(work,parent,target,classes) AS (
    SELECT work,parent,target,classes FROM sobol_control_delegate_bounds WHERE work=?
    UNION
    SELECT b.work,b.parent,b.target,b.classes FROM sobol_control_delegate_bounds b JOIN bounds c ON b.work=c.parent
  ) SELECT * FROM bounds`,workOrder);
  if(!chain.length)return;
  const included=new Set(chain.map(row=>row.work));
  if(chain.every(row=>included.has(row.parent)))fail("FORBIDDEN","Invalid delegation chain.");
  const requested=keyOf(graph,scope.rootId);
  for(const row of chain){
    const allowed=JSON.parse(String(row.classes)) as string[];
    const target=JSON.parse(String(row.target)) as Scope;
    if(!classes.every(c=>c!==null && allowed.includes(c)) ||
       target.organizationId!==scope.organizationId || target.branchId!==scope.branchId ||
       target.extent!=="subtree" || !contains(graph,keyOf(graph,target.rootId),requested))
      fail("FORBIDDEN","Delegated scope or action exceeds the parent grant.");
  }
}
export function* boundPermission(actor:Actor,permission:string,scope:Scope,graph:Graph):Program<void>{
  if(actor.finalizationThread && permission!=="sobol:acceptance:record")
    fail("FORBIDDEN","A native review finalizer may only publish its sealed decision.");
  yield* requireDelegatedBounds(actor.workOrder,[classForPermission(permission)],scope,graph);
}
// A capability list evaluates many permissions for one actor at one cut.
// The host state is invariant within this read transaction. Every permission
// still checks the delegation chain, the caller, scope, and its own grant.
export function snapshotAuthorizer(actor:Actor,branch:OrgRow,scope:Scope,g:Graph) {
  let retired: boolean | undefined;
  return function* check(permission:string):Program<void>{
    yield* boundPermission(actor,permission,scope,g);
    if(!actor.write && !permission.endsWith(":read"))fail("FORBIDDEN","The native session is read-only.");
    if(!permission.endsWith(":read")) {
      retired ??= (yield* hostFenceReason(scope.branchId))==="source-retired";
      if(retired)fail("BINDING_STALE","source-retired");
    }
    if(scope.organizationId!==branch.org)fail("FORBIDDEN","Scope is unavailable.");
    if(actor.owner && actor.principal===branch.creator){keyOf(g,scope.rootId);return;}
    const grants=yield* rows("SELECT root FROM sobol_control_grants WHERE principal=? AND branch=? AND epoch=? AND permission=?",
      actor.principal,scope.branchId,actor.epoch,permission);
    if(!grants.length)fail("FORBIDDEN","Permission is unavailable.");
    const key=keyOf(g,scope.rootId);
    for(const grant of grants){
      const root=grant.root===""?null:String(grant.root);
      if(contains(g,root,key) && (inIssuedOrder(actor,g,root) || (yield* advisorGrant(actor,g,root,permission))))return;
    }
    fail("FORBIDDEN","Permission is unavailable.");
  };
}
export function* authorize(actor:Actor,branch:OrgRow,scope:Scope,permission:string,g:Graph):Program<void>{
  yield* snapshotAuthorizer(actor,branch,scope,g)(permission);
}
