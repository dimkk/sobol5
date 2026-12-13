import { localFileActions as actions, localFileClasses as classes } from "./officeAdvisorExam.ts";
import { createHash } from "node:crypto";
import { dirname, isAbsolute, join } from "node:path";
import { parseSobolInput, type OwnerOverview } from "@t3tools/contracts/sobol-office";
import { delegationProgram } from "./delegation.ts";
import { isRecord } from "./intent.ts";
import { authorize, fail, hash, identify, keyOf, rows, type Program } from "./officeAuthority.ts";
import { officeAccounts } from "./officeBudget.ts";
import { provisionDelegation } from "./officeDelegation.ts";
import { inputReadback } from "./officeGoalInput.ts";
import { assertOfficeHostCanRun } from "./officeHostAuthority.ts";
import { publishNative } from "./officeNativeHistory.ts";
import { historicalOrgGraph, instanceId, pausedOrgMembers, type Graph } from "./orgTime.ts";

type Grants=NonNullable<OwnerOverview["allowances"]>;

// Discovery only. Every invocation still reserves its own action.
export function localFileWorkspace(thread:string,read:boolean,store=process.env.SOBOL_ORG_GIT_DIR) {
  if(!store || !isAbsolute(store) || !/^[a-f0-9-]{36}$/.test(thread))return;
  const pathDigest=createHash("sha256").update(join(dirname(store),"work-orders",thread)).digest("hex");
  return {thread,pathDigest,read};
}
export function* localProducerWorkspace(order:string,thread:string,store=process.env.SOBOL_ORG_GIT_DIR) {
  if(!store || !isAbsolute(store) || !/^[a-f0-9-]{36}$/.test(thread))return;
  const [row]=yield* rows(`SELECT p.classes AS profile,d.classes,g.actions
    FROM sobol_control_delegate_bounds d JOIN sobol_control_delegation_profiles p ON p.parent=d.parent
    JOIN sobol_delegation_grants g ON g.work_order=d.work AND g.parent_order=p.parent
    WHERE d.work=? AND g.state='active' AND (g.expires_at IS NULL OR g.expires_at>unixepoch())`,order);
  if(!row || hash(JSON.parse(String(row.profile)))!==hash(classes))return;
  const selected=JSON.parse(String(row.classes)) as string[];
  if(!selected.includes("produce") || selected.some(c=>c!=="read" && c!=="produce"))return;
  const read=selected.includes("read");
  if(hash(JSON.parse(String(row.actions)).sort())!==hash([...(read?actions:classes.produce)].sort()))return;
  return localFileWorkspace(thread,read,store);
}

export function* localAllowances(graph:Graph):Program<Grants>{
  const tables=yield* rows("SELECT 1 FROM sqlite_schema WHERE name IN ('sobol_delegation_grants','sobol_control_delegation_profiles')");
  if(tables.length!==2)return [];
  const orderIds=new Set([...graph.nodes.values()].filter(e=>e.kind==="order").map(e=>instanceId(graph.namespace,e.key)));
  const grants=yield* rows(`SELECT p.digest,p.attempts,p.parent,p.classes,g.actions,g.units FROM sobol_control_delegation_profiles p
    JOIN sobol_delegation_grants g ON g.work_order=p.parent WHERE g.state='active' AND g.parent_order IS NULL
      AND (g.expires_at IS NULL OR g.expires_at>unixepoch())`);
  return grants.filter(row=>orderIds.has(String(row.parent))&&hash(JSON.parse(String(row.classes)))===hash(classes)&&
    hash(JSON.parse(String(row.actions)).sort())===hash([...actions].sort())).map(row=>({
      workOrderId:String(row.parent),units:Number(row.units),childUnits:Number(row.attempts),profileDigest:"sha256:"+row.digest}));
}

// Grant and irrevocable cancellation share owner authority, branch identity,
// optimistic concurrency and replay protection, never the action itself.
export function* ownerAllowanceTarget(session:string,raw:Record<string,unknown>,operation:"owner.allowance"|"owner.revoke"){
  if(typeof raw.requestId!=="string"||!/^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i.test(raw.requestId)||
     typeof raw.workOrderId!=="string"||!isRecord(raw.expected)||
     Object.keys(raw.expected).sort().join()!=="activationGeneration,branchRevision,policyRevision"||
     !Object.values(raw.expected).every(x=>Number.isSafeInteger(x)&&Number(x)>=0))
    fail("INVALID_ARGUMENT","Choose a valid order and revision.");
  const {scope}=parseSobolInput("organization.get",{scope:raw.scope,args:{},readPoint:{mode:"live"}});
  if(scope.rootId!==null||scope.extent!=="subtree")fail("SCOPE_MISMATCH","Choose the whole organization.");
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const actor=yield* identify({channel:"office",sessionId:session});
  if(!actor.owner)fail("FORBIDDEN","Installation owner required.");
  yield* publishNative(scope.branchId);
  const [branch]=yield* rows(`SELECT b.*,a.policy FROM sobol_control_branches b CROSS JOIN sobol_control_authority a
    WHERE b.branch=? AND b.org=? AND b.creator=?`,scope.branchId,scope.organizationId,actor.principal);
  if(!branch)fail("FORBIDDEN","Scope unavailable.");
  const g=yield* historicalOrgGraph(scope.branchId);
  yield* authorize(actor,branch,scope,operation==="owner.revoke"?"sobol:control":"sobol:work:write",g);
  yield* assertOfficeHostCanRun(g.branch);
  const key=keyOf(g,raw.workOrderId)!;
  const [prior]=yield* rows("SELECT digest FROM sobol_control_commits WHERE request=?",raw.requestId);
  const signature="sha256:"+hash([operation,raw]);
  if(prior&&prior.digest!==signature)fail("IDEMPOTENCY_CONFLICT","Request already used.");
  if(!prior&&(raw.expected.branchRevision!==g.at||raw.expected.activationGeneration!==branch.generation||raw.expected.policyRevision!==branch.policy))
    fail("STALE_REVISION","Refresh the selected branch.");
  return {g,key,prior,signature,branch,requestId:raw.requestId,workOrderId:raw.workOrderId,expected:Number(raw.expected.branchRevision)};
}

// Both native writes and the publication run under the same Office transaction.
// No command, destination, credentials, executable or price is supplied by the UI.
export function* grantLocalProducer(session:string,raw:unknown){
  if(!isRecord(raw)||Object.keys(raw).sort().join()!=="childUnits,expected,requestId,scope,units,workOrderId"||
     typeof raw.units!=="number"||typeof raw.childUnits!=="number"||!Number.isSafeInteger(raw.units)||
     !Number.isSafeInteger(raw.childUnits)||raw.childUnits<1||raw.units>1000||raw.units<=raw.childUnits)
    fail("INVALID_ARGUMENT","Choose a finite allowance with room for the parent.");
  const {g,key,prior,signature,branch,requestId,workOrderId}=yield* ownerAllowanceTarget(session,raw,"owner.allowance");
  if(!prior){
    if(!pausedOrgMembers(g).has(key))fail("BRANCH_NOT_PAUSED","Pause the order before authorizing a producer.");
    if(!(yield* inputReadback(g)).some(x=>x.workOrderId===workOrderId&&x.path==="goal.md"&&!x.managed))
      fail("INVALID_ARGUMENT","Prepare the original goal before authorization.");
    if(!officeAccounts(g).some(a=>a.subject===key&&a.loopbackOnly))
      fail("INSUFFICIENT_BUDGET","Allocate a local budget to this order first.");
    if((yield* rows("SELECT 1 FROM sobol_delegation_grants WHERE work_order=?",workOrderId)).length)
      fail("IDEMPOTENCY_CONFLICT","The parent allowance is already pinned.");
    yield* delegationProgram({op:"delegation.fund",branch:g.branch,request:"office."+requestId,
      expected:g.at,order:key,units:raw.units,actions:[...actions]});
    yield* provisionDelegation(session,{op:"control.delegationProfile",branchId:g.branch,
      parentWorkOrderId:workOrderId,expectedPolicyRevision:branch.policy,requestId,
      attemptUnits:raw.childUnits,actionClasses:classes});
    yield* publishNative(g.branch,{request:requestId,digest:signature});
  }
  const grant=(yield* localAllowances(g)).find(x=>x.workOrderId===workOrderId);
  if(!grant||grant.units!==raw.units||grant.childUnits!==raw.childUnits)fail("BINDING_STALE","The original allowance is unavailable.");
  return grant;
}
