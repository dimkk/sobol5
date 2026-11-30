import { permittedModelIds, requireFreshPausedFork, type ModelCatalog } from "./officeModels.ts";
import {createHmac,randomBytes,randomUUID,timingSafeEqual} from "node:crypto";
import {sobolOperations,sobolOperation,type SobolOperation} from "@t3tools/contracts/sobol-office";
import {historicalOrgGraph,instanceId,officeEntityModel,type Graph,type OrgRow} from "./orgTime.ts";
import {authorize,contains,fail,hash,keyOf,OfficeFault,rows,type Actor,type Program,type Scope} from "./officeAuthority.ts";

export const available=new Set<SobolOperation>(["organization.create","workOrder.create","scope.pause","branch.configure",
  "organization.get","entity.get","operation.get","workOrders.list","branches.list","capabilities.get","events.read"]);
const epoch=randomUUID(), secret=randomBytes(32);
type Point={mode:"live"}|{mode:"at";branchId:string;commitSeq:number}|{mode:"time";branchId:string;recordedAt:string};
export type ReadInput={scope:Scope;readPoint:Point;page?:{cursor?:string;limit?:number};args:Record<string,unknown>};
type Entity=Graph["nodes"] extends Map<string,infer T>?T:never;

function encode(key:string,index:number,seq:number){
  const data=Buffer.from(JSON.stringify([key,index,seq,Date.now()+300000])).toString("base64url");
  return data+"."+createHmac("sha256",secret).update(data).digest("base64url");
}
function decode(token:string,key:string):{index:number;seq:number}{
  const [data,mac,...extra]=token.split(".");
  if(!data||!mac||extra.length) return fail("CURSOR_EXPIRED","Request a new first page.");
  const expected=createHmac("sha256",secret).update(data).digest("base64url");
  if(mac.length!==expected.length||!timingSafeEqual(Buffer.from(mac,"ascii"),Buffer.from(expected)))
    return fail("CURSOR_EXPIRED","Request a new first page.");
  const [context,index,seq,expires]=JSON.parse(Buffer.from(data,"base64url").toString("utf8"));
  if(context!==key||Date.now()>expires)return fail("CURSOR_EXPIRED","Request a new first page.");
  return {index,seq};
}
function makePage<T>(all:T[],index:number,limit:number,key:string,cut:number){
  const items=all.slice(index,index+limit);
  while(items.length&&Buffer.byteLength(JSON.stringify(items))>28000)items.pop();
  if(!items.length&&index<all.length)fail("PAYLOAD_TOO_LARGE","One item exceeds the public page budget.");
  const end=index+items.length,hasMore=end<all.length;
  return {items,page:{returned:items.length,hasMore,nextCursor:hasMore?encode(key,end,cut):null}};
}
function authored(e:Entity){
  if(!e.text?.startsWith('{"officeV1":'))return undefined;
  try{return JSON.parse(e.text).officeV1;}catch{return undefined;}
}
function entitySummary(g:Graph,e:Entity,visible:Set<string>){
  const f=authored(e);
  const paused=[...g.fences.values()].some(s=>s.scope==="self"?s.root===e.key:contains(g,s.root,e.key));
  return {id:instanceId(g.namespace,e.key),originId:e.origin,kind:e.kind,
    parentId:e.parent&&visible.has(e.parent)?instanceId(g.namespace,e.parent):null,role:f?.role??null,
    title:f?.title??Array.from(e.text||e.key).slice(0,160).join(""),executionState:paused?"paused":"unknown",
    stateEvidenceRef:null,modelId:officeEntityModel(g,e.key)??null,runtimeId:null,nativeSessionId:null,activeWorkOrderId:null};
}
function orderSummary(g:Graph,e:Entity,visible:Set<string>){
  const f=authored(e);
  if(!f?.criteriaRef) return null;
  const item=entitySummary(g,e,visible);
  return {id:item.id,originId:item.originId,title:item.title,assigneeId:f.assigneeId??null,
    parentWorkOrderId:f.parentWorkOrderId??null,status:item.executionState,priority:f.priority,criteriaRef:f.criteriaRef,
    planRef:null,resultRefs:[],acceptanceState:"none"};
}
export function* officeRead(actor:Actor,op:SobolOperation,req:ReadInput,branch:OrgRow,live:Graph,policy:number,catalog:ModelCatalog=new Map()):Program<unknown>{
  const {scope,readPoint,args}=req;
  if(readPoint.mode!=="live"&&readPoint.branchId!==scope.branchId)fail("READ_POINT_MISMATCH","Read point belongs to another branch.");
  const ctx=hash([epoch,actor.principal,actor.epoch,policy,op,scope,readPoint,args,req.page?.limit??50]);
  const cursor=req.page?.cursor?decode(req.page.cursor,ctx):null;
  const [range]=yield* rows("SELECT MIN(seq) AS low,MAX(seq) AS high FROM sobol_control_commits WHERE branch=?",scope.branchId);
  const [global]=yield* rows("SELECT MAX(seq) AS high FROM sobol_control_commits");
  const head=Number(global?.high??0), first=Number(range?.low??0);
  const seq=cursor?.seq??(readPoint.mode==="at"?readPoint.commitSeq:head);
  if(seq>head||seq<first)fail("HISTORY_UNAVAILABLE","Position is outside retained history.");
  const [point]=readPoint.mode==="time"&&!cursor
    ?yield* rows("SELECT * FROM sobol_control_commits WHERE branch=? AND julianday(recorded)<=julianday(?) ORDER BY seq DESC LIMIT 1",scope.branchId,readPoint.recordedAt)
    :yield* rows("SELECT * FROM sobol_control_commits WHERE branch=? AND seq<=? ORDER BY seq DESC LIMIT 1",scope.branchId,seq);
  if(!point)fail("HISTORY_TIME_UNAVAILABLE","There is no observed state at that time.");
  if(readPoint.mode==="live"&&!cursor&&live.at!==point.rev)fail("RESNAPSHOT_REQUIRED","Native state advanced outside retained control positions.");
  const g=point.rev===live.at?live:yield* historicalOrgGraph(scope.branchId,Number(point.rev));
  yield* authorize(actor,branch,scope,sobolOperation(op)!.neededPermission,g);
  const root=keyOf(g,scope.rootId);
  const selected=[...g.nodes.values()].filter(e=>scope.extent==="self"?root===e.key:contains(g,root,e.key))
    .sort((a,b)=>a.key<b.key?-1:a.key>b.key?1:0);
  const visible=new Set(selected.map(e=>e.key));
  const cut=readPoint.mode==="time"&&!cursor?Number(point.seq):seq;
  const pos={branchId:scope.branchId,commitSeq:cut,branchRevision:g.at};
  const coverage={stateCoverage:"complete",nativeCoverage:"unavailable",history:{available:true,firstCommitSeq:first,
    lastCommitSeq:head,timeMapping:"complete",ordinalOnlyThroughCommitSeq:null},gaps:[{layer:"runtime",
    reason:"Runtime metrics are unavailable at this cut.",sinceCommitSeq:null,untilCommitSeq:null}]};
  const paginate=<T>(all:T[])=>makePage(all,cursor?.index??0,req.page?.limit??50,ctx,cut);
  const reply=(data:unknown)=>({readPoint:pos,coverage,data});
  if(op==="organization.get"){
    const entities=selected.filter(e=>args.includeInactive!==false||!authored(e)?.inactive).map(e=>entitySummary(g,e,visible));
    const page=paginate(entities), advisor=branch.advisor?String(branch.advisor):null;
    return {...reply({organizationId:scope.organizationId,advisorId:advisor&&visible.has(advisor)?instanceId(g.namespace,advisor):null,
      entities:page.items,summary:{active:0,blocked:0,inactive:entities.filter(e=>e.executionState==="paused").length,
      unavailable:entities.filter(e=>e.executionState==="unknown").length}}),page:page.page};
  }
  if(op==="entity.get"){
    const e=selected.find(n=>instanceId(g.namespace,n.key)===args.entityId);
    if(!e)fail("NOT_FOUND","Entity is unavailable.");
    return reply({entity:entitySummary(g,e,visible),workOrder:e.kind==="order"?orderSummary(g,e,visible):null,
      metrics:{spent:null,reserved:null,tokens:null,elapsedMs:null,coverage:"unavailable",measuredThroughCommitSeq:cut},
      links:[],checkpointRefs:[]});
  }
  if(op==="workOrders.list"){
    const orders=selected.filter(e=>e.kind==="order").map(e=>orderSummary(g,e,visible));
    if(orders.some(o=>o===null))fail("HISTORY_UNAVAILABLE","An order has no retained versioned criteria.");
    const p=paginate(orders.filter(o=>o&&(args.assigneeId===undefined||o.assigneeId===args.assigneeId)
      &&(args.parentWorkOrderId===undefined||o.parentWorkOrderId===args.parentWorkOrderId)
      &&(!Array.isArray(args.statuses)||args.statuses.includes(o.status))));
    return {...reply({items:p.items}),page:p.page};
  }
  if(op==="operation.get"){
    const byId=typeof args.operationId==="string";
    const [r]=yield* rows("SELECT receipt,subject FROM sobol_control_commits WHERE principal=? AND branch=? AND seq<=? AND "+
      (byId?"operation_id=?":"request=?"),actor.principal,scope.branchId,cut,String(byId?args.operationId:args.requestId));
    if(!r?.receipt||(root!==null&&!visible.has(String(r.subject))))fail("NOT_FOUND","Receipt is unavailable.");
    return reply({receipt:JSON.parse(String(r.receipt))});
  }
  if(op==="branches.list"){
    const p=paginate(args.parentBranchId!=null?[]:[{id:scope.branchId,name:branch.name,organizationId:scope.organizationId,
      parentBranchId:null,sourceCheckpoint:null,sourceReadPoint:null,continuation:null,
      executionState:[...g.fences.values()].some(f=>f.root===null)?"paused":"unavailable",
      activationGeneration:Number(point.generation),policyRevision:readPoint.mode==="live"?policy:Number(point.policy)}]);
    return {...reply({items:p.items}),page:p.page};
  }
  if(op==="capabilities.get"){
    const ops=[];
    const disabled=[];
    for(const spec of sobolOperations){
      if(!available.has(spec.operation)||(spec.operation==="organization.create"&&!actor.owner))continue;
      try{
        yield* authorize(actor,branch,scope,spec.neededPermission,live);
        if(spec.operation==="branch.configure"){
          if(scope.rootId!==null || scope.extent!=="subtree")continue;
          try {yield* requireFreshPausedFork(live);}
          catch(error){if(!(error instanceof OfficeFault))throw error;disabled.push({operation:spec.operation,reason:error.message});continue;}
        }
        ops.push(spec.operation);
      }
      catch(e){if(!(e instanceof OfficeFault && e.code==="FORBIDDEN")) throw e;}
    }
    return reply({schemaVersion:"sobol.office-mcp.v1",availableOperations:ops,disabledOperations:disabled,
      allowedModelIds:yield* permittedModelIds(actor,branch,scope,live,catalog),nativeFork:"unavailable",serverEpoch:epoch,bindingEpoch:actor.epoch,grantEpoch:policy,policyRevision:policy,responseBudgetBytes:65536});
  }
  if(op==="events.read"){
    const commits=yield* rows("SELECT * FROM sobol_control_commits WHERE branch=? AND seq>? AND seq<=? ORDER BY seq",scope.branchId,Number(args.afterCommitSeq??0),cut);
    const events=commits.filter(r=>(root===null||visible.has(String(r.subject)))&&
      (args.subjectId===undefined||(r.subject&&args.subjectId===instanceId(g.namespace,String(r.subject))))&&
      (!Array.isArray(args.types)||args.types.includes(r.event_type))&&(actor.owner||r.principal===actor.principal))
      .map(r=>{
        const receipt=JSON.parse(String(r.receipt));
        return {id:r.operation_id,commitSeq:Number(r.seq),branchId:scope.branchId,branchRevision:Number(r.rev),
          transactionId:r.operation_id,transactionIndex:0,transactionCount:1,type:r.event_type,
          subjectId:r.subject?instanceId(g.namespace,String(r.subject)):null,recordedAt:r.recorded,sourceOccurredAt:null,
          causationRequestId:r.request,observation:"domain",changedRefs:receipt.resultRef?[receipt.resultRef]:[],payloadRef:null,audit:receipt.audit};
      });
    const p=paginate(events);
    return {...reply({events:p.items,headCommitSeq:cut,deliveredThroughCommitSeq:p.page.hasMore?p.items.at(-1)!.commitSeq:cut}),page:p.page};
  }
  return fail("UNSUPPORTED_CAPABILITY","No qualified handler for this operation.");
}
