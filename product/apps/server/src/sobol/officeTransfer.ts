import type {SobolInput} from "@t3tools/contracts/sobol-office";
import {parseSobolInput} from "@t3tools/contracts/sobol-office";
import {resolveAcceptedResult} from "./officeAcceptance.ts";
import {graphAtCut} from "./officeBranches.ts";
import {OfficeFault,authorize,contains,fail,identify,keyOf,rows,type Actor,type OfficeCaller} from "./officeAuthority.ts";
import {historicalOrgGraph,instanceId,publishOfficeArtifact,type Graph} from "./orgTime.ts";

type Request=SobolInput<"result.transfer">;
function* selected(actor:Actor, req:Request) {
  const {scope:target,args}=req, {scope,readPoint}=args.source;
  if(scope.organizationId!==target.organizationId || scope.branchId===target.branchId)
    fail("SCOPE_MISMATCH","Transfer requires two branches of one authorized organization.");
  const [sourceBranch]=yield* rows("SELECT * FROM sobol_control_branches WHERE org=? AND branch=?",scope.organizationId,scope.branchId);
  if(!sourceBranch) fail("FORBIDDEN","The source is unavailable.");
  const live=yield* historicalOrgGraph(scope.branchId);
  yield* authorize(actor,sourceBranch,scope,"sobol:history:read",live);
  yield* authorize(actor,sourceBranch,scope,"sobol:evidence:read",live);
  const {graph,positioned}=yield* graphAtCut(scope,readPoint,live);
  yield* authorize(actor,sourceBranch,scope,"sobol:history:read",graph);
  yield* authorize(actor,sourceBranch,scope,"sobol:evidence:read",graph);
  const accepted=yield* resolveAcceptedResult(actor,scope,graph,args,positioned.commitSeq);
  const root=keyOf(graph,scope.rootId);
  const visible=(key:string)=>scope.extent==="self" ? root===key : contains(graph,root,key);
  if(!visible(accepted.itemKey))fail("SCOPE_MISMATCH","The result lies outside the selected source.");
  for(const key of [accepted.decisionKey,accepted.criteriaKey]){
    if(visible(key))continue;
    const evidence={...scope,extent:"self" as const,rootId:instanceId(graph.namespace,key)};
    yield* authorize(actor,sourceBranch,evidence,"sobol:evidence:read",live);
    yield* authorize(actor,sourceBranch,evidence,"sobol:evidence:read",graph);
  }
  const item=graph.nodes.get(accepted.itemKey);
  const files=item?.refs.filter(ref=>ref.kind==="artifact")??[];
  if(files.length!==1 || accepted.artifactDigest!==args.artifactRef.digest)
    fail("ARTIFACT_CHANGED","The selected immutable bytes differ from the accepted result.");
  return {graph,positioned,accepted,files};
}

export function* transferClosurePlan(caller:OfficeCaller,input:unknown) {
  const req=parseSobolInput("result.transfer",input);
  const actor=yield* identify(caller);
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE org=? AND branch=?",req.scope.organizationId,req.scope.branchId);
  if(!branch) fail("FORBIDDEN","The target is unavailable.");
  yield* authorize(actor,branch,req.scope,"sobol:result:transfer",yield* historicalOrgGraph(req.scope.branchId));
  const [prior]=yield* rows("SELECT 1 AS found FROM sobol_control_commits WHERE principal=? AND request=?",actor.principal,req.requestId);
  if(prior)return [];
  return (yield* selected(actor,req)).files;
}

export function* transferOfficeResult(actor:Actor,req:Request,target:Graph,verified:ReadonlySet<string>) {
  const {scope,args}=req;
  if(scope.extent==="self")fail("SCOPE_MISMATCH","Publishing a child requires an authorized target subtree.");
  const root=keyOf(target,scope.rootId), parent=args.targetParentId===null?root:keyOf(target,args.targetParentId);
  if(!contains(target,root,parent))fail("SCOPE_MISMATCH","The destination lies outside the target scope.");
  const source=yield* selected(actor,req);
  if(source.files.some(f=>!verified.has(f.kind+"/"+f.oid)))
    fail("ASSET_CLOSURE_INCOMPLETE","The selected accepted bytes are unavailable on the target host.");
  const {itemKey,decisionKey}=source.accepted;
  try {
    const publication=yield* publishOfficeArtifact(target,source.graph,itemKey,decisionKey,parent,{
      artifactDigest:args.artifactRef.digest,acceptanceDigest:args.acceptanceRef.digest,
      criteriaDigest:args.criteriaRef.digest,criteriaRevision:args.criteriaRef.revision,
      sourceCommitSeq:source.positioned.commitSeq});
    return {scope,rev:publication.at,key:publication.key,id:publication.id,kind:"publication",
      digest:args.artifactRef.digest,event:"artifact.published",phase:null};
  } catch(error) {
    if(error instanceof OfficeFault)throw error;
    if(error instanceof Error && error.message==="target result conflict")
      fail("TRANSFER_CONFLICT","The target already contains a different result at this destination.");
    throw error;
  }
}
