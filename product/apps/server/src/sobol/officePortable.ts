import { newOfficeId } from "./officePlatform.ts";
import {parseSobolInput,sobolOperation,type SobolInput} from "@t3tools/contracts/sobol-office";
import {historicalOrgGraph,orgProgram,type OrgRow,type Graph} from "./orgTime.ts";
import {identify,authorize,contains,keyOf,rows,fail,type Scope,type Actor,type OfficeCaller} from "./officeAuthority.ts";

export type TransferOp = "state.export" | "state.restore";
type ExportRequest = SobolInput<"state.export">;
type RestoreRequest = SobolInput<"state.restore">;
export type TransferOrigin = {
  authority:string; organizationId:string; branchId:string; namespace:string; commitSeq:number;
  branchRevision:number; checkpointId:string; checkpointDigest:string; nativeDigest:string;
};
export type TransferPlan =
  | {kind:"export"; nativeDigest:string; origin:TransferOrigin; snapshot:Record<string,unknown>}
  | {kind:"restore"; digest:string; scope:Scope; local:boolean};
export type TransferProof =
  | {kind:"export"; nativeDigest:string; digest:string}
  | {kind:"restore"; digest:string; scope:Scope; origin:TransferOrigin; snapshot:Record<string,unknown>}
  | {kind:"denied"; code:string; detail:string};

function sameScope(a:Scope,b:Scope) {
  return a.organizationId===b.organizationId && a.branchId===b.branchId && a.rootId===b.rootId && a.extent===b.extent;
}
function* exportPoint(actor:Actor, branch:OrgRow, live:Graph, request:ExportRequest) {
  const {scope,args} = request;
  const [point] = yield* rows("SELECT * FROM sobol_control_points WHERE branch=? AND id=? AND digest=?",
    scope.branchId,args.checkpointRef.id,args.checkpointRef.digest);
  if (!point) fail("NOT_FOUND","No matching checkpoint is visible.");
  const descriptor=JSON.parse(String(point.descriptor)) as {scope:Scope;completeness:string;continuations:string[]};
  const historical=yield* historicalOrgGraph(scope.branchId,Number(point.source_rev));
  const selected=keyOf(historical,descriptor.scope.rootId), root=keyOf(historical,scope.rootId);
  if (!contains(historical,root,selected) || (scope.extent==="self" && (selected!==root || descriptor.scope.extent!=="self")))
    fail("SCOPE_MISMATCH","Checkpoint exceeds the requested scope.");
  const permission=sobolOperation("state.export")!.neededPermission;
  yield* authorize(actor,branch,descriptor.scope,permission,historical);
  yield* authorize(actor,branch,descriptor.scope,permission,live);
  if (descriptor.completeness!=="complete" || !descriptor.continuations.includes("portable"))
    fail("CHECKPOINT_INCOMPLETE","This checkpoint has no complete portable continuation.");
  return {nativeDigest:String(point.native_digest),selected,sourceSeq:Number(point.source_seq),sourceRev:Number(point.source_rev)};
}
function manifestDigest(req:RestoreRequest) {
  const {manifestRef,expectedManifestDigest}=req.args;
  if (expectedManifestDigest!==manifestRef.digest || manifestRef.id!=="manifest-"+manifestRef.digest.slice(7))
    fail("MANIFEST_INVALID","No matching verified manifest is available.");
  return manifestRef.digest;
}

// The native writer repeats authority, expected revisions, idempotency and
// checkpoint checks after the immutable asset work outside the writer lock.
export function* planTransfer(caller:OfficeCaller,op:TransferOp,input:unknown) {
  const req=parseSobolInput(op,input);
  const {scope,expected}=req;
  const actor=yield* identify(caller);
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",scope.branchId,scope.organizationId);
  if (!branch) fail("FORBIDDEN","Scope is unavailable.");
  const live=yield* historicalOrgGraph(scope.branchId);
  yield* authorize(actor,branch,scope,sobolOperation(op)!.neededPermission,live);
  const [prior]=yield* rows("SELECT 1 FROM sobol_control_commits WHERE principal=? AND request=?",actor.principal,req.requestId);
  const [authority]=yield* rows("SELECT id,policy FROM sobol_control_authority WHERE singleton=1");
  if (prior || expected.policyRevision!==Number(authority?.policy) || expected.branchRevision!==live.at ||
      expected.activationGeneration!==Number(branch.generation)) return null;
  if (op==="state.export") {
    const source=req as ExportRequest;
    const {nativeDigest,sourceSeq,sourceRev}=yield* exportPoint(actor,branch,live,source);
    const snapshot=yield* orgProgram({op:"export",checkpoint:nativeDigest});
    const origin:TransferOrigin={authority:String(authority!.id),organizationId:scope.organizationId,branchId:scope.branchId,
      namespace:String(snapshot.sourceId),commitSeq:sourceSeq,branchRevision:sourceRev,checkpointId:source.args.checkpointRef.id,
      checkpointDigest:source.args.checkpointRef.digest,nativeDigest};
    return {kind:"export" as const,nativeDigest,origin,snapshot};
  }
  const digest=manifestDigest(req as RestoreRequest);
  const [local]=yield* rows(`SELECT 1 FROM sobol_control_commits WHERE branch=? AND operation='state.export'
    AND json_extract(receipt,'$.status')='succeeded' AND json_extract(receipt,'$.resultRef.digest')=?
    AND json_extract(receipt,'$.resultRef.scope.organizationId')=? AND json_extract(receipt,'$.resultRef.scope.rootId') IS ?
    AND json_extract(receipt,'$.resultRef.scope.extent')=? LIMIT 1`,scope.branchId,digest,scope.organizationId,scope.rootId,scope.extent);
  return {kind:"restore" as const,digest,scope,local:!!local};
}

export function* commitTransfer(actor:Actor, op:TransferOp, input:unknown, branch:OrgRow, graph:Graph,
    operationId:string, proof?:TransferProof) {
  if (proof?.kind==="denied") fail(proof.code,proof.detail);
  if (op==="state.export") {
    const req=parseSobolInput("state.export",input);
    const point=yield* exportPoint(actor,branch,graph,req);
    if (proof?.kind!=="export" || proof.nativeDigest!==point.nativeDigest)
      fail("ASSET_CLOSURE_INCOMPLETE","The portable closure has no durable verified bytes.");
    yield* rows(`INSERT INTO sobol_control_exports(manifest_digest,branch,checkpoint_id,publication_id)
      VALUES(?,?,?,?) ON CONFLICT(manifest_digest) DO NOTHING`,proof.digest,graph.branch,req.args.checkpointRef.id,operationId);
    return {scope:req.scope,rev:graph.at,kind:"manifest",id:"manifest-"+proof.digest.slice(7),key:point.selected,
      digest:proof.digest,event:"operation.changed",phase:null};
  }
  const req=parseSobolInput("state.restore",input);
  const digest=manifestDigest(req);
  if (proof?.kind!=="restore" || proof.digest!==digest || !sameScope(proof.scope,req.scope))
    fail("MANIFEST_INVALID","No matching verified manifest is available.");
  const child=newOfficeId();
  yield* orgProgram({op:"restore",branch:child,request:"office.restore."+operationId,snapshot:proof.snapshot});
  const paused=yield* orgProgram({op:"pause",branch:child,root:null,scope:"subtree",expected:0,request:"office.restore-fence."+operationId});
  const restored=yield* historicalOrgGraph(child);
  const advisor=[...restored.nodes.values()].find(entity=>{
    if (entity.kind!=="matryoshka" || !entity.text) return false;
    try {return JSON.parse(entity.text).officeV1?.role==="advisor";} catch {return false;}
  });
  yield* rows("INSERT INTO sobol_control_branches(branch,org,name,creator,advisor) VALUES(?,?,?,?,?)",
    child,req.scope.organizationId,req.args.name,String(branch.creator),advisor?.key??null);
  const o=proof.origin;
  yield* rows(`INSERT INTO sobol_control_restores(branch,source_authority,source_org,source_branch,source_namespace,
    source_seq,source_rev,checkpoint_id,checkpoint_digest,native_digest,manifest_digest) VALUES(?,?,?,?,?,?,?,?,?,?,?)`,
    child,o.authority,o.organizationId,o.branchId,o.namespace,o.commitSeq,o.branchRevision,o.checkpointId,o.checkpointDigest,o.nativeDigest,digest);
  const scope:Scope={organizationId:req.scope.organizationId,branchId:child,rootId:null,extent:"subtree"};
  return {scope,rev:Number(paused.at),kind:"branch",id:child,key:null,digest,event:"branch.created",phase:"paused" as const,
    relatedScope:{branch:graph.branch,rev:graph.at,generation:Number(branch.generation),subject:keyOf(graph,req.scope.rootId)}};
}
