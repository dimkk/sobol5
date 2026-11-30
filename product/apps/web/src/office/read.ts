import {checked,type Call,type Scope,type Snapshot} from "./model";
import type {SobolInput,SobolOutput} from "@t3tools/contracts/sobol-office";
export type Capabilities=Extract<SobolOutput<"capabilities.get">,{data:unknown}>["data"];
export type Branch=Extract<SobolOutput<"branches.list">,{data:unknown}>["data"]["items"][number];
export type Page={snapshot:Snapshot;capabilities:Capabilities;branches:readonly Branch[];more:boolean;limit:number};
export async function loadPage(call:Call,scope:Scope,cut:number|undefined,limit:number,previous:Page|null,active:()=>boolean):Promise<Page>{
  const point:SobolInput<"organization.get">["readPoint"]=cut===undefined?{mode:"live"}:{mode:"at",branchId:scope.branchId,commitSeq:cut};
  const input={scope,readPoint:point,args:{includeInactive:true},page:{limit:Math.min(limit,200)}};
  const [head,capabilities]=await Promise.all([call("organization.get",input),call("capabilities.get",{scope,args:{},readPoint:{mode:"live"}})]);
  const snap=checked(head),cap=checked(capabilities).data;
  if(!active())throw Error("Scope changed");
  if(previous && previous.snapshot.readPoint.commitSeq===snap.readPoint.commitSeq &&
    previous.capabilities.serverEpoch===cap.serverEpoch && previous.capabilities.bindingEpoch===cap.bindingEpoch &&
    previous.capabilities.grantEpoch===cap.grantEpoch && previous.capabilities.policyRevision===cap.policyRevision && JSON.stringify(previous.capabilities.availableOperations)===JSON.stringify(cap.availableOperations) &&
    limit===previous.limit)return previous;
  const fixed={mode:"at" as const,branchId:scope.branchId,commitSeq:snap.readPoint.commitSeq};
  const entities=[...snap.data.entities];
  let page=snap.page;
  const seen=new Set<string>();
  while(page.hasMore && page.nextCursor && entities.length<limit){
    if(!active())throw Error("Scope changed");
    if(seen.has(page.nextCursor))throw Error("Сервер повторил курсор");
    seen.add(page.nextCursor);
    const next=checked(await call("organization.get",{...input,readPoint:fixed,page:{limit:Math.min(200,limit-entities.length),cursor:page.nextCursor}}));
    if(next.readPoint.commitSeq!==fixed.commitSeq || next.readPoint.branchId!==fixed.branchId)throw Error("Сменился срез");
    entities.push(...next.data.entities);page=next.page;
  }
  const branches = cap.availableOperations.includes("branches.list") ? checked(await call("branches.list",{scope,args:{},readPoint:fixed,page:{limit:200}})).data.items : [];
  return {snapshot:{...snap,data:{...snap.data,entities}},capabilities:cap,branches,more:page.hasMore,limit};
}
