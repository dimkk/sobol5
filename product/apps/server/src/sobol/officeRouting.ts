import type { ServerProvider } from "@t3tools/contracts";
import { installedHermesProfiles, hermesToolNames } from "@t3tools/provider-acp-registry/server";
import { ownerProfiles } from "./officeOwnerView.ts";
import { officeForecastPolicy, forecastForOffice } from "./officePacerUsage.ts";
import { qualifiedOfficeProfiles } from "./officeQualification.ts";
import { rows, type Program } from "./officeAuthority.ts";
import { type Graph } from "./orgTime.ts";

export function localHarness() {
  const tools=hermesToolNames(true);
  return new Map([...installedHermesProfiles()].map(([id,p])=>[id,{...p,tools}] as const));
}

// Resolve recommendations in the writer transaction. The caller still enforces
// catalog access, active fences and physical admission. No installation-wide
// default can override an explicit appointment or a signed repair obligation.
export function* preferredRoutes(g:Graph, providers:readonly ServerProvider[],nowMs:number):Program<Map<string,string|null>> {
  const decisions=new Map<string,string|null>();
  const profiles=ownerProfiles(providers,localHarness());
  if(!profiles.length)return decisions;
  const exams=yield* qualifiedOfficeProfiles(g,profiles,nowMs);
  if(!exams.some(e=>e.status!=="NOT_RUN"))return decisions;
  const [cut]=yield* rows("SELECT MAX(seq) AS seq FROM sobol_control_commits");
  const policy=yield* officeForecastPolicy(g,profiles,exams,providers,nowMs);
  const {goals}=yield* forecastForOffice(g,Number(cut?.seq??0),policy);
  for(const goal of goals){
    if(!goal.alternatives.length || goal.decision==="complete")continue;
    const candidate=goal.alternatives.find(a=>a.routeId===goal.routeId && a.reason===null);
    decisions.set(goal.id,candidate?.modelId??null);
  }
  return decisions;
}
