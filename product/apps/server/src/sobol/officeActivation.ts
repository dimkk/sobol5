import { orderProcedure } from "./officeMethods.ts";
import { validGoalDeadline } from "./officeGoalInput.ts";
import { automaticDecision, automaticMember, queuedAutomatic, type RouteChoice, type RoutePlan } from "./officeAutomatic.ts";
import type { OwnerProfile } from "@t3tools/contracts/sobol-office";
import {correctionAdvice,feedbackMode} from "./officeFeedback.ts";
import {authorizeResume,type ResumeAuthority} from "./officeKeeperRepair.ts";
import { observeNativeOrder } from "./officeOrderHistory.ts";
import { assertOfficeHostCanRun } from "./officeHostAuthority.ts";
import { randomUUID } from "node:crypto";
import { nativeDispatched, historicalOrgGraph, instanceId, officeConfiguration, officeEntityModel, pausedOrgMembers, orgAdmissionProgram, orgProgram, type Graph, type OrgRow } from "./orgTime.ts";
import { contains, fail, hash, identify, keyOf, rows, type Actor, type OfficeCaller, type Program, type Scope } from "./officeAuthority.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import { permittedModelIds, type ModelCatalog } from "./officeModels.ts";
import { checkDelegatedOrder } from "./delegation.ts";
import { officeBudgetReady } from "./officeBudget.ts";

type Entity=NonNullable<ReturnType<Graph["nodes"]["get"]>>;
export type RepairEvidence={marker:string;report:string;assets:{name:string;oid:string;mediaType:string}[]};
export type ReviewerContext={producerWorkOrderId:string;artifact:{id:string;digest:string;oid:string;name:string};
  criteria:{id:string;revision:number;digest:string;body:string};input:{path:string;oid:string;digest:string};plan:{revision:number;steps:unknown[];digest:string}};
export type ActivationEvidence={onCorrection?:(operationId:string)=>void;ownerProfile?:boolean;automatic?:boolean;ownerGoalDeadlineMs?:number;profiles?:readonly OwnerProfile[];preferred?:RoutePlan;review?:(g:Graph,order:string)=>Program<ReviewerContext|null>;repair?:(g:Graph,order:string,previousThread:string)=>Program<RepairEvidence|null>;plan?:(g:Graph,order:Entity)=>{planVersion:number|null;planRef:unknown;steps:readonly unknown[]}};
export type ActivationContext = ActivationEvidence & { catalog: ModelCatalog; workspaceRoot?: string | undefined; resume?:ResumeAuthority|undefined; caller: OfficeCaller };
export const activationScope = (a: OrgRow, g: Graph): Scope => ({
  organizationId: String(a.org), branchId: g.branch, rootId: a.root === null ? null : instanceId(g.namespace,String(a.root)),
  extent: a.extent === "self" ? "self" : "subtree",
});

// A rejected or cancelled preparation can hold the unique repair key even
// though its thread never reached dispatch. Retire only that queue claim,
// inside the replacement intent's savepoint. Keep the original operation,
// receipts, prompt and signed repair_evidence intact for audit and retries.
function* claimableRepair(branch:string,order:string,previous:OrgRow,repair:RepairEvidence):Program<boolean>{
  const [claim]=yield* rows(`SELECT j.thread,j.repair_evidence,j.activation,a.status
    FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
    WHERE j.order_id=? AND j.repair_marker=?`,order,repair.marker);
  if(!claim)return true;
  if(!["failed","cancelled"].includes(String(claim.status)) || !claim.repair_evidence ||
     hash(JSON.parse(String(claim.repair_evidence)))!==hash(repair))return false;
  const retired=yield* rows(`UPDATE sobol_control_native_orders SET repair_marker=NULL
    WHERE thread=? AND order_id=? AND previous_thread=? AND tree_oid=? AND repair_marker=?
      AND prepared=0 AND submitted=0 AND settled=0 AND attempt IS NULL AND run IS NULL
      AND native_session IS NULL AND sealed_tree IS NULL
      AND activation IN (SELECT id FROM sobol_control_activations WHERE branch=? AND status IN ('failed','cancelled'))
      AND NOT EXISTS(SELECT 1 FROM sobol_control_activation_receipts WHERE operation=?
        AND json_extract(receipt,'$.phase') IN ('ready','running','reconciling'))
    RETURNING thread`,String(claim.thread),order,String(previous.thread),String(previous.sealed_tree),
    repair.marker,branch,String(claim.activation));
  return retired.length===1;
}

export function* enqueueOfficeActivation(g: Graph, scope: Scope, intent:{requestId:string}, actor:Actor,
    operationId:string, policy:number, context:ActivationContext) {
  yield* assertOfficeHostCanRun(g.branch);
  const root = keyOf(g, scope.rootId);
  const releasedFence=hash({root,scope:scope.extent});
  if (!g.fences.has(releasedFence)) fail("BRANCH_NOT_PAUSED","The selected scope has no current pause.");
  const pending = yield* rows("SELECT root,extent FROM sobol_control_activations WHERE branch=? AND status IN ('preparing','ready')",g.branch);
  if (pending.some(a => contains(g, a.root === null ? null : String(a.root), root) || contains(g, root, a.root === null ? null : String(a.root))))
    fail("GENERATION_CHANGED","An overlapping scope is already preparing.");
  const [branch] = yield* rows("SELECT * FROM sobol_control_branches WHERE branch=?",g.branch);
  if (!branch || !(yield* officeBudgetReady(g,scope))) fail("INSUFFICIENT_BUDGET","The scope requires fresh funding.");
  const remainingFences=new Map(g.fences);
  remainingFences.delete(releasedFence);
  const stillPaused=pausedOrgMembers({...g,fences:remainingFences});
  const orders = [...g.nodes.values()].filter(e => e.kind === "order" &&
    (scope.extent === "subtree" ? contains(g,root,e.key) : root === e.key));
  if (!orders.length) fail("INVALID_ARGUMENT","The scope contains no work orders.");
  const [project] = yield* rows("SELECT project_id,default_model_selection_json FROM projection_projects WHERE workspace_root=? AND archived_at IS NULL AND deleted_at IS NULL LIMIT 1",context.workspaceRoot??null);
  if (!project) fail("TEMPORARILY_UNAVAILABLE","The installation workspace needs a registered T3 project.");
  const access = yield* permittedModelIds(actor,branch,context.resume?.grantScope??scope,g,context.catalog);
  const pref = project.default_model_selection_json ? JSON.parse(String(project.default_model_selection_json)) : null;
  const defaultId = pref && typeof pref.instanceId === "string" && typeof pref.model === "string" ? nativeSelectionId(pref) : undefined;
  yield* rows(`INSERT INTO sobol_control_activations(id,branch,org,root,extent,request,caller,principal,policy,generation,revision,status)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,'preparing')`, operationId,g.branch,scope.organizationId,root,scope.extent,intent.requestId,
    JSON.stringify(context.caller),actor.principal,policy,Number(branch.generation),g.at);
  const strategy = officeConfiguration(g)?.strategy;
  // A fork/restore changes physical order IDs. Its new installation need not
  // have any local activation rows from the source. Never replay a launched
  // order just because that lookup is empty. Earlier snapshots can also carry
  // a witnessed effect or produced output without the workspace marker.
  const dispatched=new Set<string>();
  for (const child of g.nodes.values()) {
    if(child.parent && ((child.kind==="workspace" && child.text===nativeDispatched)
        || child.kind==="effect" || child.kind==="acceptance"
        || (child.kind==="artifact" && child.state==="produced"))) dispatched.add(child.parent);
  }
  const queued:Array<{e:Entity;physical:string;prior:OrgRow|undefined;repair:RepairEvidence|null}>=[];
  const batch=new Map<string,string|null>();
  for (const e of orders) {
    if(stillPaused.has(e.key))continue;
    const physical = instanceId(g.namespace,e.key);
    // Forks/independent resumes receive new T3 identities. A live or completed
    // launch for this exact work order cannot be issued again by another request.
    const [prior] = yield* rows(`SELECT j.thread,j.settled,j.sealed_tree,j.model_id FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
      WHERE j.order_id=? AND (a.status NOT IN ('failed','cancelled') OR j.attempt IS NOT NULL) ORDER BY a.rowid DESC LIMIT 1`,physical);
    if(!prior && dispatched.has(e.key))continue;
    let repair:RepairEvidence|null=null;
    if(prior?.settled && prior?.sealed_tree){
      repair=context.repair?yield* context.repair(g,e.key,String(prior.thread)):null;
      if(!repair)continue;
      if(!(yield* claimableRepair(g.branch,physical,prior,repair)))continue;
    } else if (prior) fail("EXTERNAL_EFFECT_UNRESOLVED","This work order already has native execution evidence.");
    queued.push({e,physical,prior,repair});
    batch.set(physical,officeEntityModel(g,e.key)??(repair && automaticMember(g,e.key)?String(prior!.model_id):null));
  }
  if(!queued.length)fail("INVALID_ARGUMENT","The scope contains no pending native work orders.");
  // Only actual siblings compete for this launch. The portfolio may also
  // contain paused, previously delivered or separately scoped obligations.
  const routes=actor.owner && !context.resume?.marker && context.preferred ?
    yield* context.preferred(g,batch) : new Map<string,string|null>();
  for(const {e,physical,prior,repair} of queued){
    const pinned=officeEntityModel(g,e.key);
    const recommendation=routes.get(physical);
    const member=automaticMember(g,e.key);
    const automaticRoute=member?automaticDecision(member,physical,recommendation,Date.now()):undefined;
    const choice=typeof recommendation==="string"?recommendation:recommendation?.modelId;
    if(automaticRoute && repair && prior?.model_id!==choice)
      fail("MODEL_NOT_ALLOWED","Automatic selection cannot change a signed repair model.");
    if (!pinned && recommendation===null)
      fail("MODEL_NOT_ALLOWED","No qualified profile fits the remaining resource envelope.");
    const modelId = automaticRoute ? choice : pinned ?? choice ?? defaultId;
    const selection = modelId ? context.catalog.get(modelId) : undefined;
    if(context.resume?.marker && (context.resume.marker!==repair?.marker || context.resume.priorModel!==modelId))
      fail("EVIDENCE_INVALID","The returned work lost its signed marker or original registered model.");
    if (!modelId || !selection || !access.includes(modelId)) fail("MODEL_NOT_ALLOWED","The scope requires an authorized available T3 model.");
    const fields = e.text?.startsWith('{"officeV1":') ? JSON.parse(e.text).officeV1 : undefined;
    if (!fields?.title || typeof fields.description !== "string" || !fields.criteriaRef)
      fail("CRITERIA_CHANGED","This work order has no retained draft and acceptance criteria.");
    const workspaces=[...g.nodes.values()].filter(child=>child.kind==="workspace" && contains(g,e.key,child.key)
      && (()=>{let ancestor=child.parent;while(ancestor!==null && g.nodes.get(ancestor)?.kind!=="order")ancestor=g.nodes.get(ancestor)?.parent??null;return ancestor===e.key;})());
    const roots=workspaces.flatMap(item=>item.refs.filter(ref=>ref.kind==="workspace-tree"));
    if(workspaces.length>1 || (workspaces.length===1 && (roots.length!==1||workspaces[0]!.state==="unsealed")))
      fail("ASSET_CLOSURE_INCOMPLETE","The native work order needs exactly one verified workspace tree.");
    const criterion = [...g.nodes.values()].find(item => {
      if(item.kind!=="criteria" || !item.text?.startsWith('{"officeV1":'))return false;
      const content=JSON.parse(item.text).officeV1;
      return content.criteriaRef?.id===fields.criteriaRef.id && content.criteriaRef.digest===fields.criteriaRef.digest
        && content.criteriaRef.revision===fields.criteriaRef.revision && content.draft && "sha256:"+hash(content.draft)===fields.criteriaRef.digest;
    });
    if(!criterion)fail("CRITERIA_CHANGED","No matching retained acceptance criteria are available.");
    // D1 can verify an existing grant on a paused branch. Recheck at physical
    // admission too, since a grant can expire after this transaction commits.
    if(!(yield* checkDelegatedOrder(g.branch,e.key,physical)))
      fail("FORBIDDEN","A current allocation from the parent work order is required.");
    const review=context.review?yield* context.review(g,e.key):null;
    const projection=context.plan?.(g,e);
    const plan=projection?.planVersion!=null?{revision:projection.planVersion,steps:projection.steps,
      digest:"sha256:"+hash({steps:projection.steps}),planRef:projection.planRef}:null;
    const workspaceTree=repair?String(prior!.sealed_tree):roots[0]?.oid??null;
    const reviewInputs=[...g.nodes.values()].filter(n=>n.kind==="artifact" && n.parent===e.key && n.state==="input" && n.text?.startsWith('{"officeV1":'))
      .flatMap(n=>{const f=JSON.parse(n.text!).officeV1,ref=n.refs.find(r=>r.kind==="artifact");
        return f.reviewInput===true && ref && /^sha256:[a-f0-9]{64}$/.test(f.digest)?[{path:String(f.path),oid:ref.oid,digest:String(f.digest)}]:[];});
    if(reviewInputs.length>1)fail("EVIDENCE_INVALID","The native order has conflicting designated review inputs.");
    const previousRepairs=repair ? yield* rows("SELECT 1 FROM sobol_control_native_orders WHERE order_id=? AND repair_marker IS NOT NULL LIMIT 1",physical) : [];
    const correction=repair ? correctionAdvice(feedbackMode(),previousRepairs.length) : undefined;
    const procedure=orderProcedure(g,e);
    const prompt = JSON.stringify({...(procedure?{procedure}:{}),...(correction?{correction}:{}),plan,workspaceTree,reviewInput:reviewInputs[0]??null,...(review?{reviewBaseTree:workspaceTree,review:{...review,
      paths:{input:"review/input/"+review.input.path,artifact:"review/artifact/"+review.artifact.name}}}:{}),...(repair?{repair:{decision:repair.marker,report:repair.report,assets:repair.assets.map(({name,mediaType})=>({name,mediaType}))}}:{}),workOrderId:physical,title:fields.title,description:fields.description,
      ...(validGoalDeadline(fields.deadlineMs)?{deadlineMs:fields.deadlineMs}:{}),
      ...(automaticRoute?{automaticRoute}:{}),
      resultDelivery:"Write deliverable files beneath results/ in this private workspace. Each regular file there can be independently reviewed.",
      criteria:{...fields.criteriaRef,id:instanceId(g.namespace,criterion.key),draft:JSON.parse(criterion.text!).officeV1.draft},
      ...(strategy?{strategy}:{})});
    yield* rows(`INSERT INTO sobol_control_native_orders(thread,activation,order_id,order_key,project,model_id,instance,model,title,prompt,create_id,dispatch_id,message,stop_id,tree_oid,workspace_key,previous_thread,repair_marker,repair_evidence,review_context)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`,randomUUID(),operationId,physical,e.key,String(project.project_id),modelId,
      selection.instanceId,selection.model,String(fields.title),prompt,randomUUID(),randomUUID(),randomUUID(),randomUUID(),workspaceTree,workspaces[0]?.key??randomUUID(),repair?String(prior!.thread):null,repair?.marker??null,repair?JSON.stringify(repair):null,review?JSON.stringify(review):null);
  }
  return {scope,rev:g.at,kind:"scope",id:scope.rootId??g.branch,key:root,digest:null,event:"operation.changed",phase:"preparing" as const,status:"accepted" as const};
}

export function* assertActivationAuthority(a:OrgRow,g:Graph) {
  yield* assertOfficeHostCanRun(g.branch);
  const scope=activationScope(a,g);
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=?",g.branch);
  const [authority]=yield* rows("SELECT policy FROM sobol_control_authority WHERE singleton=1");
  if (!authority || authority.policy!==a.policy) fail("POLICY_CHANGED","The launch policy changed.");
  const actor=yield* identify(JSON.parse(String(a.caller)),false,String(a.id));
  if (!branch || actor.principal!==a.principal || !actor.write) fail("BINDING_STALE","The issuing authority expired.");
  const resume=yield* authorizeResume(actor,branch,scope,g);
  if (!(yield* officeBudgetReady(g,scope))) fail("INSUFFICIENT_BUDGET","The scope has no fresh spending authority.");
  return {actor,branch,scope,resume};
}

export function* cancelOfficeActivations(g:Graph, scope:Scope) {
  const root=keyOf(g,scope.rootId);
  if (!(yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_activations'")).length) return;
  const active=yield* rows("SELECT * FROM sobol_control_activations WHERE branch=? AND status IN ('preparing','ready','running')",g.branch);
  for (const a of active) {
    const old = a.root === null ? null : String(a.root);
    if (contains(g,root,old) || contains(g,old,root)) {
      if(a.status==="running")yield* rows("UPDATE sobol_control_activations SET status='cancelled',reason='PAUSED' WHERE id=?",String(a.id));
      else yield* recordActivation(a,"cancelled","PAUSED");
    }
  }
}

export function* failPendingActivation(a:OrgRow,reason:string){
  if(a.status!=="preparing" && a.status!=="ready")return;
  if(a.status==="ready"){
    const g=yield* historicalOrgGraph(String(a.branch));
    yield* orgProgram({op:"pause",branch:g.branch,root:a.root,scope:a.extent,request:"stop."+String(a.id),expected:g.at});
    yield* rows("UPDATE sobol_control_branches SET generation=generation+1 WHERE branch=?",g.branch);
    yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",g.branch);
  }
  yield* recordActivation(a,"failed",reason);
}

export function* recordActivation(a:OrgRow,status:"ready"|"running"|"failed"|"cancelled",reason?:string) {
  const state = yield* rows("UPDATE sobol_control_activations SET status=?,reason=? WHERE id=? AND status!=? AND status NOT IN ('failed','cancelled') RETURNING id",
    status,reason??null,String(a.id),status);
  if (!state.length) return;
  if(a.status==="ready" && (status==="failed" || status==="cancelled")){
    // Publish unstarted work at the same writer boundary as the final receipt.
    // Admitted turns keep their own observations until physical reconciliation.
    const pending=yield* rows("SELECT thread FROM sobol_control_native_orders WHERE activation=? AND attempt IS NULL AND run IS NULL ORDER BY thread",String(a.id));
    for(const job of pending)yield* observeNativeOrder(String(job.thread),status==="failed"?"failed":"paused");
  }
  const [base]=yield* rows("SELECT * FROM sobol_control_commits WHERE operation_id=?",String(a.id));
  if (!base?.receipt) throw new Error("Missing activation intent receipt");
  const [branch]=yield* rows("SELECT generation FROM sobol_control_branches WHERE branch=?",String(a.branch));
  const g=yield* historicalOrgGraph(String(a.branch)), scope=activationScope(a,g);
  const initial=JSON.parse(String(base.receipt)),event=randomUUID(),stamp=new Date().toISOString();
  const [ins]=yield* rows(`INSERT INTO sobol_control_commits(branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING seq`,g.branch,g.at,Number(branch!.generation),Number(base.policy),stamp,String(a.principal),
    event,event,String(base.digest),"scope.resume",a.root===null?null:String(a.root),status==="running"?"scope.resumed":"operation.changed");
  const seq=Number(ins!.seq), failed=status==="failed"||status==="cancelled";
  const affected=failed && (yield* rows("SELECT 1 FROM sobol_control_native_orders WHERE activation=? AND attempt IS NOT NULL LIMIT 1",String(a.id))).length>0;
  const receipt={...initial,commitSeq:seq,branchRevision:g.at,status:affected?"unknown":failed?"failed":status==="running"?"succeeded":"running",
    nextAction:affected?{kind:"reconcile",detail:"A native attempt already crossed admission. Reconcile its observed final outcome.",operationId:String(a.id),retryAfterMs:null}:null,
    phase:affected?"reconciling":failed?null:status,error:failed?{code:affected?"EXTERNAL_EFFECT_UNRESOLVED":reason??"TEMPORARILY_UNAVAILABLE",detail:"Native activation did not complete.",retryable:false,current:null,evidenceRef:null}:null,
    resultRef:failed?null:{kind:"scope",id:scope.rootId??g.branch,scope,commitSeq:seq,branchRevision:g.at,digest:null}};
  yield* rows("UPDATE sobol_control_commits SET receipt=? WHERE seq=?",JSON.stringify(receipt),seq);
  yield* rows("INSERT INTO sobol_control_activation_receipts VALUES(?,?,?)",String(a.id),seq,JSON.stringify(receipt));
}

export function* activationReceipt(original:string,cut=Number.MAX_SAFE_INTEGER) {
  const r=JSON.parse(original);
  if (r.audit?.operation!=="scope.resume") return r;
  const [latest]=yield* rows("SELECT receipt FROM sobol_control_activation_receipts WHERE operation=? AND seq<=? ORDER BY seq DESC LIMIT 1",r.operationId,cut);
  return latest ? JSON.parse(String(latest.receipt)) : r;
}

// Only the primary POST delivering this signed repair receipt can contribute these two
// budget revisions. Every graph event since the immutable queue cut must have its own
// matching ledger row from that exact keeper attempt, in reservation/settlement order.
function* onlyKeeperDelivery(a:OrgRow,g:Graph):Program<boolean>{
  const cut=Number(a.revision),delta=g.at-cut;
  if(delta!==1 && delta!==2)return false;
  const journals=yield* rows("SELECT name FROM sqlite_schema WHERE name IN ('sobol_control_charge_evidence','sobol_control_keeper_continuations')");
  if(journals.length!==2)return false;
  const events=yield* rows(`SELECT e.rev,u.action FROM sobol_control_keeper_continuations c
    JOIN sobol_control_native_physical p ON p.attempt=c.attempt AND p.kind='primary'
    JOIN sobol_control_native_orders issuer ON issuer.order_id=p.work_order_id AND issuer.attempt=p.turn_attempt
      AND issuer.native_session=p.session_id AND 'native:'||issuer.thread=?
    JOIN sobol_control_charge_evidence u ON u.attempt=c.attempt AND u.branch=? AND u.work=issuer.order_key
    JOIN sobol_org_events e ON e.branch=u.branch AND e.rev=u.rev AND e.kind='put' AND e.subject=u.account
    WHERE c.operation=? AND e.rev>? AND e.rev<=? ORDER BY e.rev`,String(a.principal),g.branch,String(a.id),cut,g.at);
  return events.length===delta && events.every((e,i)=>e.rev===cut+i+1 && e.action===(i===0?"reserve":"settle"));
}

export function* readActivation(id:string, catalog:ModelCatalog,repairEvidence?:ActivationEvidence["repair"],reviewer?:ActivationEvidence["review"],preferred?:RoutePlan):Program<{a:OrgRow;jobs:OrgRow[];revision:number}|null> {
  const [a]=yield* rows("SELECT * FROM sobol_control_activations WHERE id=?",id);
  if (!a || !["preparing","ready"].includes(String(a.status))) return null;
  if(a.status==="ready" && (yield* rows("SELECT 1 FROM sobol_control_native_orders WHERE activation=? AND settled=0 AND (submitted=1 OR attempt IS NOT NULL) LIMIT 1",id)).length)return null;
  const g=yield* historicalOrgGraph(String(a.branch));
  const {actor,branch,resume}=yield* assertActivationAuthority(a,g);
  if(a.status==="preparing" && (a.generation!==branch.generation ||
      (a.revision!==g.at && !(resume.marker && (yield* onlyKeeperDelivery(a,g))))))
    fail("GENERATION_CHANGED","Preparation was superseded.");
  const allowed=yield* permittedModelIds(actor,branch,resume.grantScope,g,catalog);
  const jobs=yield* rows("SELECT * FROM sobol_control_native_orders WHERE activation=? ORDER BY thread",id);
  const delivered=(job:OrgRow)=>a.status==="ready" && job.settled===1 && job.attempt!==null;
  let routes:ReadonlyMap<string,RouteChoice>|undefined;
  for (const j of jobs) {
    yield* assertRepairCurrent(g,j,repairEvidence);
    yield* assertReviewerCurrent(g,j,reviewer);
    if(resume.marker && (j.repair_marker!==resume.marker || j.model_id!==resume.priorModel))fail("EVIDENCE_INVALID","The queued repair no longer matches the authorized return.");
    // A settled sibling cannot be dispatched again. Its model may have left
    // the catalogue since the first delivery. Keep all authority and evidence
    // checks above, and require a live model for every pending order.
    if(delivered(j))continue;
    const automatic=queuedAutomatic(g,j);
    if(automatic){
      if(!preferred || !actor.owner || resume.marker)fail("MODEL_NOT_ALLOWED","Missing automatic route authority.");
      if(!routes){
        const batch=new Map<string,string|null>();
        // A settled sibling may have freed a cheaper seat. A prepared
        // thread cannot silently switch to it. Revalidate each issued
        // profile, including its current eligibility and remaining cost.
        const continuing=jobs.some(delivered);
        for(const pending of jobs){
          if(delivered(pending))continue;
          batch.set(String(pending.order_id),continuing||pending.repair_marker?
            String(pending.model_id):officeEntityModel(g,String(pending.order_key))??null);
        }
        routes=yield* preferred(g,batch);
      }
      const current=routes.get(String(j.order_id));
      const proof=automaticDecision(automatic.member,String(j.order_id),current,Date.now());
      if(!current || typeof current==="string" || current.modelId!==j.model_id ||
          proof.expiresAtMs!==automatic.decision.expiresAtMs || proof.digest!==automatic.decision.digest)
        fail("MODEL_NOT_ALLOWED","The approved automatic route changed before dispatch.");
    }
    const model=catalog.get(String(j.model_id));
    if (!model || !allowed.includes(String(j.model_id)) || model.instanceId!==j.instance || model.model!==j.model)
      fail("MODEL_NOT_ALLOWED","The native instance or selected model is unavailable.");
  }
  return {a,jobs,revision:g.at};
}

export function* assertReviewerCurrent(g:Graph,job:OrgRow,evidence:ActivationEvidence["review"]){
  if(!job.review_context)return;
  const current=evidence?yield* evidence(g,String(job.order_key)):null;
  if(!current || hash(current)!==hash(JSON.parse(String(job.review_context))))
    fail("EVIDENCE_INVALID","The independent reviewer assignment changed before delivery.");
}
export function* assertRepairCurrent(g:Graph,job:OrgRow,evidence:ActivationEvidence["repair"]){
  if(!job.repair_marker)return;
  const [prior]=yield* rows("SELECT sealed_tree FROM sobol_control_native_orders WHERE thread=? AND order_id=? AND settled=1",
    String(job.previous_thread),String(job.order_id));
  if(!prior?.sealed_tree || prior.sealed_tree!==job.tree_oid)fail("EVIDENCE_INVALID","The repair must use the sealed producer workspace.");
  const current=evidence?yield* evidence(g,String(job.order_key),String(job.previous_thread)):null;
  if(!current || current.marker!==job.repair_marker || hash(current)!==hash(JSON.parse(String(job.repair_evidence))))
    fail("EVIDENCE_INVALID","Independent repair evidence changed before delivery.");
}
export function* releasePreparedActivation(id:string,catalog:ModelCatalog,evidence?:ActivationEvidence["repair"],reviewer?:ActivationEvidence["review"],preferred?:RoutePlan):Program<void>{
  const batch=yield* readActivation(id,catalog,evidence,reviewer,preferred);
  if(!batch || batch.a.status!=="preparing")return;
  if(batch.jobs.some(j=>!j.prepared))fail("TEMPORARILY_UNAVAILABLE","Native threads are still being prepared.");
  const a=batch.a,branch=String(a.branch);
  yield* orgProgram({op:"resume",branch,root:a.root,scope:a.extent,request:"h2."+id,expected:batch.revision,fenceAt:a.revision});
  for(const j of batch.jobs)if(!(yield* orgAdmissionProgram(String(j.order_id))).allowed)
    fail("PAUSED","A native order remains fenced.");
  yield* rows("UPDATE sobol_control_branches SET generation=generation+1 WHERE branch=?",branch);
  yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",branch);
  for(const j of batch.jobs)yield* observeNativeOrder(String(j.thread),"ready");
  yield* recordActivation(a,"ready");
}
