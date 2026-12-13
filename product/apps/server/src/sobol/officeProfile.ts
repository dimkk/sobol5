import type { OwnerProfile } from "@t3tools/contracts/sobol-office";
import { qualifiedOfficeProfiles, type Trial } from "./officeQualification.ts";
import { reviseMethod } from "./officeMethods.ts";
import { parseSobolInput, type OwnerProfileIntent, type SobolInput } from "@t3tools/contracts/sobol-office";
import { contains, fail, keyOf, rows, type Actor, type Scope } from "./officeAuthority.ts";
import { type ModelCatalog, permittedModelIds } from "./officeModels.ts";
import { assertOfficeHostCanRun } from "./officeHostAuthority.ts";
import { hostFenceReason } from "./officeHostGuard.ts";
import { inheritedOfficeModel, instanceId, officeEntityModel, officeMemberProfile, writeOfficeDefinition, saveOfficeProfile, type Graph, type OrgRow } from "./orgTime.ts";
import { isRecord } from "./intent.ts";

// Translate an owner action into a scoped configuration intent. The entity ID is
// part of canonical intent hashing, so a retry cannot reassign another member.
export function profileIntent(raw:unknown) {
  if (!isRecord(raw) || Object.keys(raw).sort().join()!=="args,expected,requestId,scope" ||
      !isRecord(raw.args) || !["entityId,modelId","entityId,modelId,strategyRef"].includes(Object.keys(raw.args).sort().join()) ||
      ("strategyRef" in raw.args && (!isRecord(raw.args.strategyRef) ||
        (raw.args.strategyRef.id!=="adopt" && raw.args.strategyRef.id!=="revert"))) ||
      typeof raw.args.entityId!=="string" || typeof raw.args.modelId!=="string" ||
      !isRecord(raw.scope) || raw.scope.rootId!==null || raw.scope.extent!=="subtree")
    fail("INVALID_ARGUMENT","Choose one member in the live organization.");
  const v=raw as OwnerProfileIntent;
  return parseSobolInput("branch.configure",{
    requestId:v.requestId, expected:v.expected, scope:{...v.scope,rootId:v.args.entityId},
    args:{targetBranchId:v.scope.branchId,modelId:v.args.modelId,...(v.args.strategyRef?{strategyRef:v.args.strategyRef}:{})},
  });
}

// Only this owner facade accepts the mode flag. branch.configure retains its
// frozen envelope and the previous manual selection is a required comparison.
export function ownerProfileAction(raw:unknown) {
  if(isRecord(raw) && isRecord(raw.args) && Object.hasOwn(raw.args,"automatic")){
    if(raw.args.automatic!==true || Object.hasOwn(raw.args,"strategyRef"))
      fail("INVALID_ARGUMENT","Choose automatic selection or one manual profile.");
    const args={...raw.args};
    delete args.automatic;
    return {intent:profileIntent({...raw,args}),automatic:true};
  }
  return {intent:profileIntent(raw),automatic:false};
}

function activeMember(g:Graph,target:string) {
  const member=g.nodes.get(target);
  if(member?.kind==="matryoshka" && member.state!=="inactive" &&
      !(member.text?.startsWith('{"officeV1":') && JSON.parse(member.text).officeV1?.inactive===true))return member;
}
const paused=(g:Graph,target:string)=>[...g.fences.values()].some(f=>f.scope==="subtree" && contains(g,f.root,target));
function* unresolvedProfileWork(g:Graph) {
  const [unresolved]=yield* rows(`SELECT 1 FROM sobol_control_charges WHERE branch=? AND settlement IS NULL
    UNION ALL SELECT 1 FROM sobol_control_activations a LEFT JOIN sobol_control_native_orders j ON j.activation=a.id
    WHERE a.branch=? AND (a.status IN ('preparing','ready') OR (j.attempt IS NOT NULL AND j.settled=0)) LIMIT 1`,
    g.branch,g.branch);
  return !!unresolved || [...g.nodes.values()].some(e=>e.kind==="effect" && ["unknown","reconcile"].includes(e.state??""));
}

export function* automaticProfileView(g:Graph,profiles:readonly OwnerProfile[]) {
  const automaticMembers:string[]=[],automaticEligible:string[]=[];
  const available=new Set(profiles.map(p=>p.modelId));
  const changeable=available.size && !(yield* hostFenceReason(g.branch)) && !(yield* unresolvedProfileWork(g));
  for(const node of g.nodes.values()){
    if(node.kind!=="matryoshka")continue;
    const profile=officeMemberProfile(g,node.key);
    if(!profile)continue;
    const id=instanceId(g.namespace,node.key);
    if(profile.automatic)automaticMembers.push(id);
    else if(changeable && available.has(profile.modelId) && activeMember(g,node.key) && paused(g,node.key) &&
      !inheritedOfficeModel(g,node.key))automaticEligible.push(id);
  }
  return {automaticEligible,automaticMembers};
}

export function* configureOfficeProfile(actor:Actor, branch:OrgRow, scope:Scope, g:Graph,
    args:SobolInput<"branch.configure">["args"], catalog:ModelCatalog, profiles:readonly OwnerProfile[]=[], automatic=false) {
  if (!actor.owner || actor.principal!==branch.creator || !scope.rootId || scope.extent!=="subtree" ||
      args.targetBranchId!==scope.branchId || !args.modelId)
    fail("FORBIDDEN","Owner and one member are required.");
  yield* assertOfficeHostCanRun(g.branch);
  const target=keyOf(g,scope.rootId)!;
  const member=activeMember(g,target);
  if(!member)
    fail("INVALID_ARGUMENT","Choose an active member.");
  if(!paused(g,target))
    fail("BRANCH_NOT_PAUSED","Pause the member and its work first.");
  if(!(yield* permittedModelIds(actor,branch,scope,g,catalog)).includes(args.modelId))
    fail("MODEL_NOT_ALLOWED","Unavailable or unapproved profile.");
  if(yield* unresolvedProfileWork(g))
    fail("EXTERNAL_EFFECT_UNRESOLVED","Reconcile prior work and charges before switching.");
  if(automatic){
    const profile=officeMemberProfile(g,target);
    if(args.strategyRef || !profile || profile.automatic || profile.modelId!==args.modelId || inheritedOfficeModel(g,target))
      fail("MODEL_NOT_ALLOWED","Automatic selection requires the current manual profile and no inherited model restriction.");
  }
  if(args.strategyRef){
    const ref=args.strategyRef;
    if((ref.id!=="adopt" && ref.id!=="revert") || officeEntityModel(g,target)!==args.modelId)
      fail("INVALID_ARGUMENT","Choose a procedure for the unchanged member profile.");
    const passed:Trial[]=[];
    const now=Date.now();
    // Never accept grades, methods, house IDs or test results from the caller.
    if(ref.id==="adopt")yield* qualifiedOfficeProfiles(g,profiles,now,passed);
    const revised=reviseMethod(g,member,{id:ref.id,digest:ref.digest},passed,now);
    const change=yield* writeOfficeDefinition(g,revised);
    return {scope,rev:change.at,kind:"branch",id:g.branch,key:target,
      digest:"sha256:"+change.digest,event:"branch.configured",phase:"paused" as const};
  }
  const point=yield* saveOfficeProfile(g,target,args.modelId,automatic);
  return {scope,rev:point.at,kind:"branch",id:g.branch,key:target,
    digest:"sha256:"+point.digest,event:"branch.configured",phase:"paused" as const};
}
