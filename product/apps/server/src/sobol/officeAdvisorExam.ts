import { createHash } from "node:crypto";
import { delegationProgram } from "./delegation.ts";
import { isRecord } from "./intent.ts";
import { fail, rows, type Program } from "./officeAuthority.ts";
import { officeAccounts } from "./officeBudget.ts";
import { historicalOrgGraph, instanceId, pausedOrgMembers, type Graph, type OrgRow } from "./orgTime.ts";

const digest = (tool:string, path:string) =>
  createHash("sha256").update(JSON.stringify([tool,path])).digest("hex");
export const localFileClasses = {
  read:[digest("read_workspace","goal.md")],
  produce:[digest("write_result","result.txt"),digest("write_result","corrected.txt")],
};
export const localFileActions = [...localFileClasses.read,...localFileClasses.produce];

export type AdvisorExam = {units:number; expiresAt:number};
export function parseAdvisorExam(value:unknown):AdvisorExam {
  if (!isRecord(value) || Object.keys(value).sort().join()!=="expiresAt,units" ||
      !Number.isSafeInteger(value.units) || Number(value.units)<1 || Number(value.units)>1000 ||
      !Number.isSafeInteger(value.expiresAt) || Number(value.expiresAt)<=0 || Number(value.expiresAt)>8640000000000)
    fail("INVALID_ARGUMENT","Choose a finite request allowance and a UTC expiry in seconds.");
  return {units:Number(value.units),expiresAt:Number(value.expiresAt)};
}

// Only the canonical advisor in an original organization can use this route.
// A worker with the same definition, a moved member or a copy in a fork cannot.
function directAdvisorOrder(g:Graph,key:string,branch:OrgRow|undefined) {
  const advisor=g.nodes.get(String(branch?.advisor)), order=g.nodes.get(key);
  const assignment=order?.links.filter(l=>l.rel==="assigned");
  if (!branch?.advisor || advisor?.kind!=="matryoshka" || advisor.parent!==branch.org ||
      advisor.state==="inactive" || !advisor.text?.startsWith('{"officeV1":') ||
      order?.kind!=="order" || order.parent!==advisor.key || order.links.some(l=>l.rel==="parent-order") ||
      assignment?.length!==1 || assignment[0]?.external || assignment[0]?.to!==advisor.key)
    return false;
  const ref=JSON.parse(advisor.text).officeV1;
  return ref.role==="advisor" && !ref.inactive;
}

export function* advisorExamEligible(g:Graph,branch:OrgRow,briefs:readonly {workOrderId:string}[],
    accounts:ReturnType<typeof officeAccounts>):Program<string[]> {
  if(branch.base!==null || branch.imported!==null || !branch.advisor || !briefs.length)return [];
  const paused=pausedOrgMembers(g);
  const local=new Set(accounts.filter(a=>a.loopbackOnly).map(a=>a.subject));
  const eligible=new Set(briefs.map(b=>b.workOrderId));
  for (const n of g.nodes.values())if(n.kind==="workspace" && n.parent)eligible.delete(instanceId(g.namespace,n.parent));
  const ids=[...local].filter(key=>paused.has(key) && directAdvisorOrder(g,key,branch))
    .map(key=>instanceId(g.namespace,key)).filter(id=>eligible.has(id));
  if(!ids.length || !(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_delegation_grants'")).length)return [];
  const available=yield* rows(`SELECT value FROM json_each(?) j
    WHERE NOT EXISTS(SELECT 1 FROM sobol_delegation_grants WHERE work_order=j.value)
      AND NOT EXISTS(SELECT 1 FROM sobol_control_native_orders WHERE order_id=j.value)`,JSON.stringify(ids));
  return available.map(row=>String(row.value));
}

function* requireAdvisor(g:Graph, key:string) {
  const [branch]=yield* rows(`SELECT b.advisor,b.org FROM sobol_control_branches b
    JOIN sobol_org_branches o ON o.branch=b.branch AND o.base IS NULL AND o.imported IS NULL
    WHERE b.branch=?`,g.branch);
  if (!directAdvisorOrder(g,key,branch))fail("FORBIDDEN","Choose an independent order assigned directly to the root advisor.");
  if (!officeAccounts(g).some(a=>a.subject===key && a.loopbackOnly))
    fail("INSUFFICIENT_BUDGET","Allocate a local budget to the advisor exam first.");
}

// Part of the same transaction as the immutable goal import. No child grant,
// delegation profile, new authority table or additional usage counter.
export function* fundAdvisorExam(g:Graph,key:string,request:string,exam:AdvisorExam):Program<Graph> {
  yield* requireAdvisor(g,key);
  const [clock]=yield* rows("SELECT unixepoch() AS now");
  if (exam.expiresAt<=Number(clock!.now)) fail("INVALID_ARGUMENT","Choose a future expiry.");
  if ((yield* rows("SELECT 1 FROM sobol_delegation_grants WHERE work_order=?",instanceId(g.namespace,key))).length)
    fail("IDEMPOTENCY_CONFLICT","The order already has an allowance.");
  yield* delegationProgram({op:"delegation.fund",branch:g.branch,request:"exam."+request,
    expected:g.at,order:key,...exam,actions:[...localFileActions]});
  return yield* historicalOrgGraph(g.branch);
}

function status(grant:OrgRow|undefined,exam:AdvisorExam) {
  if (!grant || grant.units!==exam.units || grant.expires_at!==exam.expiresAt ||
      grant.actions!==JSON.stringify([...localFileActions].sort()) || grant.state!=="active")
    return "closed" as const;
  return grant.expired ? "expired" as const : "active" as const;
}
export function* advisorExamStatuses(work:string[]) {
  const grants=work.length ? yield* rows(`SELECT work_order,actions,state,units,expires_at,expires_at<=unixepoch() AS expired
    FROM sobol_delegation_grants WHERE work_order IN (SELECT value FROM json_each(?)) AND parent_order IS NULL`,
    JSON.stringify(work)):[];
  const byWork=new Map(grants.map(row=>[row.work_order,row]));
  return (order:string,exam:AdvisorExam)=>status(byWork.get(order),exam);
}
function* advisorExamStatus(work:string,exam:AdvisorExam) {
  return (yield* advisorExamStatuses([work]))(work,exam);
}

export function* advisorExamGrant(g:Graph,key:string,work:string,exam:AdvisorExam) {
  yield* requireAdvisor(g,key);
  if (instanceId(g.namespace,key)!==work || (yield* advisorExamStatus(work,exam))!=="active")
    fail("FORBIDDEN","The advisor exam allowance is unavailable.");
  return {actions:JSON.stringify([...localFileActions].sort()),profile:JSON.stringify(localFileClasses),classes:'["read","produce"]'};
}
