import {effectPermit} from "./officeEffectPermit.ts";
import {officePlanAt} from "./officePlans.ts";
import {orderObservationsAt,type OrderObservation} from "./officeOrderHistory.ts";
import {activationReceipt} from "./officeActivation.ts";
import {scopeResources} from "./officeResources.ts";
import {attentionItems} from "./officeAttention.ts";
import {acceptanceView,artifactView,orderEvidence,criteriaVersion} from "./officeAcceptance.ts";
import {editOperations} from "./officeEdits.ts";
import { permittedModelIds, requireFreshPausedFork, type ModelCatalog } from "./officeModels.ts";
import {compareOffice} from "./officeCompare.ts";
import {createHmac,randomBytes,randomUUID,timingSafeEqual} from "node:crypto";
import {sobolOperations,sobolOperation,type SobolOperation,type SobolInput,type SobolOutput} from "@t3tools/contracts/sobol-office";
import {visibleBranches,visiblePoints} from "./officeBranches.ts";
import {historicalOrgGraph,instanceId,officeEntityModel,pausedOrgMembers,type Graph,type OrgRow} from "./orgTime.ts";
import {authorize,snapshotAuthorizer,contains,fail,hash,keyOf,OfficeFault,rows,type Actor,type Program,type Scope,type OfficeCaller} from "./officeAuthority.ts";

export const available=new Set<SobolOperation>([
  ...editOperations, "budget.allocate", "budget.adjust", "resources.get", "plan.get", "dependencies.list",
  "organization.create", "workOrder.create", "scope.pause", "scope.resume", "organization.get", "entity.get", "operation.get",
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
function entitySummary(g:Graph,e:Entity,visible:Set<string>,observations:Map<string,OrderObservation>,pauses:ReadonlySet<string>){
  const own=observations.get(e.key);
  const active=e.kind==="matryoshka"?[...observations].filter(([key,o])=>visible.has(key) && o.state==="running"
    && g.nodes.get(key)?.links.some(l=>l.rel==="assigned" && !l.external && l.to===e.key)): [];
  const observed=own??(active.length===1?active[0]?.[1]:undefined);
  const f=authored(e);
  const paused=pauses.has(e.key);
  // Deactivation retains the worker and fences its subtree. The explicit idle
  // identity remains visible even when the entire branch is also paused.
  const inactiveWorker=paused && e.kind==="matryoshka" && f?.inactive===true;
  const executionState=paused
    ? inactiveWorker ? "idle" : "paused"
    : observed?.state??(f?.inactive?"idle":"unknown");
  return {id:instanceId(g.namespace,e.key),originId:e.origin,kind:e.kind,
    parentId:e.parent&&visible.has(e.parent)?instanceId(g.namespace,e.parent):null,role:e.kind==="matryoshka"&&["advisor","guardian","worker"].includes(f?.role)?f.role:null,
    title:f?.title??e.kind,executionState,
    stateEvidenceRef:observed?.evidence??null,modelId:observed?.modelId??officeEntityModel(g,e.key)??null,
    runtimeId:observed?.thread??null,nativeSessionId:observed?.nativeSession??null,
    activeWorkOrderId:observed?.state==="running"&&!paused?instanceId(g.namespace,own?e.key:active[0]![0]):null};
}
function* orderSummary(g:Graph,e:Entity,visible:Set<string>,scope:Scope,observations:Map<string,OrderObservation>,pauses:ReadonlySet<string>,cut:number){
  const f=authored(e)??{};
  const item=entitySummary(g,e,visible,observations,pauses);
  const assigned=e.links.find(l=>l.rel==="assigned"&&!l.external&&visible.has(l.to));
  const parentKey=e.links.find(l=>l.rel==="parent-order"&&!l.external)?.to??e.parent;
  const parent=parentKey&&visible.has(parentKey)?g.nodes.get(parentKey):null;
  const criterion=[...g.nodes.values()].find(c=>c.kind==="criteria" && f.criteriaRef && authored(c)?.criteriaRef?.id===f.criteriaRef.id
    && authored(c)?.criteriaRef?.digest===f.criteriaRef.digest && authored(c)?.criteriaRef?.revision===f.criteriaRef.revision);
  const pinned=[...g.nodes.values()].filter(c=>c.kind==="criteria"&&c.parent===e.key&&visible.has(c.key)&&c.refs.some(r=>r.kind==="criteria"));
  const criteriaRef=criterion?{...f.criteriaRef,id:instanceId(g.namespace,criterion.key)}:
    f.criteriaRef ?? (pinned.length===1?yield* criteriaVersion(g,pinned[0]!):null);
  if(!criteriaRef) return fail("HISTORY_UNAVAILABLE","Retained criteria version is unavailable.");
  const evidence=yield* orderEvidence(g,scope,e,visible,cut);
  let planRef=null;
  try{planRef=officePlanAt(g,e).planRef;}catch(err){if(!(err instanceof OfficeFault&&err.code==="HISTORY_UNAVAILABLE"))throw err;}
  return {id:item.id,originId:item.originId,title:item.title,assigneeId:assigned?instanceId(g.namespace,assigned.to):null,
    parentWorkOrderId:parent?.kind==="order"?instanceId(g.namespace,parent.key):null,status:item.executionState,priority:f.priority??"normal",criteriaRef,
    planRef,...evidence};
}
export function* officeRead(actor:Actor,op:SobolOperation,req:ReadInput,branch:OrgRow,live:Graph,policy:number,catalog:ModelCatalog=new Map(),delivery?:OfficeCaller):Program<unknown>{
  const {scope,readPoint,args}=req;
  if(readPoint.mode!=="live"&&readPoint.branchId!==scope.branchId)fail("READ_POINT_MISMATCH","Read point belongs to another branch.");
  const ctx=hash([epoch,actor.principal,actor.epoch,policy,op,scope,readPoint,args,req.page?.limit??50]);
  const cursor=req.page?.cursor?decode(req.page.cursor,ctx):null;
  const [range]=yield* rows("SELECT MIN(seq) AS low FROM sobol_control_commit_scopes WHERE branch=?",scope.branchId);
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
  const permission=sobolOperation(op)!.neededPermission;
  if(!(delivery && op==="operation.get" && (yield* effectPermit(actor,delivery,branch,g,op,req,permission))))
    yield* authorize(actor,branch,scope,permission,g);
  const root=keyOf(g,scope.rootId);
  const selected=[...g.nodes.values()].filter(e=>scope.extent==="self"?root===e.key:contains(g,root,e.key))
    .sort((a,b)=>a.key<b.key?-1:a.key>b.key?1:0);
  const visible=new Set(selected.map(e=>e.key));
  const cut=readPoint.mode==="time"&&!cursor?Number(point.seq):seq;
  const pos={branchId:scope.branchId,commitSeq:cut,branchRevision:g.at};
  const stateQuery=op==="organization.get"||op==="entity.get"||op==="workOrders.list";
  const pauses=stateQuery?pausedOrgMembers(g):new Set<string>();
  const observations=yield* orderObservationsAt(g.branch,cut);
  const hasNative=[...observations.keys()].some(key=>visible.has(key));
  const [unmapped]=yield* rows("SELECT MAX(seq) AS last FROM sobol_control_commits WHERE branch=? AND operation IN (\'native.observe\',\'legacy.observe\') AND seq<=?",scope.branchId,cut);
  const nativeGap=unmapped?.last!=null;
  const coverage={stateCoverage:"complete",nativeCoverage:hasNative?"partial":"unavailable",history:{available:true,firstCommitSeq:first,
    lastCommitSeq:head,timeMapping:nativeGap?"partial":"complete",ordinalOnlyThroughCommitSeq:nativeGap?Number(unmapped!.last):null},gaps:[{layer:"runtime",
    reason:"Coverage is limited to retained native order observations and reported usage.",sinceCommitSeq:null,untilCommitSeq:null},...(nativeGap?[{layer:"timestamps",reason:"Native writes retain revisions but have no original transaction timestamps; the position names a later coherent observation.",sinceCommitSeq:null,untilCommitSeq:Number(unmapped!.last)}]:[])]};
  const paginate=<T>(all:T[])=>makePage(all,cursor?.index??0,req.page?.limit??50,ctx,cut);
  const reply=(data:unknown)=>({readPoint:pos,coverage,data});
  if(op==="acceptance.get")return reply(yield* acceptanceView(g,scope,args as SobolInput<"acceptance.get">["args"],cut));
  if(op==="artifact.get")return reply(yield* artifactView(g,scope,args as SobolInput<"artifact.get">["args"],visible,cut));
  if(op==="organization.get"){
    const entities=selected.filter(e=>args.includeInactive!==false||!authored(e)?.inactive).map(e=>entitySummary(g,e,visible,observations,pauses));
    const page=paginate(entities), advisor=branch.advisor?String(branch.advisor):null;
    return {...reply({organizationId:scope.organizationId,advisorId:advisor&&visible.has(advisor)?instanceId(g.namespace,advisor):null,
      entities:page.items,summary:{active:entities.filter(e=>["active","preparing","ready","running","pause_requested"].includes(e.executionState)).length,
      blocked:entities.filter(e=>["blocked","failed"].includes(e.executionState)).length,
      inactive:entities.filter(e=>["paused","idle","completed"].includes(e.executionState)).length,
      unavailable:entities.filter(e=>["unknown","unavailable"].includes(e.executionState)).length}}),page:page.page};
  }
  if(op==="entity.get"){
    const e=selected.find(n=>instanceId(g.namespace,n.key)===args.entityId);
    if(!e)fail("NOT_FOUND","Entity is unavailable.");
    const observed=observations.get(e.key),entityScope:Scope={...scope,rootId:args.entityId as string,extent:"self"};
    let metrics:Extract<SobolOutput<"resources.get">,{data:unknown}>["data"]["total"]={
      spent:null,reserved:null,tokens:null,elapsedMs:null,coverage:"unavailable",measuredThroughCommitSeq:cut};
    try{
      yield* authorize(actor,branch,entityScope,"sobol:resources:read",live);
      yield* authorize(actor,branch,entityScope,"sobol:resources:read",g);
      metrics=(yield* scopeResources(g,entityScope,cut)).total;
      if(metrics.tokens===null&&observed?.tokens!=null)metrics={...metrics,tokens:observed.tokens,coverage:"partial"};
    }catch(error){if(!(error instanceof OfficeFault&&["FORBIDDEN","NOT_FOUND"].includes(error.code)))throw error;}
    const entity=entitySummary(g,e,visible,observations,pauses);
    if(e.kind==="decision"&&/^d\.[a-f0-9]{38}$/.test(e.key)&&["accepted","rejected"].includes(e.state??"")&&
      e.links.some(l=>l.rel==="native-review"&&!l.external)&&e.links.some(l=>l.rel==="review-order"&&!l.external)&&
      e.refs.some(ref=>ref.kind==="evidence")&&e.refs.every(ref=>ref.kind==="evidence"||ref.kind==="review-image")){
      entity.stateEvidenceRef={id:entity.id,digest:"sha256:"+hash(e)};
    }
    return reply({entity,workOrder:e.kind==="order"?yield* orderSummary(g,e,visible,scope,observations,pauses,cut):null,
      metrics,links:entity.runtimeId?[{kind:"t3_session",ref:entity.runtimeId,label:"T3 thread"}]:[],checkpointRefs:[]});
  }
  if(op==="attention.list"){
    const result=paginate(attentionItems(g,visible,args as SobolInput<"attention.list">["args"]));
    return {...reply({items:result.items}),page:result.page};
  }
  if(op==="plan.get"){
    const order=selected.find(n=>n.kind==="order"&&instanceId(g.namespace,n.key)===args.workOrderId);
    if(!order)fail("NOT_FOUND","Work order is unavailable.");
    return reply(officePlanAt(g,order));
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
    const result=yield* scopeResources(g,scope,cut,args.groupBy as Parameters<typeof scopeResources>[3]);
    const p=paginate(result.groups);
    return {...reply({total:result.total,groups:p.items}),page:p.page};
  }
  if(op==="workOrders.list"){
    const orders=[];
    for(const e of selected)if(e.kind==="order")orders.push(yield* orderSummary(g,e,visible,scope,observations,pauses,cut));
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
    return reply({receipt:yield* activationReceipt(String(r.receipt),cut)});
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
    const check = snapshotAuthorizer(actor,branch,scope,live);
    for(const spec of sobolOperations){
      if(!available.has(spec.operation)||(spec.operation==="organization.create"&&!actor.owner))continue;
      try{
        yield* check(spec.neededPermission);
        if(spec.operation==="branch.configure"){
          if(scope.rootId!==null || scope.extent!=="subtree")continue;
          try {yield* requireFreshPausedFork(live);}
          catch(error){if(!(error instanceof OfficeFault))throw error;disabled.push({operation:spec.operation,reason:error.message});continue;}
        }
        ops.push(spec.operation);
      }
      catch(e){
        if(!(e instanceof OfficeFault))throw e;
        if(e.code==="BINDING_STALE" && e.message==="source-retired"){
          if(actor.owner)disabled.push({operation:spec.operation,reason:"Source host is retired."});
          continue;
        }
        if(e.code!=="FORBIDDEN")throw e;
      }
    }
    return reply({schemaVersion:"sobol.office-mcp.v1",availableOperations:ops,disabledOperations:disabled,
      allowedModelIds:yield* permittedModelIds(actor,branch,scope,live,catalog),nativeFork:"unavailable",serverEpoch:epoch,bindingEpoch:actor.epoch,grantEpoch:policy,policyRevision:policy,responseBudgetBytes:65536});
  }
  if(op==="events.read"){
    // Page positions are fully consumed commits, not offsets into an array
    // rebuilt from an ever-growing journal. One projection per (seq,branch).
    const after=Math.max(Number(args.afterCommitSeq??0),cursor?.index??0);
    if(after>cut)fail("READ_POINT_MISMATCH","Event cursor is newer than the requested cut.");
    // Most visible pages reach the byte limit early. Continue in the same
    // transaction for filtered runs, retaining the 501st look-ahead row.
    const window=(from:number,size:number)=>rows(projection+" AND s.seq>? AND s.seq<=? ORDER BY s.seq LIMIT ?",scope.branchId,from,cut,size);
    const initial=48;
    let batch=yield* window(after,initial);
    const limit=req.page?.limit??50,events=[];
    let through=after,encodedBytes=0,hasMore=false;
    let previousGraph=g;
    for(let i=0;i<batch.length;i++){
      const r=batch[i]!;
      if(events.length>=limit || i===500) {hasMore=true;break;}
      const native=r.principal==="native-writer",subject=r.subject===null?null:String(r.subject);
      const owned=actor.owner||r.principal===actor.principal;
      // Rejections are principal-private. An observer can see a successful
      // change in their own scope without receiving another grant's receipt.
      const receipt=r.receipt?JSON.parse(String(r.receipt)):null;
      const branchWide=subject===null&&(native||["scope.paused","scope.resumed","coverage.changed"].includes(String(r.event_type)));
      let wasVisible=root===null;
      if(root!==null && (branchWide || (subject!==null && visible.has(subject)))){
        const revision=Number(r.rev);
        const at=revision===g.at?g:revision===previousGraph.at?previousGraph:yield* historicalOrgGraph(scope.branchId,revision);
        previousGraph=at;
        // A branch-wide event only affects a scoped timeline while the scope exists.
        wasVisible=at.nodes.has(root) && (branchWide || (scope.extent==="self"?root===subject:contains(at,root,subject)));
      }
      if(wasVisible && (owned||!receipt||receipt.status!=="rejected")
          && (args.subjectId===undefined||(subject&&args.subjectId===instanceId(g.namespace,subject)))
          && (!Array.isArray(args.types)||args.types.includes(r.event_type))){
        const legacy=r.operation==="legacy.observe";
        const ownAudit=owned?receipt?.audit:null;
        const reference=owned&&receipt?.resultRef?.scope?.branchId===scope.branchId?receipt.resultRef:null;
        const event={id:r.operation_id,commitSeq:Number(r.seq),branchId:scope.branchId,branchRevision:Number(r.rev),
          transactionId:r.operation_id,transactionIndex:0,transactionCount:1,type:r.event_type,
          subjectId:subject?instanceId(g.namespace,subject):null,recordedAt:legacy?null:r.recorded,sourceOccurredAt:null,
          causationRequestId:ownAudit?r.request:null,observation:receipt?"domain":legacy?"legacy_import":"native",
          changedRefs:reference?[reference]:[],payloadRef:null,
          audit:ownAudit??{actorRef:null,channel:receipt?.audit?.channel??(legacy?"legacy_unknown":"native"),causationRequestId:null,
            operation:null,expected:null,actual:null,recordedAt:legacy?null:r.recorded}};
        const bytes=Buffer.byteLength(JSON.stringify(event));
        if(bytes>28000)fail("RESNAPSHOT_REQUIRED","One atomic group exceeds the frame budget.");
        if(encodedBytes+bytes>28000){hasMore=true;break;}
        encodedBytes+=bytes;events.push(event);
      }
      through=Number(r.seq);
      if(i+1===initial)batch=batch.concat(yield* window(through,501-initial));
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
