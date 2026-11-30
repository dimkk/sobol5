// The SQLite program also runs directly from the installed offline owner CLI.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { randomUUID } from "node:crypto";
import { isRecord } from "./intent.ts";
import { fail, hash, identify, rows, type Program, type Scope } from "./officeAuthority.ts";
import { publishNative } from "./officeNativeHistory.ts";
import { historicalOrgGraph, instanceId, type Graph, type OrgRow } from "./orgTime.ts";
import { prepareExternalObservation, registerExternalObservation } from "./officeEffectEvidence.ts";
import { hostFenceReason } from "./officeHostGuard.ts";

type Expected = { branchRevision:number; activationGeneration:number; policyRevision:number };
type Target = { schemaVersion:"sobol.cutover.target.v1"; authority:string; reservation:string };
type Seal = {
  schemaVersion:"sobol.cutover.retirement.v1"; target:Target; sourceAuthority:string; sourceOrg:string;
  sourceBranch:string; sourceNamespace:string; sourceSeq:number; sourceRev:number; sourceGeneration:number;
  checkpointId:string; checkpointDigest:string; nativeDigest:string; manifestDigest:string;
};

function exact(value:unknown, keys:string[]): value is Record<string,unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value) &&
    Object.keys(value).length===keys.length && keys.every(k=>Object.hasOwn(value,k));
}
const matches=(value:unknown, pattern:RegExp): value is string => typeof value === "string" && pattern.test(value);
const hex32=/^[a-f0-9]{32}$/, hex64=/^[a-f0-9]{64}$/, digest=/^sha256:[a-f0-9]{64}$/,
  uuid=/^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i,
  id=/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/;
function uint(n:unknown):n is number { return typeof n==="number" && Number.isSafeInteger(n) && n>=0; }
function isTarget(t:unknown):t is Target {
  return exact(t,["schemaVersion","authority","reservation"]) && t.schemaVersion==="sobol.cutover.target.v1" &&
    matches(t.authority,hex32) && matches(t.reservation,uuid);
}
function isSeal(s:unknown):s is Seal {
  return exact(s,["schemaVersion","target","sourceAuthority","sourceOrg","sourceBranch","sourceNamespace","sourceSeq","sourceRev",
    "sourceGeneration","checkpointId","checkpointDigest","nativeDigest","manifestDigest"]) &&
    s.schemaVersion==="sobol.cutover.retirement.v1" && isTarget(s.target) && matches(s.sourceAuthority,hex32) &&
    matches(s.sourceOrg,id) && matches(s.sourceBranch,id) && matches(s.sourceNamespace,hex32) && uint(s.sourceSeq) &&
    uint(s.sourceRev) && uint(s.sourceGeneration) && matches(s.checkpointId,id) && matches(s.checkpointDigest,digest) &&
    matches(s.nativeDigest,hex64) && matches(s.manifestDigest,digest);
}
function wholeScope(scope:unknown):scope is Scope {
  return exact(scope,["organizationId","branchId","rootId","extent"]) && matches(scope.organizationId,id) &&
    matches(scope.branchId,id) && scope.rootId===null && scope.extent==="subtree";
}
function expected(v:unknown):v is Expected {
  return exact(v,["branchRevision","activationGeneration","policyRevision"]) &&
    uint(v.branchRevision) && uint(v.activationGeneration) && uint(v.policyRevision);
}
export function* assertOfficeHostCanRun(branch:string):Program<void>{
  const reason=yield* hostFenceReason(branch);
  if(reason)fail("BINDING_STALE",reason);
}
function* actionEvent(branch:string, rev:number, generation:number, principal:string, op:string, handle:string, seal:string) {
  yield* rows(`INSERT INTO sobol_control_commits
    (branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    SELECT ?,?,?,policy,strftime('%Y-%m-%dT%H:%M:%fZ','now'),?,?,?,?,?,NULL,'operation.changed'
    FROM sobol_control_authority WHERE singleton=1`,branch,rev,generation,principal,op+":"+handle,randomUUID(),seal,op);
}
function* fresh(scope:Scope, stamp:Expected, branch:OrgRow):Program<Graph>{
  yield* publishNative(scope.branchId);
  const [row]=yield* rows("SELECT generation,(SELECT policy FROM sobol_control_authority WHERE singleton=1) AS policy FROM sobol_control_branches WHERE branch=?",scope.branchId);
  const g=yield* historicalOrgGraph(scope.branchId);
  if (!row || scope.organizationId!==branch.org) fail("FORBIDDEN","Unknown owner scope");
  if(stamp.policyRevision!==row.policy)fail("POLICY_CHANGED","Owner policy changed");
  if(stamp.activationGeneration!==row.generation)fail("GENERATION_CHANGED","Branch generation changed");
  if(stamp.branchRevision!==g.at)fail("STALE_REVISION","Branch revision changed");
  if(![...g.fences.values()].some(f=>f.root===null && f.scope==="subtree")) fail("BRANCH_NOT_PAUSED","A whole-organization pause is required");
  return g;
}
// Retirement cannot race a live provider loop. A native turn may issue more
// HTTP requests before terminal notification; a queued cancel is not quiescence.
export function* requireOfficeHostQuiescence(graph:Graph):Program<void>{
  const blocked=()=>fail("EXTERNAL_EFFECT_UNRESOLVED","Wait for terminal native attempts, settled reservations and evidenced effects");
  // An uncertain external outcome travels in the exact checkpoint. It issues no
  // resend authority. The physical attempts and holds below must still be drained.
  const retainedEffects = new Set(["unknown","reconcile","settled","cancelled","historical"]);
  if([...graph.nodes.values()].some(e=>(e.kind==="effect" && !retainedEffects.has(e.state??""))
    || (e.kind==="lease" && !["ungranted","released","expired","cancelled"].includes(e.state??""))))blocked();
  const tables=new Set((yield* rows("SELECT name FROM sqlite_schema WHERE type='table'")).map(r=>r.name));
  if(tables.has("sobol_control_charges") && (yield* rows("SELECT 1 FROM sobol_control_charges WHERE branch=? AND settlement IS NULL LIMIT 1",graph.branch)).length)blocked();
  if(tables.has("sobol_control_native_orders")){
    const columns=yield* rows("PRAGMA table_info(sobol_control_native_orders)");
    // Older source generations cannot attest a completed workspace. A prior
    // admission remains unreconciled until a trusted seal has been recorded.
    const tree=columns.some(c=>c.name==="sealed_tree")?"n.sealed_tree":"NULL";
    const jobs=yield* rows(`SELECT a.status,n.attempt,n.submitted,n.settled,${tree} AS sealed_tree,r.status AS run_status,t.status AS attempt_status
      FROM sobol_control_native_orders n JOIN sobol_control_activations a ON a.id=n.activation
      LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=n.run
      LEFT JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=n.attempt AND t.run_id=n.run WHERE a.branch=?`,graph.branch);
    const terminal=new Set(["completed","failed","cancelled","interrupted","rolled_back"]);
    for(const j of jobs)if(!(j.status==="cancelled" && j.submitted===0 && j.attempt===null) &&
       !(j.settled===1 && typeof j.sealed_tree==="string" && /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(j.sealed_tree) && terminal.has(String(j.run_status)) && terminal.has(String(j.attempt_status))))blocked();
  }
  if(tables.has("sobol_control_activations") && (yield* rows("SELECT 1 FROM sobol_control_activations WHERE branch=? AND status IN ('preparing','ready') LIMIT 1",graph.branch)).length)blocked();
  // Namespaces are branch-local. A scope filter using org-wide names would
  // accidentally suppress another branch's ability to retire independently.
  const prefix="s5."+Buffer.from(graph.namespace,"hex").toString("base64url")+".";
  if(tables.has("sobol_model_attempts") && (yield* rows("SELECT 1 FROM sobol_model_attempts WHERE substr(work_order_id,1,?)=? AND state<>'settled' LIMIT 1",prefix.length,prefix)).length)blocked();
  if(tables.has("sobol_bindings")){
    const stale=yield* rows(`SELECT 1 FROM sobol_bindings b LEFT JOIN orchestration_v2_projection_runs r ON r.run_id=b.run_id
      LEFT JOIN orchestration_v2_projection_run_attempts t ON t.attempt_id=b.attempt_id AND t.run_id=b.run_id
      WHERE substr(b.work_order_id,1,?)=? AND (coalesce(r.status,'unknown') NOT IN ('completed','failed','cancelled','interrupted','rolled_back')
      OR coalesce(t.status,'unknown') NOT IN ('completed','failed','cancelled','interrupted','rolled_back')) LIMIT 1`,prefix.length,prefix);
    if(stale.length)blocked();
  }
  if(tables.has("sobol_tool_reservations")){
    // Legacy reservations have no independent terminal column. Only an
    // observed, reconciled native effect is eligible to discharge the hold.
    const reservations=yield* rows("SELECT work_order_id,invocation_id,generation FROM sobol_tool_reservations WHERE substr(work_order_id,1,?)=?",prefix.length,prefix);
    for(const r of reservations){
      const order=[...graph.nodes.values()].find(e=>e.kind==="order" && instanceId(graph.namespace,e.key)===r.work_order_id);
      if(!order)blocked();
      const key="n."+hash([graph.namespace,order!.key,"tool",[r.invocation_id,r.generation]]).slice(0,38);
      const e=graph.nodes.get(key);
      if(!e || !["settled","cancelled","historical"].includes(e.state??""))blocked();
    }
  }
}
function* bump(branch:string) {
  const [b]=yield* rows("UPDATE sobol_control_branches SET generation=generation+1 WHERE branch=? RETURNING generation",branch);
  yield* rows("DELETE FROM sobol_control_grants WHERE branch=?",branch);
  return Number(b!.generation);
}

// Called only by the native, loopback owner ingress. BEGIN/writer precedes
// CAS, reservation, grant invalidation and receipt creation on each host.
export function* ownerCutover(sessionId:string, raw:unknown):Program<unknown>{
  if(!isRecord(raw) || typeof raw.op!=="string")fail("INVALID_ARGUMENT","Unknown host command");
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const actor=yield* identify({channel:"office",sessionId});
  if(!actor.owner)fail("FORBIDDEN","Installation owner required");
  const [authority]=yield* rows("SELECT id FROM sobol_control_authority WHERE singleton=1");
  const local=String(authority!.id);
  if(raw.op==="cutover.target"){
    if(!exact(raw,["op","requestId"]) || !matches(raw.requestId,uuid))fail("INVALID_ARGUMENT","A valid reservation request ID is required");
    yield* rows("INSERT INTO sobol_host_targets VALUES(?,?,?,?) ON CONFLICT(request) DO NOTHING",raw.requestId,randomUUID(),local,actor.principal);
    const [t]=yield* rows("SELECT reservation FROM sobol_host_targets WHERE request=? AND principal=? AND authority=?",raw.requestId,actor.principal,local);
    if(!t)fail("FORBIDDEN","Reservation does not belong to this installation owner");
    return {schemaVersion:"sobol.cutover.target.v1",authority:local,reservation:t.reservation};
  }
  if(raw.op==="cutover.status"){
    if(!exact(raw,["op","scope"]) || !wholeScope(raw.scope))fail("INVALID_ARGUMENT","Whole-branch status scope required");
    const [branch]=yield* rows("SELECT branch FROM sobol_control_branches WHERE branch=? AND org=? AND creator=?",raw.scope.branchId,raw.scope.organizationId,actor.principal);
    if(!branch)fail("FORBIDDEN","Scope is unavailable");
    yield* publishNative(raw.scope.branchId);
    const [b]=yield* rows("SELECT generation,(SELECT policy FROM sobol_control_authority WHERE singleton=1) AS policy FROM sobol_control_branches WHERE branch=?",raw.scope.branchId);
    const reason=yield* hostFenceReason(raw.scope.branchId);
    const [retired]=yield* rows("SELECT seal_digest FROM sobol_host_retirements WHERE branch=?",raw.scope.branchId);
    const [activated]=yield* rows("SELECT seal_digest FROM sobol_host_activations WHERE branch=?",raw.scope.branchId);
    return {authority:local,branch:raw.scope.branchId,generation:b!.generation,policyRevision:b!.policy,branchRevision:(yield* historicalOrgGraph(raw.scope.branchId)).at,phase:reason==="source-retired"?"source-retired":
      reason==="restore-not-activated"?"restore-awaiting-cutover":activated?"receiver-authorized":"local",sealDigest:retired?.seal_digest??activated?.seal_digest??null};
  }
  if(raw.op==="control.effectEvidence"){
    if(!exact(raw,["op","scope","expected","observation"]) || !wholeScope(raw.scope) || !expected(raw.expected))
      fail("INVALID_ARGUMENT","Restored whole scope, expected versions and external observation are required");
    const scope=raw.scope;
    const [branch]=yield* rows(`SELECT b.*,o.namespace FROM sobol_control_branches b JOIN sobol_org_branches o USING(branch)
      WHERE b.branch=? AND b.org=? AND b.creator=?`,scope.branchId,scope.organizationId,actor.principal);
    if(!branch)fail("FORBIDDEN","Restored scope is unavailable to this owner");
    const evidence=yield* prepareExternalObservation(scope.branchId,String(branch.namespace),local,raw.observation);
    if(evidence.prior)return evidence.prior;
    if((yield* hostFenceReason(scope.branchId))!=="restore-not-activated")fail("FORBIDDEN","Receiver must await owner cutover");
    const graph=yield* fresh(scope,raw.expected,branch);
    return yield* registerExternalObservation(graph,evidence);
  }
  const retiring=raw.op==="cutover.retire";
  if(!(retiring || raw.op==="cutover.activate") || !exact(raw,retiring?
    ["op","scope","expected","manifestDigest","target"]:["op","scope","expected","seal","expectedSealDigest"]) ||
    !wholeScope(raw.scope) || !expected(raw.expected))fail("INVALID_ARGUMENT","A whole organization and exact expected versions are required");
  const scope=raw.scope, stamp=raw.expected;
  const [branch]=yield* rows("SELECT b.*,o.namespace FROM sobol_control_branches b JOIN sobol_org_branches o USING(branch) WHERE b.branch=? AND b.org=? AND b.creator=?",scope.branchId,scope.organizationId,actor.principal);
  if(!branch)fail("FORBIDDEN","Branch is unavailable to this owner");
  if(retiring){
    if(!isTarget(raw.target) || raw.target.authority===local || !matches(raw.manifestDigest,digest))fail("INVALID_ARGUMENT","A different receiver and the exact exported manifest are required");
    const target=raw.target;
    const [prior]=yield* rows("SELECT * FROM sobol_host_retirements WHERE branch=?",scope.branchId);
    if(prior){
      if(prior.target_authority!==target.authority || prior.reservation!==target.reservation || prior.manifest_digest!==raw.manifestDigest)
        fail("BINDING_STALE","Source was permanently retired to a different target");
      return {seal:JSON.parse(String(prior.seal)),sealDigest:prior.seal_digest};
    }
    const g=yield* fresh(scope,stamp,branch);
    yield* assertOfficeHostCanRun(scope.branchId);
    yield* requireOfficeHostQuiescence(g);
    const [point]=yield* rows(`SELECT p.* FROM sobol_control_exports x JOIN sobol_control_points p ON p.id=x.checkpoint_id AND p.branch=x.branch
      JOIN sobol_control_commits c ON c.operation_id=x.publication_id AND c.branch=x.branch
      WHERE x.branch=? AND x.manifest_digest=? AND p.root IS NULL AND p.extent='subtree'`,scope.branchId,raw.manifestDigest);
    if(!point || point.source_rev!==g.at)fail("CHECKPOINT_INCOMPLETE","Export a whole-organization checkpoint at the paused source revision");
    const seal:Seal={schemaVersion:"sobol.cutover.retirement.v1",target,sourceAuthority:local,sourceOrg:scope.organizationId,
      sourceBranch:scope.branchId,sourceNamespace:String(branch.namespace),sourceSeq:Number(point.source_seq),sourceRev:g.at,
      sourceGeneration:stamp.activationGeneration,checkpointId:String(point.id),checkpointDigest:String(point.digest),
      nativeDigest:String(point.native_digest),manifestDigest:raw.manifestDigest};
    if(!isSeal(seal))fail("MANIFEST_INVALID","Export provenance is incomplete");
    const sealDigest="sha256:"+hash(seal);
    yield* rows("INSERT INTO sobol_host_retirements VALUES(?,?,?,?,?,?,?)",scope.branchId,target.authority,target.reservation,raw.manifestDigest,JSON.stringify(seal),sealDigest,actor.principal);
    const generation=yield* bump(scope.branchId);
    yield* actionEvent(scope.branchId,g.at,generation,actor.principal,"cutover.retire",target.reservation,sealDigest);
    return {seal,sealDigest};
  }
  if(!isSeal(raw.seal) || !matches(raw.expectedSealDigest,digest) || raw.expectedSealDigest!=="sha256:"+hash(raw.seal))
    fail("MANIFEST_INVALID","Owner-transferred seal digest does not match");
  const seal=raw.seal, sealDigest=raw.expectedSealDigest;
  if(seal.target.authority!==local || seal.sourceAuthority===local)fail("FORBIDDEN","Seal belongs to a different installation");
  const [reservation]=yield* rows("SELECT 1 FROM sobol_host_targets WHERE reservation=? AND authority=? AND principal=?",seal.target.reservation,local,actor.principal);
  if(!reservation)fail("FORBIDDEN","No matching local owner reservation");
  const [prior]=yield* rows("SELECT * FROM sobol_host_activations WHERE branch=? OR reservation=? OR (source_authority=? AND source_branch=?)",scope.branchId,seal.target.reservation,seal.sourceAuthority,seal.sourceBranch);
  if(prior){
    if(prior.branch!==scope.branchId || prior.seal_digest!==sealDigest)fail("BINDING_STALE","This retirement was already consumed");
    return {phase:"paused",generation:prior.generation,branch:scope.branchId,sealDigest};
  }
  const g=yield* fresh(scope,stamp,branch);
  const [r]=yield* rows("SELECT * FROM sobol_control_restores WHERE branch=?",scope.branchId);
  if(!r || r.source_authority!==seal.sourceAuthority || r.source_org!==seal.sourceOrg || r.source_branch!==seal.sourceBranch ||
    r.source_namespace!==seal.sourceNamespace || r.source_seq!==seal.sourceSeq || r.source_rev!==seal.sourceRev ||
    r.checkpoint_id!==seal.checkpointId || r.checkpoint_digest!==seal.checkpointDigest || r.native_digest!==seal.nativeDigest ||
    r.manifest_digest!==seal.manifestDigest)fail("MANIFEST_INVALID","Restored state does not match the retired source proof");
  if([...g.nodes.values()].some(e=>e.kind==="effect" && ["unknown","reconcile"].includes(e.state??"")))fail("EXTERNAL_EFFECT_UNRESOLVED","Witnessed reconciliation is required before production activation");
  const generation=yield* bump(scope.branchId);
  yield* rows("INSERT INTO sobol_host_activations VALUES(?,?,?,?,?,?,?)",scope.branchId,seal.target.reservation,seal.sourceAuthority,seal.sourceBranch,sealDigest,generation,actor.principal);
  yield* actionEvent(scope.branchId,g.at,generation,actor.principal,"cutover.activate",seal.target.reservation,sealDigest);
  return {phase:"paused",generation,branch:scope.branchId,sealDigest};
}
