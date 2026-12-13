import { advisorExamStatuses, parseAdvisorExam } from "./officeAdvisorExam.ts";
import type { OwnerOverview } from "@t3tools/contracts/sobol-office";
import { parseSobolInput } from "@t3tools/contracts/sobol-office";
import { isRecord } from "./intent.ts";
import { fail, hash, identify, rows, authorize, type Program } from "./officeAuthority.ts";
import { historicalOrgGraph, instanceId, type Graph } from "./orgTime.ts";

type Brief = NonNullable<OwnerOverview["briefs"]>[number];
type Entry = NonNullable<ReturnType<Graph["nodes"]["get"]>>;
const fields=(node:Entry) => node.text?.startsWith('{"officeV1":') ? JSON.parse(node.text).officeV1 : null;

// Milliseconds from the Unix epoch, within the UTC range supported by Date.
// An overdue goal remains authorized until its owner changes that authority.
export function validGoalDeadline(value:unknown):value is number {
  return typeof value==="number" && Number.isSafeInteger(value) && value>0 && value<=8_640_000_000_000_000;
}

export function goalIntent(raw:unknown) {
  if(!isRecord(raw) || !Object.hasOwn(raw,"deadlineMs") || !validGoalDeadline(raw.deadlineMs))
    fail("INVALID_ARGUMENT","Choose a valid UTC deadline for the goal.");
  const {deadlineMs,...intent}=raw;
  return {deadlineMs,intent:parseSobolInput("workOrder.create",intent)};
}

// Use the retained order, never text or paths provided by the caller.
export function goalBriefs(g:Graph):Brief[] {
  const versions=new Map<string,unknown[]>();
  for (const node of g.nodes.values()) {
    if(node.kind!=="criteria")continue;
    const c=fields(node), ref=c?.criteriaRef;
    if(ref?.id===node.origin&&Array.isArray(c.draft?.items)&&ref.digest==="sha256:"+hash(c.draft))
      versions.set(hash(ref),c.draft.items);
  }
  const briefs:Brief[]=[];
  for(const node of g.nodes.values()){
    if(node.kind!=="order")continue;
    const order=fields(node);
    if(!order?.criteriaRef||typeof order.title!=="string"||typeof order.description!=="string")continue;
    const items=versions.get(hash(order.criteriaRef));
    if(!items?.length)continue;
    const criteria=items.flatMap(item=>{
      if(!isRecord(item)||typeof item.description!=="string"||!isRecord(item.verification))return [];
      const verification=typeof item.verification.instruction==="string"
        ?item.verification.instruction:JSON.stringify(item.verification);
      return [{description:item.description,verification}];
    });
    if(criteria.length===items.length)briefs.push({workOrderId:instanceId(g.namespace,node.key),
      title:order.title,description:order.description,criteria,
      ...(validGoalDeadline(order.deadlineMs)?{deadlineMs:order.deadlineMs}:{})});
  }
  return briefs;
}

export function* inputReadback(g:Graph):Program<NonNullable<OwnerOverview["inputs"]>>{
  const outputs:NonNullable<OwnerOverview["inputs"]>=[];
  const orders=new Set([...g.nodes.values()].filter(n=>n.kind==="order").map(n=>instanceId(g.namespace,n.key)));
  const imports=yield* rows(`SELECT i.response FROM sobol_control_input_imports i JOIN sobol_control_commits c
    ON i.request=c.request AND c.operation='control.stageInput' WHERE c.branch=? AND c.rev<=?`,g.branch,g.at);
  const values=imports.map(record=>JSON.parse(String(record.response)));
  const status=yield* advisorExamStatuses(values.filter(v=>v.purpose==="advisor-qualification").map(v=>v.workOrderId));
  for(const value of values){
    if(!orders.has(value.workOrderId)||value.scope?.branchId!==g.branch)continue;
    const exam=value.purpose==="advisor-qualification"?parseAdvisorExam(value.advisorExam):null;
    const advisorExam=exam?{...exam,state:status(value.workOrderId,exam)}:undefined;
    for(const input of value.inputs)if(input.path===value.reviewInputPath)
      outputs.push({workOrderId:value.workOrderId,path:input.path,digest:input.digest,managed:!!exam||value.purpose==="managed-work-plan",...(advisorExam?{advisorExam}:{})});
  }
  return outputs;
}

export function* goalInput(sessionId:string,raw:unknown){
  if(!isRecord(raw)||Object.keys(raw).sort().join()!==(("advisorExam" in raw?"advisorExam,":"")+"expected,requestId,scope,workOrderId")||
     typeof raw.workOrderId!=="string")fail("INVALID_ARGUMENT","Choose a retained goal.");
  const actor=yield* identify({channel:"office",sessionId});
  if(!actor.owner)fail("FORBIDDEN","Installation owner required.");
  const {scope}=parseSobolInput("organization.get",{scope:raw.scope,args:{},readPoint:{mode:"live"}});
  if(scope.rootId!==null||scope.extent!=="subtree")fail("SCOPE_MISMATCH","Choose the whole organization.");
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=? AND creator=?",
    scope.branchId,scope.organizationId,actor.principal);
  if(!branch)fail("FORBIDDEN","Scope unavailable.");
  const graph=yield* historicalOrgGraph(scope.branchId);
  yield* authorize(actor,branch,scope,"sobol:work:write",graph);
  const brief=goalBriefs(graph).find(b=>b.workOrderId===raw.workOrderId);
  if(!brief)fail("CRITERIA_CHANGED","The original goal or acceptance criteria cannot be verified.");
  const [bound]=yield* rows("SELECT classes FROM sobol_control_delegate_bounds WHERE work=?",brief.workOrderId);
  const managed=bound&&JSON.parse(String(bound.classes)).includes("produce");
  const advisorExam="advisorExam" in raw?parseAdvisorExam(raw.advisorExam):undefined;
  if (advisorExam && bound) fail("FORBIDDEN","A delegated order cannot become an advisor exam.");
  const path="goal.md";
  const deadline=brief.deadlineMs===undefined?[]:["Срок цели (UTC) — "+new Date(brief.deadlineMs).toISOString()];
  const text=["# "+brief.title,brief.description,...deadline,...brief.criteria.map((item,i)=>
    "## "+String(i+1)+". "+item.description+"\n\n"+item.verification)].join("\n\n")+"\n";
  if(Buffer.byteLength(text)>262144)fail("INVALID_ARGUMENT","The original goal exceeds the review input limit.");
  return {op:"control.stageInput",scope,expected:raw.expected,requestId:raw.requestId,
    workOrderId:brief.workOrderId,reviewInputPath:path,...(advisorExam?{purpose:"advisor-qualification",advisorExam}:managed?{purpose:"managed-work-plan"}:{}),
    files:[{path,contentBase64:Buffer.from(text).toString("base64"),executable:false}]};
}
