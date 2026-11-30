import {budgetGroups} from "./officeBudget.ts";
import {attentionItems} from "./officeAttention.ts";
import {acceptanceView,artifactView,orderEvidence,criteriaVersion} from "./officeAcceptance.ts";
import type {SobolInput} from "@t3tools/contracts/sobol-office";
import {editOperations,metadata} from "./officeEdits.ts";
import { permittedModelIds, requireFreshPausedFork, type ModelCatalog } from "./officeModels.ts";
import {compareOffice} from "./officeCompare.ts";
import type {SobolInput} from "@t3tools/contracts/sobol-office";
import {createHmac,randomBytes,randomUUID,timingSafeEqual} from "node:crypto";
import {sobolOperations,sobolOperation,type SobolOperation} from "@t3tools/contracts/sobol-office";
import {visibleBranches,visiblePoints} from "./officeBranches.ts";
import {historicalOrgGraph,instanceId,officeEntityModel,type Graph,type OrgRow} from "./orgTime.ts";
import {authorize,contains,fail,hash,keyOf,OfficeFault,rows,type Actor,type Program,type Scope} from "./officeAuthority.ts";

export const available=new Set<SobolOperation>([
  ...editOperations, "budget.allocate", "budget.adjust", "resources.get", "plan.get", "dependencies.list",
  "organization.create", "workOrder.create", "scope.pause", "organization.get", "entity.get", "operation.get",
  "workOrders.list", "branches.list", "compare", "checkpoints.list", "checkpoint.create", "branch.fork",
  "branch.configure", "capabilities.get", "events.read", "attention.list", "decision.record",
  "workOrder.delegate", "acceptance.request", "acceptance.record", "acceptance.get", "artifact.get",
  "result.transfer", "state.export", "state.restore"
]);
export const officeServerEpoch=randomUUID();
const epoch=officeServerEpoch, secret=randomBytes(32);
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
    title:f?.title??Array.from(e.text||e.key).slice(0,160).join(""),executionState:f?.inactive?"idle":paused?"paused":"unknown",
    stateEvidenceRef:null,modelId:officeEntityModel(g,e.key)??null,runtimeId:null,nativeSessionId:null,activeWorkOrderId:null};
}
function* orderSummary(g:Graph,e:Entity,visible:Set<string>,scope:Scope){
  const f=authored(e)??{};
  const item=entitySummary(g,e,visible);
  const assigned=e.links.find(l=>l.rel==="assigned"&&!l.external&&visible.has(l.to));
  const parentKey=e.links.find(l=>l.rel==="parent-order"&&!l.external)?.to??e.parent;
  const parent=parentKey&&visible.has(parentKey)?g.nodes.get(parentKey):null;
  const criterion=[...g.nodes.values()].find(c=>c.kind==="criteria" && f.criteriaRef && authored(c)?.criteriaRef?.id===f.criteriaRef.id
    && authored(c)?.criteriaRef?.digest===f.criteriaRef.digest && authored(c)?.criteriaRef?.revision===f.criteriaRef.revision);
  const pinned=[...g.nodes.values()].filter(c=>c.kind==="criteria"&&c.parent===e.key&&visible.has(c.key)&&c.refs.some(r=>r.kind==="criteria"));
  const criteriaRef=criterion&&visible.has(criterion.key)?{...f.criteriaRef,id:instanceId(g.namespace,criterion.key)}:
    f.criteriaRef ?? (pinned.length===1?yield* criteriaVersion(g,pinned[0]!):null);
  if(!criteriaRef) return fail("HISTORY_UNAVAILABLE","Retained criteria version is unavailable.");
  const evidence=yield* orderEvidence(g,scope,e,visible);
  const plan=[...g.nodes.values()].find(n=>n.parent===e.key && n.kind==="plan" && visible.has(n.key) && authored(n)?.version);
  return {id:item.id,originId:item.originId,title:item.title,assigneeId:assigned?instanceId(g.namespace,assigned.to):null,
    parentWorkOrderId:parent?.kind==="order"?instanceId(g.namespace,parent.key):null,status:item.executionState,priority:f.priority??"normal",criteriaRef,
    planRef:plan?{id:instanceId(g.namespace,plan.key),digest:"sha256:"+hash(plan)}:null,...evidence};
}
export function* officeRead(actor:Actor,op:SobolOperation,req:ReadInput,branch:OrgRow,live:Graph,policy:number,catalog:ModelCatalog=new Map()):Program<unknown>{
  const {scope,readPoint,args}=req;
  if(readPoint.mode!=="live"&&readPoint.branchId!==scope.branchId)fail("READ_POINT_MISMATCH","Read point belongs to another branch.");
  const ctx=hash([epoch,actor.principal,actor.epoch,policy,op,scope,readPoint,args,req.page?.limit??50]);
  const cursor=req.page?.cursor?decode(req.page.cursor,ctx):null;
  const [range]=yield* rows("SELECT MIN(seq) AS low,MAX(seq) AS high FROM sobol_control_commit_scopes WHERE branch=?",scope.branchId);
  const [global]=yield* rows("SELECT MAX(seq) AS high FROM sobol_control_commits");
  const head=Number(global?.high??0), first=Number(range?.low??0);
  const seq=cursor?.seq??(readPoint.mode==="at"?readPoint.commitSeq:head);
  if(seq>head||seq<first)fail("HISTORY_UNAVAILABLE","Position is outside retained history.");
  const projection="SELECT s.seq,s.rev,s.generation,s.subject,c.principal,c.operation,c.operation_id,c.event_type,c.request,c.recorded,c.policy,c.receipt FROM sobol_control_commit_scopes s JOIN sobol_control_commits c ON c.seq=s.seq WHERE s.branch=?";
  const [point]=readPoint.mode==="time"&&!cursor
    ?yield* rows(projection+" AND julianday(c.recorded)<=julianday(?) ORDER BY s.seq DESC LIMIT 1",scope.branchId,readPoint.recordedAt)
    :yield* rows(projection+" AND s.seq<=? ORDER BY s.seq DESC LIMIT 1",scope.branchId,seq);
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
  const [unmapped]=yield* rows("SELECT MAX(seq) AS last FROM sobol_control_commits WHERE branch=? AND operation IN (\'native.observe\',\'legacy.observe\') AND seq<=?",scope.branchId,cut);
  const nativeGap=unmapped?.last!=null;
  const coverage={stateCoverage:"complete",nativeCoverage:"unavailable",history:{available:true,firstCommitSeq:first,
    lastCommitSeq:head,timeMapping:nativeGap?"partial":"complete",ordinalOnlyThroughCommitSeq:nativeGap?Number(unmapped!.last):null},gaps:[{layer:"runtime",
    reason:"Runtime metrics are unavailable at this cut.",sinceCommitSeq:null,untilCommitSeq:null},...(nativeGap?[{layer:"timestamps",reason:"Native writes retain revisions but have no original transaction timestamps; the position names a later coherent observation.",sinceCommitSeq:null,untilCommitSeq:Number(unmapped!.last)}]:[])]};
  const paginate=<T>(all:T[])=>makePage(all,cursor?.index??0,req.page?.limit??50,ctx,cut);
  const reply=(data:unknown)=>({readPoint:pos,coverage,data});
  if(op==="acceptance.get")return reply(yield* acceptanceView(g,scope,args as SobolInput<"acceptance.get">["args"]));
  if(op==="artifact.get")return reply(yield* artifactView(g,scope,args as SobolInput<"artifact.get">["args"],visible));
  if(op==="organization.get"){
    const entities=selected.filter(e=>args.includeInactive!==false||!authored(e)?.inactive).map(e=>entitySummary(g,e,visible));
    const page=paginate(entities), advisor=branch.advisor?String(branch.advisor):null;
    return {...reply({organizationId:scope.organizationId,advisorId:advisor&&visible.has(advisor)?instanceId(g.namespace,advisor):null,
      entities:page.items,summary:{active:0,blocked:0,inactive:entities.filter(e=>e.executionState==="paused"||e.executionState==="idle").length,
      unavailable:entities.filter(e=>e.executionState==="unknown").length}}),page:page.page};
  }
  if(op==="entity.get"){
    const e=selected.find(n=>instanceId(g.namespace,n.key)===args.entityId);
    if(!e)fail("NOT_FOUND","Entity is unavailable.");
    return reply({entity:entitySummary(g,e,visible),workOrder:e.kind==="order"?yield* orderSummary(g,e,visible,scope):null,
      metrics:{spent:null,reserved:null,tokens:null,elapsedMs:null,coverage:"unavailable",measuredThroughCommitSeq:cut},
      links:[],checkpointRefs:[]});
  }
  if(op==="attention.list"){
    const result=paginate(attentionItems(g,visible,args as SobolInput<"attention.list">["args"]));
    return {...reply({items:result.items}),page:result.page};
  }
  if(op==="plan.get"){
    const order=selected.find(n=>n.kind==="order"&&instanceId(g.namespace,n.key)===args.workOrderId);
    if(!order)fail("NOT_FOUND","Work order is unavailable.");
    const plans=[...g.nodes.values()].filter(e=>e.parent===order.key && e.kind==="plan" && visible.has(e.key));
    const retained=plans.filter(e=>authored(e)?.version).sort((a,b)=>Number(metadata(b).version)-Number(metadata(a).version))[0];
    if(plans.some(e=>!authored(e)?.version))fail("HISTORY_UNAVAILABLE","The retained native plan has no matching step identity.");
    return reply({workOrderId:args.workOrderId,planRef:retained?{id:instanceId(g.namespace,retained.key),digest:"sha256:"+hash(retained)}:null,
      planVersion:retained?metadata(retained).version:null,steps:retained?metadata(retained).steps:[]});
  }
  if(op==="dependencies.list"){
    const relations=["depends_on","blocks","delegates_to","requires_review","communicates_with"];
    const edges=selected.flatMap(node=>{
      const fromId=instanceId(g.namespace,node.key);
      if(args.subjectId!==undefined&&fromId!==args.subjectId)return [];
      return node.links.filter(l=>relations.includes(l.rel)&&(!Array.isArray(args.relations)||args.relations.includes(l.rel))
        && (l.external? /^[a-f0-9]{32}$/.test(String(l.external)):visible.has(l.to))).map(l=>({
          id:"link:"+hash([node.origin,l]),fromId,toId:instanceId(typeof l.external==="string"?l.external:g.namespace,l.to),
          relation:l.rel,external:!!l.external,sourceBranchId:null,state:"unknown"}));
    });
    const p=paginate(edges);
    return {...reply({items:p.items}),page:p.page};
  }
  if(op==="resources.get"){
    const result=budgetGroups(g,scope,cut);
    if(args.groupBy!==undefined&&args.groupBy!=="organization")fail("UNSUPPORTED_CAPABILITY","The requested grouping has no measured roll-up.");
    const p=paginate(result.groups);
    return {...reply({total:result.total,groups:p.items}),page:p.page};
  }
  if(op==="workOrders.list"){
    const orders=[];
    for(const e of selected)if(e.kind==="order")orders.push(yield* orderSummary(g,e,visible,scope));
    const p=paginate(orders.filter(o=>o&&(args.assigneeId===undefined||o.assigneeId===args.assigneeId)
      &&(args.parentWorkOrderId===undefined||o.parentWorkOrderId===args.parentWorkOrderId)
      &&(!Array.isArray(args.statuses)||args.statuses.includes(o.status))));
    return {...reply({items:p.items}),page:p.page};
  }
  if(op==="operation.get"){
    const byId=typeof args.operationId==="string";
    const [r]=yield* rows(projection+" AND c.principal=? AND s.seq<=? AND "+
      (byId?"c.operation_id=?":"c.request=?"),scope.branchId,actor.principal,cut,String(byId?args.operationId:args.requestId));
    if(!r?.receipt||(root!==null&&!visible.has(String(r.subject))))fail("NOT_FOUND","Receipt is unavailable.");
    return reply({receipt:JSON.parse(String(r.receipt))});
  }
  if (op === "compare") {
    const comparison = yield* compareOffice(actor,scope,args as SobolInput<"compare">["args"]);
    const p=paginate(comparison.items);
    return {...reply({...comparison,items:p.items}),page:p.page};
  }
  if (op === "branches.list" || op === "checkpoints.list") {
    if (op === "checkpoints.list") {
      const page = paginate(yield* visiblePoints(scope,g,cut,args));
      return {...reply({items:page.items}),page:page.page};
    }
    const page = paginate(yield* visibleBranches(actor,scope,branch,cut,args.parentBranchId,
      readPoint.mode==="live" ? policy : null));
    return {...reply({items:page.items}),page:page.page};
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
    // Page positions are fully consumed commits, not offsets into an array
    // rebuilt from an ever-growing journal. One projection per (seq,branch).
    const after=Math.max(Number(args.afterCommitSeq??0),cursor?.index??0);
    if(after>cut)fail("READ_POINT_MISMATCH","Event cursor is newer than the requested cut.");
    const batch=yield* rows(projection+" AND s.seq>? AND s.seq<=? ORDER BY s.seq LIMIT 501",scope.branchId,after,cut);
    const limit=req.page?.limit??50,events=[];
    let through=after,encodedBytes=0,hasMore=false;
    for(const r of batch){
      if(events.length>=limit || (Number(r.seq)===Number(batch[500]?.seq))) {hasMore=true;break;}
      const native=r.principal==="native-writer";
      if((root===null||visible.has(String(r.subject))||native) &&
          (args.subjectId===undefined||(r.subject&&args.subjectId===instanceId(g.namespace,String(r.subject)))) &&
          (!Array.isArray(args.types)||args.types.includes(r.event_type)) && (actor.owner||r.principal===actor.principal||native)){
        const receipt=r.receipt?JSON.parse(String(r.receipt)):null,legacy=r.operation==="legacy.observe";
        const event={id:r.operation_id,commitSeq:Number(r.seq),branchId:scope.branchId,branchRevision:Number(r.rev),
          transactionId:r.operation_id,transactionIndex:0,transactionCount:1,type:r.event_type,
          subjectId:r.subject?instanceId(g.namespace,String(r.subject)):null,recordedAt:legacy?null:r.recorded,sourceOccurredAt:null,
          causationRequestId:receipt?r.request:null,observation:receipt?"domain":legacy?"legacy_import":"native",
          changedRefs:receipt?.resultRef?[receipt.resultRef]:[],payloadRef:null,
          audit:receipt?.audit??{actorRef:null,channel:legacy?"legacy_unknown":"native",causationRequestId:null,
            operation:null,expected:null,actual:null,recordedAt:legacy?null:r.recorded}};
        const bytes=Buffer.byteLength(JSON.stringify(event));
        if(bytes>28000)fail("RESNAPSHOT_REQUIRED","One atomic group exceeds the frame budget.");
        if(encodedBytes+bytes>28000){hasMore=true;break;}
        encodedBytes+=bytes;events.push(event);
      }
      through=Number(r.seq);
    }
    if(!hasMore)through=cut;
    return {...reply({events,headCommitSeq:cut,deliveredThroughCommitSeq:through}),
      page:{returned:events.length,hasMore,nextCursor:hasMore?encode(ctx,through,cut):null}};
  }
  return fail("UNSUPPORTED_CAPABILITY","No qualified handler for this operation.");
}

export function streamCursor(actor:Actor,scope:Scope,policy:number,through:number) {
  return encode(hash([epoch,actor.principal,actor.epoch,policy,scope,"observe"]),through,through);
}
export function resumeCursor(token:string,actor:Actor,scope:Scope,policy:number){
  return decode(token,hash([epoch,actor.principal,actor.epoch,policy,scope,"observe"])).seq;
}
