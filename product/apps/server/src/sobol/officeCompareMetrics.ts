import type {SobolOutput} from "@t3tools/contracts/sobol-office";
import {authorize,OfficeFault,rows,type Actor,type Scope} from "./officeAuthority.ts";
import {historicalOrgGraph,instanceId,type Graph} from "./orgTime.ts";

type Metrics=Extract<SobolOutput<"resources.get">,{data:unknown}>["data"]["total"];
type Money=NonNullable<Metrics["spent"]>;
type Amount={money:Money|null;tokens:number|null;wallTimeMs:number|null};
type Entity=Graph["nodes"] extends Map<string,infer E>?E:never;
type Account={key:string;subject:string;branch:string;spent:Amount;reserved:Amount};
type Observation={origin:string;subject:string;spent:Amount;reserved:Amount;active:boolean};
type Side={graph:Graph;scope:Scope;nodes:Entity[];positioned:{commitSeq:number}};
type Point={branchId:string;branchRevision:number;commitSeq:number};

export const unavailableMetrics=(at:number):Metrics=>({spent:null,reserved:null,tokens:null,elapsedMs:null,coverage:"unavailable",measuredThroughCommitSeq:at});
function observations(graph:Graph,visible:Set<string>):Observation[]{
  const result:Observation[]=[];
  for(const entity of graph.nodes.values()){
    if(entity.kind!=="budget"||!entity.origin||!entity.parent||!visible.has(entity.parent)||!entity.text?.startsWith('{"officeBudget":'))continue;
    const account=JSON.parse(entity.text).officeBudget as Account;
    const active=entity.state==="funded"&&account.branch===graph.branch;
    const inherited=entity.state==="unfunded"&&account.branch!==graph.branch;
    if((!active&&!inherited)||account.key!==entity.key||account.subject!==entity.parent)continue;
    result.push({origin:entity.origin,subject:entity.parent,spent:account.spent,reserved:account.reserved,active});
  }
  return result;
}
function plus(values:(number|null)[]):number|null {
  if(!values.length||values.some(v=>v===null))return null;
  const sum=values.reduce<number>((a,b)=>a+b!,0);
  return Number.isSafeInteger(sum)&&sum>=0?sum:null;
}
function money(values:(Money|null)[]):Money|null {
  const first=values[0];
  if(!first||values.some(v=>!v||v.currency!==first.currency))return null;
  const sum=plus(values.map(v=>v!.minorUnits));
  return sum===null?null:{currency:first.currency,minorUnits:sum};
}
function difference(a:number|null,b:number|null){
  if(a===null||b===null||a<b)return null;
  return a-b;
}
function price(a:Money|null,b:Money|null):Money|null {
  if(!a||!b||a.currency!==b.currency)return null;
  const minorUnits=difference(a.minorUnits,b.minorUnits);
  return minorUnits===null?null:{currency:a.currency,minorUnits};
}
function measured(items:Observation[],at:number,baseline?:Map<string,Observation>):Metrics{
  if(!items.length)return unavailableMetrics(at);
  const spent:(Money|null)[]=[],held:(Money|null)[]=[],tokens:(number|null)[]=[],elapsed:(number|null)[]=[];
  for(const item of items){
    const base=baseline?.get(item.origin);
    spent.push(base?price(item.spent.money,base.spent.money):item.spent.money);
    tokens.push(base?difference(item.spent.tokens,base.spent.tokens):item.spent.tokens);
    elapsed.push(base?difference(item.spent.wallTimeMs,base.spent.wallTimeMs):item.spent.wallTimeMs);
    // A fork does not acquire its source's outstanding reservations. A drop in
    // a live balance cannot prove how many holds were opened after the cut.
    const current=item.reserved.money;
    held.push(!item.active?(current?{currency:current.currency,minorUnits:0}:null):
      base?.active?price(current,base.reserved.money):current);
  }
  const result={spent:money(spent),reserved:money(held),tokens:plus(tokens),elapsedMs:plus(elapsed)};
  return {...result,coverage:Object.values(result).some(v=>v!==null)?"partial":"unavailable",measuredThroughCommitSeq:at};
}
function* resourceGrant(actor:Actor,scope:Scope,graph:Graph){
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",graph.branch,scope.organizationId);
  if(!branch)return false;
  try{
    yield* authorize(actor,branch,scope,"sobol:resources:read",yield* historicalOrgGraph(graph.branch));
    yield* authorize(actor,branch,scope,"sobol:resources:read",graph);
    return true;
  }catch(e){if(e instanceof OfficeFault&&["FORBIDDEN","NOT_FOUND"].includes(e.code))return false;throw e;}
}
export function* compareOfficeMetrics(actor:Actor,left:Side,right:Side,ancestor:Point|null,requested:boolean){
  const l=left.positioned.commitSeq,r=right.positioned.commitSeq,a=ancestor?.commitSeq??0;
  const result={commonAncestorMetrics:unavailableMetrics(a),leftMetrics:unavailableMetrics(l),rightMetrics:unavailableMetrics(r),
    leftIncrementalMetrics:unavailableMetrics(l),rightIncrementalMetrics:unavailableMetrics(r)};
  if(!requested)return result;
  const leftAllowed=yield* resourceGrant(actor,left.scope,left.graph),rightAllowed=yield* resourceGrant(actor,right.scope,right.graph);
  const values=(s:Side)=>observations(s.graph,new Set(s.nodes.map(n=>n.key)));
  const lv=leftAllowed?values(left):[],rv=rightAllowed?values(right):[];
  result.leftMetrics=measured(lv,l);
  result.rightMetrics=measured(rv,r);
  if(!ancestor||!leftAllowed||!rightAllowed)return result;
  const graph=yield* historicalOrgGraph(ancestor.branchId,ancestor.branchRevision);
  const leftOrigins=new Set(left.nodes.flatMap(n=>n.origin?[n.origin]:[]));
  const rightOrigins=new Set(right.nodes.flatMap(n=>n.origin?[n.origin]:[]));
  // Each comparison can request a different subtree. Only common subjects
  // authorized in the ancestor may supply the baseline for these two cuts.
  const common=[...graph.nodes.values()].filter(n=>n.origin&&leftOrigins.has(n.origin)&&rightOrigins.has(n.origin));
  const observationsAtAncestor=observations(graph,new Set(common.map(n=>n.key)));
  for(const subject of new Set(observationsAtAncestor.map(row=>row.subject))){
    const scope:Scope={organizationId:left.scope.organizationId,branchId:graph.branch,rootId:instanceId(graph.namespace,subject),extent:"self"};
    if(!(yield* resourceGrant(actor,scope,graph)))return result;
  }
  if(!observationsAtAncestor.length)return result;
  const baseline=new Map(observationsAtAncestor.map(v=>[v.origin,v]));
  result.commonAncestorMetrics=measured(observationsAtAncestor,a);
  // If a selected side excludes an ancestral account after a structural move,
  // its window cannot be subtracted from that baseline without a scope gap.
  if(observationsAtAncestor.every(base=>lv.some(v=>v.origin===base.origin)))result.leftIncrementalMetrics=measured(lv,l,baseline);
  if(observationsAtAncestor.every(base=>rv.some(v=>v.origin===base.origin)))result.rightIncrementalMetrics=measured(rv,r,baseline);
  return result;
}
