import type { SobolOutput } from "@t3tools/contracts/sobol-office";
import { checked, type Call, type Scope } from "./model";

type WorkList = Extract<SobolOutput<"workOrders.list">,{data:unknown}>;
type Work = WorkList["data"]["items"][number];
type Source = { scope: Scope; readPoint: { mode: "at"; branchId: string; commitSeq: number } };
type Decision = Extract<SobolOutput<"acceptance.get">,{data:unknown}>["data"]["decision"];

function sameCut(source: Source, read: {branchId:string;commitSeq:number}) {
  if(read.branchId!==source.scope.branchId || read.commitSeq!==source.readPoint.commitSeq)
    throw Error("Сменился срез источника. Повторите сравнение.");
}

export async function acceptedOrders(call:Call,source:Source) {
  const orders:Work[]=[];
  const seen=new Set<string>();
  let cursor:string|null=null;
  for(;;) {
    const page:WorkList=checked(await call("workOrders.list",{...source,args:{},page:{limit:200,cursor}}));
    sameCut(source,page.readPoint);
    for(const o of page.data.items) {
      if(o.acceptanceState==="independently_accepted" && o.resultRefs.length) orders.push(o);
    }
    if(!page.page.hasMore)return orders;
    cursor=page.page.nextCursor;
    if(!cursor||seen.has(cursor))throw Error("Не удалось продолжить список поручений.");
    seen.add(cursor);
  }
}

export function accepts(d:Decision,order:Work,ref:Work["resultRefs"][number]) {
  const c=order.criteriaRef;
  return !!c && d.producerWorkOrderId===order.id && d.decision==="accepted" &&
    d.mode==="independent" && d.independence==="verified" && d.validForReadPoint &&
    d.artifactRef.id===ref.id && d.artifactRef.digest===ref.digest &&
    d.criteriaRef.id===c.id && d.criteriaRef.digest===c.digest && d.criteriaRef.revision===c.revision;
}

// Order history retains every version. Offer only independently verified bytes
// in the transfer picker, checking each candidate at the selected source cut.
export async function acceptedFiles(call:Call,source:Source,order:Work,active:()=>boolean) {
  const out:{ref:Work["resultRefs"][number];name:string}[]=[];
  for(const ref of order.resultRefs) {
    if(!active())break;
    const metadata=checked(await call("artifact.get",{...source,args:{artifactRef:ref}}));
    sameCut(source,metadata.readPoint);
    const file=metadata.data.artifact;
    if(file.id!==ref.id||file.digest!==ref.digest||file.producerWorkOrderId!==order.id||file.availability!=="available")continue;
    const decisions:Decision[]=[];
    for(const acceptanceId of file.acceptanceIds) {
      if(!active())break;
      const verified=checked(await call("acceptance.get",{...source,args:{acceptanceId}}));
      sameCut(source,verified.readPoint);
      const d=verified.data.decision;
      if(d.id===acceptanceId && d.validForReadPoint && d.artifactRef.id===ref.id && d.artifactRef.digest===ref.digest)
        decisions.push(d);
    }
    const byTime=(d:Decision)=>Date.parse(d.recordedAt??"");
    const [last,prior]=decisions.sort((a,b)=>byTime(b)-byTime(a));
    if(last && decisions.every(d=>Number.isFinite(byTime(d))) && (!prior||byTime(last)>byTime(prior)) &&
       accepts(last,order,ref))out.push({ref,name:file.name});
  }
  return out;
}
