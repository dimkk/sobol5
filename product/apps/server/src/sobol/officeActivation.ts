import { assertOfficeHostCanRun } from "./officeHostAuthority.ts";
import { randomUUID } from "node:crypto";
import { sobolOperation } from "@t3tools/contracts/sobol-office";
import { historicalOrgGraph, instanceId, officeConfiguration, officeEntityModel, orgProgram, type Graph, type OrgRow } from "./orgTime.ts";
import { authorize, contains, fail, hash, identify, keyOf, rows, type Actor, type OfficeCaller, type Program, type Scope } from "./officeAuthority.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import { permittedModelIds, type ModelCatalog } from "./officeModels.ts";
import { officeBudgetReady } from "./officeBudget.ts";

export type ActivationContext = { catalog: ModelCatalog; workspaceRoot?: string | undefined; caller: OfficeCaller };
export const activationScope = (a: OrgRow, g: Graph): Scope => ({
  organizationId: String(a.org), branchId: g.branch, rootId: a.root === null ? null : instanceId(g.namespace,String(a.root)),
  extent: a.extent === "self" ? "self" : "subtree",
});

export function* enqueueOfficeActivation(g: Graph, scope: Scope, intent:{requestId:string}, actor:Actor,
    operationId:string, policy:number, context:ActivationContext) {
  yield* assertOfficeHostCanRun(g.branch);
  const root = keyOf(g, scope.rootId);
  if (!g.fences.has(hash({root,scope:scope.extent}))) fail("BRANCH_NOT_PAUSED","The selected scope has no current pause.");
  const pending = yield* rows("SELECT root,extent FROM sobol_control_activations WHERE branch=? AND status IN ('preparing','ready')",g.branch);
  if (pending.some(a => contains(g, a.root === null ? null : String(a.root), root) || contains(g, root, a.root === null ? null : String(a.root))))
    fail("GENERATION_CHANGED","An overlapping scope is already preparing.");
  const [branch] = yield* rows("SELECT * FROM sobol_control_branches WHERE branch=?",g.branch);
  if (!branch || !(yield* officeBudgetReady(g,scope))) fail("INSUFFICIENT_BUDGET","The scope requires fresh funding.");
  const orders = [...g.nodes.values()].filter(e => e.kind === "order" &&
    (scope.extent === "subtree" ? contains(g,root,e.key) : root === e.key));
  if (!orders.length) fail("INVALID_ARGUMENT","The scope contains no work orders.");
  const [project] = yield* rows("SELECT project_id,default_model_selection_json FROM projection_projects WHERE workspace_root=? AND archived_at IS NULL AND deleted_at IS NULL LIMIT 1",context.workspaceRoot??null);
  if (!project) fail("TEMPORARILY_UNAVAILABLE","The installation workspace needs a registered T3 project.");
  const access = yield* permittedModelIds(actor,branch,scope,g,context.catalog);
  const pref = project.default_model_selection_json ? JSON.parse(String(project.default_model_selection_json)) : null;
  const defaultId = pref && typeof pref.instanceId === "string" && typeof pref.model === "string" ? nativeSelectionId(pref) : undefined;
  yield* rows(`INSERT INTO sobol_control_activations(id,branch,org,root,extent,request,caller,principal,policy,generation,revision,status)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,'preparing')`, operationId,g.branch,scope.organizationId,root,scope.extent,intent.requestId,
    JSON.stringify(context.caller),actor.principal,policy,Number(branch.generation),g.at);
  const strategy = officeConfiguration(g)?.strategy;
  for (const e of orders) {
    const physical = instanceId(g.namespace,e.key);
    // Forks/independent resumes receive new T3 identities. A live or completed
    // launch for this exact work order cannot be issued again by another request.
    const [prior] = yield* rows(`SELECT 1 FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
      WHERE j.order_id=? AND (a.status NOT IN ('failed','cancelled') OR j.attempt IS NOT NULL) LIMIT 1`,physical);
    if (prior) fail("EXTERNAL_EFFECT_UNRESOLVED","This work order already has native execution evidence.");
    const modelId = officeEntityModel(g,e.key) ?? defaultId;
    const selection = modelId ? context.catalog.get(modelId) : undefined;
    if (!modelId || !selection || !access.includes(modelId)) fail("MODEL_NOT_ALLOWED","The scope requires an authorized available T3 model.");
    const fields = e.text?.startsWith('{"officeV1":') ? JSON.parse(e.text).officeV1 : undefined;
    if (!fields?.title || typeof fields.description !== "string" || !fields.criteriaRef)
      fail("CRITERIA_CHANGED","This work order has no retained draft and acceptance criteria.");
    const needsWorkspace = [...g.nodes.values()].some(child => child.kind === "workspace" && contains(g,e.key,child.key));
    if (needsWorkspace) fail("ASSET_CLOSURE_INCOMPLETE","The isolated workspace for this order has not been materialized.");
    const prompt = JSON.stringify({workOrderId:physical,title:fields.title,description:fields.description,criteria:fields.criteriaRef,
      ...(strategy?{strategy}:{})});
    yield* rows(`INSERT INTO sobol_control_native_orders(thread,activation,order_id,order_key,project,model_id,instance,model,title,prompt,create_id,dispatch_id,message)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)`,randomUUID(),operationId,physical,e.key,String(project.project_id),modelId,
      selection.instanceId,selection.model,String(fields.title),prompt,randomUUID(),randomUUID(),randomUUID());
  }
  return {scope,rev:g.at,kind:"scope",id:scope.rootId??g.branch,key:root,digest:null,event:"operation.changed",phase:"preparing" as const,status:"accepted" as const};
}

export function* assertActivationAuthority(a:OrgRow,g:Graph) {
  yield* assertOfficeHostCanRun(g.branch);
  const scope=activationScope(a,g);
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=?",g.branch);
  const actor=yield* identify(JSON.parse(String(a.caller)));
  if (!branch || actor.principal!==a.principal || !actor.write) fail("BINDING_STALE","The issuing authority expired.");
  yield* authorize(actor,branch,scope,sobolOperation("scope.resume")!.neededPermission,g);
  if (!(yield* officeBudgetReady(g,scope))) fail("INSUFFICIENT_BUDGET","The scope has no fresh spending authority.");
  return {actor,branch,scope};
}

export function* cancelOfficeActivations(g:Graph, scope:Scope) {
  const root=keyOf(g,scope.rootId);
  const active=yield* rows("SELECT * FROM sobol_control_activations WHERE branch=? AND status IN ('preparing','ready','running')",g.branch);
  for (const a of active) {
    const old = a.root === null ? null : String(a.root);
    if (contains(g,root,old) || contains(g,old,root)) yield* recordActivation(a,"cancelled","PAUSED");
  }
}

export function* recordActivation(a:OrgRow,status:"ready"|"running"|"failed"|"cancelled",reason?:string) {
  const state = yield* rows("UPDATE sobol_control_activations SET status=?,reason=? WHERE id=? AND status!=? AND status NOT IN ('failed','cancelled') RETURNING id",
    status,reason??null,String(a.id),status);
  if (!state.length) return;
  const [base]=yield* rows("SELECT * FROM sobol_control_commits WHERE operation_id=?",String(a.id));
  if (!base?.receipt) throw new Error("Missing activation intent receipt");
  const [branch]=yield* rows("SELECT generation FROM sobol_control_branches WHERE branch=?",String(a.branch));
  const g=yield* historicalOrgGraph(String(a.branch)), scope=activationScope(a,g);
  const initial=JSON.parse(String(base.receipt)),event=randomUUID(),stamp=new Date().toISOString();
  const [ins]=yield* rows(`INSERT INTO sobol_control_commits(branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING seq`,g.branch,g.at,Number(branch!.generation),Number(base.policy),stamp,String(a.principal),
    event,event,String(base.digest),"scope.resume",a.root===null?null:String(a.root),status==="running"?"scope.resumed":"operation.changed");
  const seq=Number(ins!.seq), failed=status==="failed"||status==="cancelled";
  const receipt={...initial,commitSeq:seq,branchRevision:g.at,status:failed?"failed":status==="running"?"succeeded":"running",
    phase:failed?null:status,error:failed?{code:reason??"TEMPORARILY_UNAVAILABLE",detail:"Native activation did not complete.",retryable:false,current:null,evidenceRef:null}:null,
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
