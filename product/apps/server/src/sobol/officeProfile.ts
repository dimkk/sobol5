import { parseSobolInput, type OwnerProfileIntent, type SobolInput } from "@t3tools/contracts/sobol-office";
import { contains, fail, keyOf, rows, type Actor, type Scope } from "./officeAuthority.ts";
import { type ModelCatalog, permittedModelIds } from "./officeModels.ts";
import { assertOfficeHostCanRun } from "./officeHostAuthority.ts";
import { saveOfficeProfile, type Graph, type OrgRow } from "./orgTime.ts";
import { isRecord } from "./intent.ts";

// Translate an owner action into a scoped configuration intent. The entity ID is
// part of canonical intent hashing, so a retry cannot reassign another member.
export function profileIntent(raw:unknown) {
  if (!isRecord(raw) || Object.keys(raw).sort().join()!=="args,expected,requestId,scope" ||
      !isRecord(raw.args) || Object.keys(raw.args).sort().join()!=="entityId,modelId" ||
      typeof raw.args.entityId!=="string" || typeof raw.args.modelId!=="string" ||
      !isRecord(raw.scope) || raw.scope.rootId!==null || raw.scope.extent!=="subtree")
    fail("INVALID_ARGUMENT","Choose one member in the live organization.");
  const v=raw as OwnerProfileIntent;
  return parseSobolInput("branch.configure",{
    requestId:v.requestId, expected:v.expected, scope:{...v.scope,rootId:v.args.entityId},
    args:{targetBranchId:v.scope.branchId,modelId:v.args.modelId},
  });
}

export function* configureOfficeProfile(actor:Actor, branch:OrgRow, scope:Scope, g:Graph,
    args:SobolInput<"branch.configure">["args"], catalog:ModelCatalog) {
  if (!actor.owner || actor.principal!==branch.creator || !scope.rootId || scope.extent!=="subtree" ||
      args.targetBranchId!==scope.branchId || !args.modelId || args.strategyRef)
    fail("FORBIDDEN","Owner and one member are required.");
  yield* assertOfficeHostCanRun(g.branch);
  const target=keyOf(g,scope.rootId)!;
  const member=g.nodes.get(target);
  if(member?.kind!=="matryoshka" || member.state==="inactive" ||
      (member.text?.startsWith('{"officeV1":') && JSON.parse(member.text).officeV1?.inactive===true))
    fail("INVALID_ARGUMENT","Choose an active member.");
  if(![...g.fences.values()].some(f=>f.scope==="subtree" && contains(g,f.root,target)))
    fail("BRANCH_NOT_PAUSED","Pause the member and its work first.");
  if(!(yield* permittedModelIds(actor,branch,scope,g,catalog)).includes(args.modelId))
    fail("MODEL_NOT_ALLOWED","Unavailable or unapproved profile.");
  const [unresolved]=yield* rows(`SELECT 1 FROM sobol_control_charges WHERE branch=? AND settlement IS NULL
    UNION ALL SELECT 1 FROM sobol_control_activations a LEFT JOIN sobol_control_native_orders j ON j.activation=a.id
    WHERE a.branch=? AND (a.status IN ('preparing','ready') OR (j.attempt IS NOT NULL AND j.settled=0)) LIMIT 1`,
    g.branch,g.branch);
  if(unresolved || [...g.nodes.values()].some(e=>e.kind==="effect" && ["unknown","reconcile"].includes(e.state??"")))
    fail("EXTERNAL_EFFECT_UNRESOLVED","Reconcile prior work and charges before switching.");
  const point=yield* saveOfficeProfile(g,target,args.modelId);
  return {scope,rev:point.at,kind:"branch",id:g.branch,key:target,
    digest:"sha256:"+point.digest,event:"branch.configured",phase:"paused" as const};
}
