import {createHash} from "node:crypto";
import type {SobolOutput} from "@t3tools/contracts/sobol-office";
import {fail,hash} from "./officeAuthority.ts";
import {canonicalPlan} from "./planFormat.ts";
import {instanceId,type Graph} from "./orgTime.ts";

type Entity=Graph["nodes"] extends Map<string,infer T>?T:never;
type Plan=Extract<SobolOutput<"plan.get">,{data:unknown}>["data"];
export function officePlanAt(graph:Graph,order:Entity):Plan {
  const workOrderId=instanceId(graph.namespace,order.key);
  const authored:{plan:Plan;nativeBasis?:{origin:string;digest:string};repairOrigin?:string}[]=[],captured:{origin:string;generation:number|null;plan:Plan}[]=[];
  for(const node of graph.nodes.values()){
    if(node.kind!=="plan"||node.parent!==order.key)continue;
    const id=instanceId(graph.namespace,node.key);
    let raw;
    try{raw=JSON.parse(node.text??"null");}catch{fail("HISTORY_UNAVAILABLE","A retained plan has no parseable version.");}
    if(raw?.officeV1){
      const value=raw.officeV1;
      if(!Number.isSafeInteger(value.version)||value.version<1||!Array.isArray(value.steps))fail("HISTORY_UNAVAILABLE","A retained draft is missing its step definitions.");
      authored.push({plan:{workOrderId,planRef:{id,digest:"sha256:"+hash(node)},planVersion:value.version,steps:value.steps},nativeBasis:value.nativeBasis,repairOrigin:value.repairDecisionOrigin});
      continue;
    }
    if(!raw||node.state!=="committed"||!node.key.startsWith("n.")||!node.origin||raw.orderOrigin!==order.origin||
       !Number.isSafeInteger(raw.revision)||raw.revision<1||!/^[a-f0-9]{64}$/.test(raw.sha256))fail("HISTORY_UNAVAILABLE","Native plan provenance is incomplete.");
    let canonical;
    try{canonical=canonicalPlan(raw.plan);}catch{fail("HISTORY_UNAVAILABLE","Retained native plan content is invalid.");}
    if(createHash("sha256").update(canonical).digest("hex")!==raw.sha256)fail("HISTORY_UNAVAILABLE","Native plan bytes do not match their immutable digest.");
    const origin=node.origin;
    const steps=(JSON.parse(canonical).steps as {text:string;verify:string}[]).map((step,i)=>({
      id:"step."+hash([origin,raw.sha256,i]),...step}));
    const generation=Number.isSafeInteger(raw.generation)&&raw.generation>=0?Number(raw.generation):null;
    captured.push({origin,generation,plan:{workOrderId,planRef:{id,digest:"sha256:"+raw.sha256},planVersion:raw.revision,steps}});
  }
  authored.sort((a,b)=>b.plan.planVersion!-a.plan.planVersion!);
  if(captured.length){
    if(captured.length>1&&captured.some(v=>v.generation===null))
      fail("HISTORY_UNAVAILABLE","These legacy native plans have no common retained generation watermark.");
    captured.sort((a,b)=>(b.generation??0)-(a.generation??0)||b.plan.planVersion!-a.plan.planVersion!);
    const [first,second]=captured;
    if(second&&first!.generation===second.generation&&first!.plan.planVersion===second.plan.planVersion)fail("HISTORY_UNAVAILABLE","Conflicting retained native plan versions.");
    const repair=authored.find(a=>a.nativeBasis?.origin===first!.origin&&a.nativeBasis.digest===first!.plan.planRef!.digest&&
      a.repairOrigin&&[...graph.nodes.values()].some(n=>n.kind==="decision"&&n.parent===order.key&&n.origin===a.repairOrigin));
    return repair?.plan??first!.plan;
  }
  return authored[0]?.plan??{workOrderId,planRef:null,planVersion:null,steps:[]};
}
