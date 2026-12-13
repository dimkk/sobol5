import type { ServerProvider } from "@t3tools/contracts";
import { installedHermesProfiles, hermesToolNames } from "@t3tools/provider-acp-registry/server";
import { ownerProfiles } from "./officeOwnerView.ts";
import { officeForecastPolicy, forecastForOffice } from "./officePacerUsage.ts";
import { qualifiedOfficeProfiles, type ProfileStatus } from "./officeQualification.ts";
import { automaticMember, type RouteBatch, type RouteChoice } from "./officeAutomatic.ts";
import type { PacerRoute } from "./officePacer.ts";
import { rows, type Program } from "./officeAuthority.ts";
import { instanceId, type Graph } from "./orgTime.ts";

export function localHarness() {
  const tools=hermesToolNames(true);
  return new Map([...installedHermesProfiles()].map(([id,p])=>[id,{...p,tools}] as const));
}

// Resolve recommendations in the writer transaction. The caller still enforces
// catalog access, active fences and physical admission. No installation-wide
// default can override an explicit appointment or a signed repair obligation.
export function* preferredRoutes(g:Graph, providers:readonly ServerProvider[],nowMs:number,batch:RouteBatch):Program<Map<string,RouteChoice>> {
  const decisions=new Map<string,RouteChoice>();
  const profiles=ownerProfiles(providers,localHarness());
  if(!profiles.length)return decisions;
  const exams=yield* qualifiedOfficeProfiles(g,profiles,nowMs);
  if(!exams.some(e=>e.status!=="NOT_RUN"))return decisions;
  const [cut]=yield* rows("SELECT MAX(seq) AS seq FROM sobol_control_commits");
  const policy=yield* officeForecastPolicy(g,profiles,exams,providers,nowMs);
  const {goals}=yield* forecastForOffice(g,Number(cut?.seq??0),policy,batch);
  const orders=new Map([...g.nodes.values()].filter(e=>e.kind==="order").map(e=>[instanceId(g.namespace,e.key),e.key]));
  for(const goal of goals){
    if(!goal.alternatives.length || goal.decision==="complete")continue;
    const candidate=goal.alternatives.find(a=>a.routeId===goal.routeId && a.reason===null);
    if(!candidate){decisions.set(goal.id,null);continue;}
    const memberId=automaticMember(g,orders.get(goal.id)!);
    if(!memberId){decisions.set(goal.id,candidate.modelId);continue;}
    const route=policy.routes?.find(r=>r.id===candidate.routeId);
    decisions.set(goal.id,automaticChoice(memberId,route,exams,nowMs));
  }
  return decisions;
}

export function automaticChoice(memberId:string,route:PacerRoute|undefined,
    exams:readonly ProfileStatus[],nowMs:number):RouteChoice {
  if(!route?.qualified || !route.permitted || !route.available || !route.estimate?.observedMoney ||
      route.id!==memberId+"/"+route.modelId)return null;
  const matches=exams.filter(e=>e.memberId===memberId && e.modelId===route.modelId);
  const exam=matches[0];
  if(matches.length!==1 || exam?.status!=="PASS" || !exam.examDigest || !exam.expiresAtMs ||
      exam.expiresAtMs<=nowMs)return null;
  return {modelId:route.modelId,memberId,examDigest:exam.examDigest,expiresAtMs:exam.expiresAtMs};
}
