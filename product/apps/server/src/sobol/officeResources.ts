import type {SobolInput,SobolOutput} from "@t3tools/contracts/sobol-office";
import {contains,keyOf,rows,type Scope} from "./officeAuthority.ts";
import {officeAccounts} from "./officeBudget.ts";
import {instanceId,type Graph} from "./orgTime.ts";

type Result=Extract<SobolOutput<"resources.get">,{data:unknown}>["data"];
type Amount=NonNullable<Result["groups"][number]["limit"]>;
type GroupBy=NonNullable<SobolInput<"resources.get">["args"]["groupBy"]>;
type Money=NonNullable<Amount["money"]>;
type KindPath={key:string;kind:string}[];
type Sample={spent:Amount;reserved:Amount};
type Bucket={samples:Sample[];limits:Amount[]};
const empty=():Bucket=>({samples:[],limits:[]});
function total(values:(number|null)[]):number|null{
  if(!values.length||values.some(v=>v===null))return null;
  const r=values.reduce<number>((sum,v)=>sum+v!,0);
  return Number.isSafeInteger(r)?r:null;
}
function addMoney(values:(Money|null)[]){
  const currency=values[0]?.currency;
  if(!currency||values.some(v=>v?.currency!==currency))return null;
  const minorUnits=total(values.map(v=>v!.minorUnits));
  return minorUnits===null?null:{currency,minorUnits};
}
function sum(values:Amount[]):Amount {
  return {money:addMoney(values.map(v=>v.money)),tokens:total(values.map(v=>v.tokens)),wallTimeMs:total(values.map(v=>v.wallTimeMs))};
}
function metrics(samples:Sample[],cut:number):Result["total"]{
  const spent=sum(samples.map(s=>s.spent)),reserved=sum(samples.map(s=>s.reserved));
  return {spent:spent.money,reserved:reserved.money,tokens:spent.tokens,elapsedMs:spent.wallTimeMs,
    coverage:spent.money||reserved.money||spent.tokens!==null||spent.wallTimeMs!==null?"partial":"unavailable",measuredThroughCommitSeq:cut};
}
const zero=(a:Amount):Amount=>({money:a.money?{...a.money,minorUnits:0}:null,tokens:a.tokens===null?null:0,wallTimeMs:a.wallTimeMs===null?null:0});
function pathFor(graph:Graph,key:string):KindPath{
  const path:KindPath=[];
  let node=graph.nodes.get(key);
  while(node){
    path.push({key:node.key,kind:node.kind==="organization"&&node.parent!==null?"module":node.kind});
    node=node.parent===null?undefined:graph.nodes.get(node.parent);
  }
  return path;
}
export function* scopeResources(g:Graph,scope:Scope,cut:number,by:GroupBy="organization"){
  const root=keyOf(g,scope.rootId),visible=(key:string)=>scope.extent==="self"?root===key:contains(g,root,key);
  const current=officeAccounts(g),wallets=current.filter(a=>visible(a.subject));
  const groups=new Map<string,Bucket>();
  function bucket(key:string){const value=groups.get(key)??empty();groups.set(key,value);return value;}
  function group(path:KindPath){
    if(by==="organization")return root??path.find(p=>p.kind==="organization")?.key??path.at(-1)?.key;
    const match=path.find(p=>p.kind===(by==="workOrder"?"order":by));
    return match&&visible(match.key)?match.key:undefined;
  }
  for(const a of wallets){
    const key=group(pathFor(g,a.subject));
    if(key){const target=bucket(key);target.limits.push(a.limit);if(by==="organization")target.samples.push(a);}
  }
  const [journal]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_charge_evidence'");
  const observed=new Map<string,Sample[]>();
  if(journal){
    const facts=yield* rows(`SELECT h.work,h.path,h.account,h.amount AS hold,s.amount AS used
      FROM sobol_control_charge_evidence h LEFT JOIN sobol_control_charge_evidence s
      ON s.branch=h.branch AND s.attempt=h.attempt AND s.action='settle' AND s.rev<=?
      WHERE h.branch=? AND h.action='reserve' AND h.rev<=? ORDER BY h.rev`,g.at,g.branch,g.at);
    for(const fact of facts){
      const work=String(fact.work),path=JSON.parse(String(fact.path)) as KindPath;
      if(!visible(work)||(root!==null&&!path.some(n=>n.key===root)))continue;
      const hold=JSON.parse(String(fact.hold)) as Amount,used=fact.used?JSON.parse(String(fact.used)) as Amount:null;
      const sample={spent:used??zero(hold),reserved:used?zero(hold):hold};
      const key=group(path),account=String(fact.account);
      const events=observed.get(account)??[];events.push(sample);observed.set(account,events);
      // Organization groups with a scoped funding account already include the
      // measured balance. Parent-funded work must be included exactly once.
      if(key&&(by!=="organization"||!wallets.some(a=>a.key===account)))bucket(key).samples.push(sample);
    }
  }
  // A named group's zero balance is observable only with a known funding
  // envelope. When old activity cannot be attributed, leave those units null.
  for(const a of wallets){
    const path=pathFor(g,a.subject),key=group(path);
    if(!key||by==="organization")continue;
    if(zeroBalance(a))bucket(key).samples.push({spent:zero(a.spent),reserved:zero(a.reserved)});
  }
  const samples:Sample[]=[...wallets];
  for(const [id,items] of observed)if(!wallets.some(a=>a.key===id))samples.push(...items);
  const result:Result["groups"]=Array.from(groups,([key,b])=>{
    const limit=sum(b.limits);
    return {subjectId:instanceId(g.namespace,key),metrics:metrics(b.samples,cut),limit:limit.money||limit.tokens!==null||limit.wallTimeMs!==null?limit:null};
  }).sort((a,b)=>a.subjectId.localeCompare(b.subjectId,"en"));
  return {total:metrics(samples,cut),groups:result};
}
function zeroBalance(a:Sample){
  return [a.spent,a.reserved].every(v=>(v.money?.minorUnits??0)===0&&(v.tokens??0)===0&&(v.wallTimeMs??0)===0);
}
