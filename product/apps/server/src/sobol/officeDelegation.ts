import {randomUUID} from "node:crypto";
import type {SobolInput} from "@t3tools/contracts/sobol-office";
import {authorOfficeDraft,historicalOrgGraph,instanceId,type Graph} from "./orgTime.ts";
import {delegationProgram,enrolledAdvisorExam} from "./delegation.ts";
import {contains,fail,keyOf,hash,identify,requireDelegatedBounds,rows,type Actor,type Program,type Scope} from "./officeAuthority.ts";
import {officeAccounts,transferBudget} from "./officeBudget.ts";
import type {Change} from "./officeProgram.ts";

const classes=["read","produce","delegate","request_review"] as const;
type Class=typeof classes[number];
function record(value:unknown):value is Record<string,unknown>{return !!value&&typeof value==="object"&&!Array.isArray(value);}
export function* provisionDelegation(sessionId:string,cmd:Record<string,unknown>):Program<unknown>{
  if(Object.keys(cmd).sort().join(",")!=="actionClasses,attemptUnits,branchId,expectedPolicyRevision,op,parentWorkOrderId,requestId"
    || typeof cmd.requestId!=="string" || !/^[0-9a-f-]{36}$/i.test(cmd.requestId) || typeof cmd.branchId!=="string"
    || typeof cmd.parentWorkOrderId!=="string" || typeof cmd.attemptUnits!=="number" || !Number.isSafeInteger(cmd.attemptUnits)
    || cmd.attemptUnits<1||cmd.attemptUnits>1000||!record(cmd.actionClasses)||!Object.keys(cmd.actionClasses).length
    || Object.keys(cmd.actionClasses).some(k=>!classes.includes(k as Class)))fail("INVALID_ARGUMENT","Invalid owner delegation profile.");
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const owner=yield* identify({channel:"office",sessionId});
  if(!owner.owner)fail("FORBIDDEN","Owner provisioning is required.");
  const [b]=yield* rows("SELECT b.creator,a.policy FROM sobol_control_branches b CROSS JOIN sobol_control_authority a WHERE b.branch=?",cmd.branchId);
  if(b?.creator!==owner.principal)fail("FORBIDDEN","Scope is unavailable.");
  const digest=hash(cmd),[previous]=yield* rows("SELECT * FROM sobol_control_delegation_profiles WHERE parent=? OR request=?",cmd.parentWorkOrderId,cmd.requestId);
  if(previous){if(previous.digest!==digest)fail("IDEMPOTENCY_CONFLICT","The native delegation profile is immutable.");return {parent:previous.parent,profileDigest:"sha256:"+digest};}
  if(cmd.expectedPolicyRevision!==b.policy)fail("POLICY_CHANGED","Policy changed.");
  const g=yield* historicalOrgGraph(cmd.branchId);
  const parent=keyOf(g,cmd.parentWorkOrderId);
  if(!parent||g.nodes.get(parent)?.kind!=="order")fail("INVALID_ARGUMENT","Target must be an order.");
  if(yield* enrolledAdvisorExam(cmd.parentWorkOrderId))fail("FORBIDDEN","An advisor exam cannot delegate.");
  const [grant]=yield* rows("SELECT actions,units FROM sobol_delegation_grants WHERE work_order=? AND state='active'",cmd.parentWorkOrderId);
  if(!grant||Number(grant.units)<cmd.attemptUnits)fail("INSUFFICIENT_BUDGET","No sufficient native parent escrow.");
  const allowed=new Set<string>(JSON.parse(String(grant.actions)));
  for(const actions of Object.values(cmd.actionClasses)){
    if(!Array.isArray(actions)||actions.length>128||new Set(actions).size!==actions.length||actions.some(item=>typeof item!=="string"||!allowed.has(item)))
      fail("FORBIDDEN","Action class exceeds the parent native tool grant.");
  }
  yield* rows("INSERT INTO sobol_control_delegation_profiles VALUES(?,?,?,?,?)",cmd.parentWorkOrderId,cmd.attemptUnits,JSON.stringify(cmd.actionClasses),cmd.requestId,digest);
  return {parent:cmd.parentWorkOrderId,profileDigest:"sha256:"+digest};
}
export function* delegateOffice(actor:Actor,g:Graph,scope:Scope,a:SobolInput<"workOrder.delegate">["args"],policy:number):Program<Change>{
  const root=keyOf(g,scope.rootId),target=a.bounds.targetScope;
  const parent=keyOf(g,a.parentWorkOrderId)!,assignee=keyOf(g,a.assigneeId)!,criterion=keyOf(g,a.criteriaRef.id)!;
  const targetRoot=keyOf(g,target.rootId);
  const keeperKey = g.nodes.get(parent)?.parent;
  const moduleKey = keeperKey ? g.nodes.get(keeperKey)?.parent : null;
  // A bound keeper delegates from its own funded order. It receives no general module grant.
  const keeperModule = !contains(g,root,assignee) && actor.workOrder === a.parentWorkOrderId && scope.rootId === actor.workOrder &&
    moduleKey && targetRoot && contains(g,moduleKey,targetRoot) &&
    target.branchId === scope.branchId && target.organizationId === scope.organizationId
    ? instanceId(g.namespace,moduleKey) : undefined;
  if(target.organizationId!==scope.organizationId || target.branchId!==scope.branchId ||
    (!keeperModule && !contains(g,root,targetRoot)) || scope.extent!=="subtree" || ![parent,criterion].every(k=>contains(g,root,k)) ||
    (!contains(g,root,assignee) && !keeperModule) ||
    !contains(g,targetRoot,assignee) || target.extent!=="subtree" || g.nodes.get(parent)?.kind!=="order" ||
    g.nodes.get(assignee)?.kind!=="matryoshka")fail("SCOPE_MISMATCH","Delegation exceeds the selected subordinate scope.");
  yield* requireDelegatedBounds(a.parentWorkOrderId,a.bounds.allowedActionClasses,target,g);
  const e=g.nodes.get(criterion),ref=e?.text?.startsWith('{"officeV1":')?JSON.parse(e.text).officeV1.criteriaRef:null;
  if(!ref||ref.digest!==a.criteriaRef.digest||ref.revision!==a.criteriaRef.revision)fail("CRITERIA_CHANGED","Criteria are no longer the retained version.");
  const [p]=yield* rows("SELECT * FROM sobol_control_delegation_profiles WHERE parent=?",a.parentWorkOrderId);
  if(!p)fail("FORBIDDEN","Parent has no explicit native delegation profile.");
  const configured=JSON.parse(String(p.classes)) as Partial<Record<Class,string[]>>;
  if(new Set(a.bounds.allowedActionClasses).size!==a.bounds.allowedActionClasses.length||a.bounds.allowedActionClasses.some(c=>!configured[c]))
    fail("FORBIDDEN","Action classes exceed parent bounds.");
  const actions=[...new Set(a.bounds.allowedActionClasses.flatMap(c=>configured[c]!))];
  const source=officeAccounts(g).find(account=>account.subject===parent);
  if(!source)fail("INSUFFICIENT_BUDGET","Parent requires an explicitly allocated resource account.");
  const key=randomUUID(),childId=instanceId(g.namespace,key);
  const child=yield* authorOfficeDraft(g,{kind:"order",key,parent:assignee,links:[{rel:"assigned",to:assignee},{rel:"parent-order",to:parent}],
    refs:[],text:JSON.stringify({officeV1:{title:a.title,description:a.description,priority:"normal",assigneeId:a.assigneeId,
    parentWorkOrderId:a.parentWorkOrderId,criteriaRef:ref}})});
  const native=yield* delegationProgram({op:"delegation.allocate",request:"control."+randomUUID(),branch:g.branch,
    expected:child.at,parent,order:key,units:Number(p.attempts),actions},keeperModule);
  const next=yield* historicalOrgGraph(g.branch,Number(native.at)),childScope={...scope,rootId:childId,extent:"subtree" as const};
  const [branch]=yield* rows("SELECT generation FROM sobol_control_branches WHERE branch=?",g.branch);
  const money=yield* transferBudget(actor,next,scope,{sourceScope:scope,sourceBudgetId:instanceId(g.namespace,source.key),
    sourceBudgetRevision:source.revision,targetScope:childScope,targetExpected:{policyRevision:policy,activationGeneration:Number(branch!.generation),branchRevision:next.at},
    amount:a.bounds.budget},policy,{parent,child:key});
  yield* rows("INSERT INTO sobol_control_delegate_bounds VALUES(?,?,?,?,?)",childId,a.parentWorkOrderId,JSON.stringify(target),
    JSON.stringify(a.bounds.allowedActionClasses),money.id);
  return {scope,rev:money.rev,id:childId,key,kind:"workOrder",digest:"sha256:"+child.digest,event:"workOrder.changed",phase:null};
}
