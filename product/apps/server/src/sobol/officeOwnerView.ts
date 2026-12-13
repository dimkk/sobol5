import { localDelegations } from "./officeOwnerRevocation.ts";
import { advisorExamEligible } from "./officeAdvisorExam.ts";
import { methodChoices } from "./officeMethods.ts";
import type { Trial } from "./officeQualification.ts";
import { localAllowances } from "./officeOwnerAllowance.ts";
import { goalBriefs, inputReadback } from "./officeGoalInput.ts";
import { automaticProfileView } from "./officeProfile.ts";
import type { ServerProvider } from "@t3tools/contracts";
import { sobolTools, parseSobolInput, type OwnerDirectory, type OwnerOverview, type OwnerProfile } from "@t3tools/contracts/sobol-office";
import { isRecord } from "./intent.ts";
import { isHermesInstance, nativeSelectionCatalog, openCodeProductTree, openCodeManagedTools } from "./nativeModelSelection.ts";
import { authorize, fail, hash, identify, rows, type Program } from "./officeAuthority.ts";
import { officeAccounts, openOfficeBudget, validAmount } from "./officeBudget.ts";
import { hostFenceReason } from "./officeHostGuard.ts";
import { publishNative } from "./officeNativeHistory.ts";
import { orderObservationsAt } from "./officeOrderHistory.ts";
import { forecastForOffice, officeForecastPolicy } from "./officePacerUsage.ts";
import { qualifiedOfficeProfiles } from "./officeQualification.ts";
import { historicalOrgGraph, instanceId } from "./orgTime.ts";
import { feedbackMode, officeSignals } from "./officeFeedback.ts";

// A descriptive first definition has no credential, budget or execution grant.
// Signed definitions imported into the installation retain their own Git refs.
const advisor = Object.freeze({role:"advisor", version:1, purpose:"Coordinate goals and independent review",
  capabilities:[]});
const definition = {id:"sobol.role.advisor.v1",digest:"sha256:"+hash(advisor)};

function* installationOwner(sessionId:string) {
  const actor=yield* identify({channel:"office",sessionId});
  if(!actor.owner)fail("FORBIDDEN","Installation owner required.");
  return actor;
}

export function* ownerList(sessionId:string, raw:unknown):Program<OwnerDirectory> {
  if(!isRecord(raw)||Object.keys(raw).length)fail("INVALID_ARGUMENT","Invalid directory request.");
  const actor=yield* installationOwner(sessionId);
  const [authority]=yield* rows("SELECT policy FROM sobol_control_authority WHERE singleton=1");
  const branches=yield* rows(`SELECT b.org,b.branch,b.name FROM sobol_control_branches b
    WHERE b.creator=? ORDER BY b.name,b.branch`,actor.principal);
  return {policyRevision:Number(authority!.policy),advisorDefinitionRef:definition,
    branches:branches.map(b=>({organizationId:String(b.org),branchId:String(b.branch),name:String(b.name)}))};
}

export type InstalledHarness = {
  profileDigest:string; shimDigest:string; model:string; effort:string; tools:readonly string[];
};
export function ownerProfiles(providers:readonly ServerProvider[],installed?:ReadonlyMap<string,InstalledHarness>):OwnerProfile[] {
  const byId=new Map<string,ServerProvider>(providers.map(p=>[p.instanceId,p]));
  const result:OwnerProfile[]=[];
  for(const [modelId,sel] of nativeSelectionCatalog(providers)) {
    const driver=byId.get(sel.instanceId)?.driver;
    const hermes=installed?.get(sel.instanceId);
    const harness=driver==="opencode"&&!isHermesInstance(sel.instanceId)?"opencode":
      driver==="acpRegistry"&&hermes?"hermes":null;
    if(!harness || (harness==="hermes" && hermes?.model!==sel.model))continue;
    const effort=harness==="hermes"?hermes!.effort:"default";
    const contextDigest=harness==="hermes"
      ?hash({harness,modelId,effort,version:2,source:hermes!.profileDigest,shim:hermes!.shimDigest})
      :hash({harness,modelId,effort,version:2,source:openCodeProductTree});
    const toolsDigest=hash({schema:"sobol.office-mcp.v1",catalog:sobolTools,
      exposed:harness==="hermes"?hermes!.tools:openCodeManagedTools});
    result.push({...sel,harness,modelId,effort,qualification:{contextDigest,toolsDigest,immunity:feedbackMode()}});
  }
  return result.sort((a,b)=>a.modelId.localeCompare(b.modelId,"en")).slice(0,100);
}

export function* ownerOverview(sessionId:string,raw:unknown,providers:readonly ServerProvider[],
    nowMs:number,installed?:ReadonlyMap<string,InstalledHarness>,workspaceRoot?:string):Program<OwnerOverview> {
  const actor=yield* installationOwner(sessionId);
  if(!isRecord(raw)||Object.keys(raw).join()!=="scope")fail("INVALID_ARGUMENT","Expected one live scope.");
  const {scope}=parseSobolInput("organization.get",{scope:raw.scope,args:{},readPoint:{mode:"live"}});
  if(scope.rootId!==null||scope.extent!=="subtree")fail("SCOPE_MISMATCH","Select the entire organization.");
  const [branch]=yield* rows(`SELECT b.*,s.base,s.imported FROM sobol_control_branches b
    JOIN sobol_org_branches s ON s.branch=b.branch WHERE b.branch=? AND b.org=? AND b.creator=?`,
    scope.branchId,scope.organizationId,actor.principal);
  if(!branch)fail("FORBIDDEN","Scope unavailable.");
  yield* publishNative(scope.branchId);
  const g=yield* historicalOrgGraph(scope.branchId);
  yield* authorize(actor,branch,scope,"sobol:read",g);
  const [cut]=yield* rows("SELECT MAX(seq) AS seq FROM sobol_control_commits");
  const commitSeq=Number(cut?.seq??0);
  const wallets=officeAccounts(g);
  const accounts=wallets.map(a=>({id:instanceId(g.namespace,a.key),subjectId:instanceId(g.namespace,a.subject),
    revision:a.revision,spent:a.spent,reserved:a.reserved,limit:a.limit}));
  const canFund=!accounts.length && branch.base===null && branch.imported===null &&
    [...g.fences.values()].some(f=>f.root===null&&f.scope==="subtree") && !(yield* hostFenceReason(g.branch));
  const profiles=ownerProfiles(providers,installed);
  const passed:Trial[]=[];
  const exams=yield* qualifiedOfficeProfiles(g,profiles,nowMs,passed);
  const methods=methodChoices(g,passed,nowMs).map(x=>x.choice);
  const policy=yield* officeForecastPolicy(g,profiles,exams,providers,nowMs);
  const {goals,windows,reviews}=yield* forecastForOffice(g,commitSeq,policy);
  const observations=yield* orderObservationsAt(g.branch,commitSeq);
  const trace:OwnerOverview["trace"]=[];
  const bindings=observations.size ? yield* rows(`SELECT j.thread,j.run,j.attempt,j.order_key
    FROM sobol_control_native_orders j JOIN sobol_control_activations a ON a.id=j.activation
    WHERE a.branch=?`,g.branch):[];
  const byThread=new Map(bindings.map(job=>[job.thread,job]));
  for(const [key,observation] of observations) {
    const found=byThread.get(observation.thread);
    const job=found?.order_key===key?found:undefined;
    trace.push({workOrderId:instanceId(g.namespace,key),threadId:observation.thread,modelId:observation.modelId,
      runId:typeof job?.run==="string"?job.run:null,attemptId:typeof job?.attempt==="string"?job.attempt:null,
      status:observation.state,evidence:observation.evidence});
  }
  const signals=yield* officeSignals(g,commitSeq,trace,goals,undefined,reviews);
  const inputs=yield* inputReadback(g);
  const briefs=goalBriefs(g);
  const workspace=workspaceRoot?{workspaceRoot,projectReady:!!(yield* rows(
    "SELECT 1 FROM projection_projects WHERE workspace_root=? AND archived_at IS NULL AND deleted_at IS NULL LIMIT 1",
    workspaceRoot)).length}:{};
  return {branchId:g.branch,commitSeq,canFund,profiles,accounts,goals,windows,trace,signals,exams,methods,
    delegations:yield* localDelegations(g),
    briefs,inputs,advisorExamEligible:yield* advisorExamEligible(g,branch,briefs,wallets),allowances:yield* localAllowances(g),...workspace,...(yield* automaticProfileView(g,profiles))};
}

export function* firstFunding(sessionId:string,raw:unknown) {
  yield* installationOwner(sessionId);
  if(!isRecord(raw)||Object.keys(raw).sort().join()!=="amount,expected,requestId,scope,tariff" ||
      !isRecord(raw.scope)||raw.scope.rootId!==null||typeof raw.scope.branchId!=="string"||
      !validAmount(raw.amount)||!(Number(raw.amount.tokens)>0)||
      !(Number(raw.amount.wallTimeMs)>0)||!isRecord(raw.tariff)||
      Object.keys(raw.tariff).sort().join()!=="inputTokenMinorUnits,outputTokenMinorUnits"||

      typeof raw.requestId!=="string")
    fail("INVALID_ARGUMENT","A limited non-monetary opening envelope is required.");
  const {amount,tariff}=raw;
  // XTS is only a scenario counter. It cannot authorize a monetary opening
  // balance or change the local-only provider constraint on this wallet.
  if(amount.money===null){
    if(tariff.inputTokenMinorUnits!==0 || tariff.outputTokenMinorUnits!==0)
      fail("INVALID_ARGUMENT","Unpriced local limits require zero rates.");
  }else{
    const rates=[tariff.inputTokenMinorUnits,tariff.outputTokenMinorUnits];
    if(amount.money.currency!=="XTS" || amount.money.minorUnits<=0 ||
       !rates.every(v=>typeof v==="number" && Number.isSafeInteger(v) && v>0 &&
         Number.isSafeInteger(v*Number(amount.tokens))))
      fail("INVALID_ARGUMENT","Only a non-monetary local XTS estimate with two exact rates is allowed.");
  }
  const branch=raw.scope.branchId;
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  if(yield* hostFenceReason(branch))fail("BINDING_STALE","Inactive installation.");
  const [existing]=yield* rows("SELECT 1 FROM sobol_control_opening WHERE request=?",raw.requestId);
  if(!existing) {
    const g=yield* historicalOrgGraph(branch);
    if(![...g.fences.values()].some(f=>f.root===null&&f.scope==="subtree"))
      fail("BRANCH_NOT_PAUSED","Pause before funding.");
  }
  return yield* openOfficeBudget(sessionId,{...raw,op:"control.fund",
    authorizationRef:{id:"office."+raw.requestId,digest:"sha256:"+hash(raw)}});
}
