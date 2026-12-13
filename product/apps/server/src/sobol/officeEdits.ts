import {randomUUID} from "node:crypto";
import type {SobolInput,SobolOperation} from "@t3tools/contracts/sobol-office";
import {canonical,historicalOrgGraph,instanceId,orgProgram,writeOfficeDefinition,type Graph} from "./orgTime.ts";
import {contains,fail,hash,keyOf,rows,type Program,type Scope} from "./officeAuthority.ts";
import type {ActivationEvidence} from "./officeActivation.ts";
import type {Change} from "./officeProgram.ts";

type Entity=Graph["nodes"] extends Map<string,infer E>?E:never;
export function metadata(e:Entity):Record<string,unknown>{
  if(!e.text?.startsWith('{"officeV1":'))fail("UNSUPPORTED_CAPABILITY","This native entity has no editable Office definition.");
  return JSON.parse(e.text).officeV1;
}
function selected(g:Graph,s:Scope,id:string,kind?:string){
  const root=keyOf(g,s.rootId),key=keyOf(g,id)!;
  if((s.extent==="self"?root!==key:!contains(g,root,key)))fail("FORBIDDEN","Entity is outside the selected scope.");
  const e=g.nodes.get(key)!;
  if(kind&&kind!==e.kind)fail("INVALID_ARGUMENT","Entity kind does not match this operation.");
  return e;
}
function* mutableOrder(g:Graph,order:Entity,plan?:Pick<ActivationEvidence,"repair">){
  const id=instanceId(g.namespace,order.key);
  const tables=new Set((yield* rows("SELECT name FROM sqlite_schema WHERE name IN ('sobol_bindings','sobol_control_native_orders','sobol_control_delegate_bounds')")).map(r=>r.name));
  if(tables.has("sobol_bindings") && (yield* rows("SELECT 1 FROM sobol_bindings WHERE work_order_id=? LIMIT 1",id)).length)
    fail("UNSUPPORTED_CAPABILITY","The order already has native execution evidence.");
  if([...g.nodes.values()].some(e=>e.kind==="acceptance" && contains(g,order.key,e.key)))
    fail("CRITERIA_CHANGED","Accepted work is frozen.");
  if(!plan && tables.has("sobol_control_delegate_bounds") && (yield* rows("SELECT 1 FROM sobol_control_delegate_bounds WHERE work=? OR parent=? LIMIT 1",id,id)).length)
    fail("FORBIDDEN","The native delegation has a pinned parent and assignee.");
  if(!tables.has("sobol_control_native_orders"))return;
  const [job]=yield* rows("SELECT thread,settled,sealed_tree FROM sobol_control_native_orders WHERE order_id=? ORDER BY rowid DESC LIMIT 1",id);
  if(!job)return;
  if(plan?.repair && job.settled && job.sealed_tree && (yield* plan.repair(g,order.key,String(job.thread))))return;
  fail("BINDING_STALE","The native activation already owns this work order.");
}
function saved(scope:Scope,obj:{at:number;id:string;key:string;digest:string},kind:string,event:string):Change{
  return {scope,rev:obj.at,key:obj.key,id:obj.id,digest:"sha256:"+obj.digest,kind,event,phase:null};
}
const content=(f:Record<string,unknown>)=>JSON.stringify({officeV1:f});
const newDefinition=(key:string,parent:string,kind:string,f:Record<string,unknown>)=>({key,parent,kind,text:content(f),links:[],refs:[]});
function byRel(e:Entity,rel:string){return e.links.filter(l=>l.rel!==rel);}
export const editOperations=new Set<SobolOperation>(["structure.change","workOrder.assign","workOrder.update","dependency.change","plan.set"]);
export function* editOffice(op:SobolOperation,input:unknown,g:Graph,scope:Scope,evidence:ActivationEvidence={}):Program<Change>{
  if(op==="structure.change"){
    const a=input as SobolInput<"structure.change">["args"];
    let entity:Entity;
    if(a.action==="create_module"||a.action==="create_matryoshka"){
      if(scope.extent==="self")fail("SCOPE_MISMATCH","Creating a child requires subtree scope.");
      const parent=selected(g,scope,a.parentId);
      if(parent.kind!=="organization"&&parent.kind!=="matryoshka")fail("INVALID_ARGUMENT","Select an organization or module parent.");
      entity=a.action==="create_module"
        ?{...newDefinition(randomUUID(),parent.key,"organization",{title:a.name,module:true}),
          links:[{rel:"guardian",to:selected(g,scope,a.guardianId,"matryoshka").key}]}
        :newDefinition(randomUUID(),parent.key,"matryoshka",{title:a.name,role:"worker",definitionRef:a.definitionRef});
    }else if(a.action==="set_guardian"){
      const module=selected(g,scope,a.moduleRootId,"organization"), guardian=selected(g,scope,a.guardianId,"matryoshka");
      if(!metadata(module).module)fail("INVALID_ARGUMENT","Select a module.");
      entity={...module,links:[...byRel(module,"guardian"),{rel:"guardian",to:guardian.key}]};
    }else if(a.action==="assign_role"){
      const member=selected(g,scope,a.entityId,"matryoshka");
      if(metadata(member).procedure && metadata(member).role!==a.role)fail("INVALID_ARGUMENT","Revert the installed procedure before changing the role.");
      if(a.role==="advisor" || metadata(member).role==="advisor")fail("FORBIDDEN","Changing the installation advisor requires owner provisioning.");
      entity={...member,text:content({...metadata(member),role:a.role})};
    }else if(a.action==="move"){
      const member=selected(g,scope,a.entityId);
      if(member.parent===null || !a.newParentId)fail("INVALID_ARGUMENT","An organization root cannot move across organizations.");
      const parent=selected(g,scope,a.newParentId);
      if(parent.kind!=="organization"&&parent.kind!=="matryoshka")fail("INVALID_ARGUMENT","Invalid parent kind.");
      if(contains(g,member.key,parent.key))fail("INVALID_ARGUMENT","A module cannot contain itself.");
      // Moving live work must not silently inherit a new runtime/credential.
      for(const e of g.nodes.values())if(e.kind==="order"&&contains(g,member.key,e.key))yield* mutableOrder(g,e);
      entity={...member,parent:parent.key};
    }else{
      const member=selected(g,scope,a.entityId);
      if(member.parent===null)fail("INVALID_ARGUMENT","An organization root cannot be deactivated.");
      for(const e of g.nodes.values())if(contains(g,member.key,e.key)){
        if(e.kind==="effect" && !["settled","cancelled","historical"].includes(e.state??""))fail("EXTERNAL_EFFECT_UNRESOLVED","A member has an unresolved effect.");
        if(e.kind==="order")yield* mutableOrder(g,e);
      }
      const record=yield* writeOfficeDefinition(g,{...member,text:content({...metadata(member),inactive:true,reason:a.reason})});
      const result=yield* orgProgram({op:"pause",root:member.key,scope:"subtree",branch:g.branch,expected:record.at,request:"control."+randomUUID()});
      if(Number(result.at)!==record.at) yield* rows("UPDATE sobol_control_branches SET generation=generation+1 WHERE branch=?",g.branch);
      const out=saved(scope,record,"entity","entity.changed");out.rev=Number(result.at);return out;
    }
    return saved(scope,yield* writeOfficeDefinition(g,entity),"entity","entity.changed");
  }
  if(op==="dependency.change"){
    const a=input as SobolInput<"dependency.change">["args"];
    if(a.sourceBranchId!==null&&a.sourceBranchId!==g.branch)fail("UNSUPPORTED_CAPABILITY","Cross-branch edges require verified external references.");
    const from=selected(g,scope,a.fromId),to=selected(g,scope,a.toId);
    if(from.key===to.key)fail("INVALID_ARGUMENT","A dependency cannot target itself.");
    metadata(from);
    if(from.kind==="order")yield* mutableOrder(g,from);
    const links=from.links.filter(l=>!(l.rel===a.relation&&l.to===to.key&&!l.external));
    if(a.action==="add")links.push({rel:a.relation,to:to.key});
    return saved(scope,yield* writeOfficeDefinition(g,{...from,links}),"entity","dependency.changed");
  }
  if(op==="plan.set"){
    const a=input as SobolInput<"plan.set">["args"],order=selected(g,scope,a.workOrderId,"order");
    yield* mutableOrder(g,order,evidence);
    if(new Set(a.steps.map(s=>s.id)).size!==a.steps.length)fail("INVALID_ARGUMENT","Plan step IDs must be unique.");
    const prior=[...g.nodes.values()].find(e=>e.kind==="plan"&&e.parent===order.key&&e.text?.startsWith('{"officeV1":'));
    const version=prior?Number(metadata(prior).version):null;
    if(version!==a.basedOnPlanVersion)fail("STALE_REVISION","Plan version changed.");
    const data={title:"Work plan",version:(version??0)+1,steps:a.steps};
    const plan=prior?{...prior,text:content(data)}:newDefinition(randomUUID(),order.key,"plan",data);
    return saved(scope,yield* writeOfficeDefinition(g,plan),"plan","plan.changed");
  }
  const a=input as SobolInput<"workOrder.update">["args"]|SobolInput<"workOrder.assign">["args"];
  const order=selected(g,scope,a.workOrderId,"order");
  yield* mutableOrder(g,order);
  const data=metadata(order);
  if("assigneeId" in a){
    const assignee=selected(g,scope,a.assigneeId,"matryoshka");
    const links=byRel(order,"assigned");
    if(order.parent&&g.nodes.get(order.parent)?.kind==="order"&&!links.some(l=>l.rel==="parent-order"))links.push({rel:"parent-order",to:order.parent});
    if(order.parent!==assignee.key){
      for(const node of g.nodes.values())if(node.key!==order.key&&contains(g,order.key,node.key)){
        if(node.kind==="order")yield* mutableOrder(g,node);
        if(["budget","lease","authority","effect","workspace","session"].includes(node.kind))
          fail("BINDING_STALE","An execution or budget association is pinned to this work order.");
      }
    }
    return saved(scope,yield* writeOfficeDefinition(g,{...order,parent:assignee.key,text:content({...data,assigneeId:a.assigneeId}),
      links:[...links,{rel:"assigned",to:assignee.key}]}),"workOrder","workOrder.changed");
  }
  // The staged brief is both the producer's input and the reviewer's baseline.
  // Never diverge from it while permitting scheduling and plan changes.
  if((a.title!==undefined&&a.title!==data.title)||(a.description!==undefined&&a.description!==data.description)||a.criteria){
    for(const node of g.nodes.values()){
      if(node.parent!==order.key||node.kind!=="artifact"||node.state!=="input"||
          !node.text?.startsWith('{"officeV1":'))continue;
      const file=metadata(node);
      if(file.reviewInput===true&&file.role==="input"&&file.path==="goal.md")
        fail("CRITERIA_CHANGED","The original goal and acceptance criteria are pinned in goal.md.");
    }
  }
  if(a.title!==undefined)data.title=a.title;
  if(a.description!==undefined)data.description=a.description;
  if(a.priority!==undefined)data.priority=a.priority;
  if(a.criteria){
    let ref;
    if(a.criteria.kind==="ref"){
      const criteria=selected(g,scope,a.criteria.ref.id,"criteria");
      const observed=metadata(criteria).criteriaRef as {digest:string;revision:number;id:string}|undefined;
      if(!observed||observed.digest!==a.criteria.ref.digest || observed.revision!==a.criteria.ref.revision)fail("CRITERIA_CHANGED","Criteria version changed.");
      ref={...a.criteria.ref,id:observed.id};
    }else{
      if(new Set(a.criteria.draft.items.map(i=>i.id)).size!==a.criteria.draft.items.length)fail("INVALID_ARGUMENT","Duplicate criterion ID.");
      const key=randomUUID(),prior=data.criteriaRef as {revision:number};
      ref={id:instanceId(g.namespace,key),digest:"sha256:"+hash(a.criteria.draft),revision:prior.revision+1};
      const added=yield* writeOfficeDefinition(g,newDefinition(key,order.key,"criteria",{title:"Acceptance criteria",criteriaRef:ref,draft:a.criteria.draft}));
      g=yield* historicalOrgGraph(g.branch,added.at);
    }
    data.criteriaRef=ref;
  }
  return saved(scope,yield* writeOfficeDefinition(g,{...order,text:content(data)}),"workOrder","workOrder.changed");
}
