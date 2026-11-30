import type {SobolInput, SobolOutput} from "@t3tools/contracts/sobol-office";
import {authorize, contains, fail, hash, keyOf, OfficeFault, rows, type Actor, type Scope} from "./officeAuthority.ts";
import {graphAtCut} from "./officeBranches.ts";
import {historicalOrgGraph, instanceId, type Graph} from "./orgTime.ts";

type Request = SobolInput<"compare">;
type Comparison = Extract<SobolOutput<"compare">, {data: unknown}>["data"];
type Point = Comparison["leftReadPoint"];
type Row = Comparison["items"][number];
type Entity = Graph["nodes"] extends Map<string,infer E> ? E : never;
type Dimension = Request["args"]["dimensions"][number];

function* fixedSide(actor: Actor, organization: string, side: Request["args"]["left"], outerCut: number) {
  if (side.scope.organizationId !== organization) fail("FORBIDDEN","Comparison crosses an organization boundary.");
  if (side.readPoint.commitSeq > outerCut) fail("READ_POINT_MISMATCH","Comparison side is newer than the outer cut.");
  const [branch] = yield* rows("SELECT * FROM sobol_control_branches WHERE org=? AND branch=?",organization,side.scope.branchId);
  if (!branch) fail("FORBIDDEN","Comparison branch is unavailable.");
  const live = yield* historicalOrgGraph(side.scope.branchId);
  yield* authorize(actor,branch,side.scope,"sobol:history:read",live);
  const {graph,positioned} = yield* graphAtCut(side.scope,side.readPoint,live);
  yield* authorize(actor,branch,side.scope,"sobol:history:read",graph);
  const root = keyOf(graph,side.scope.rootId);
  const nodes = [...graph.nodes.values()].filter(e => side.scope.extent === "self" ? e.key === root : contains(graph,root,e.key));
  return {graph,nodes,positioned,scope:side.scope};
}
type Side = ReturnType<typeof fixedSide> extends Generator<infer _Q,infer S,infer _R> ? S : never;

function authored(node: Entity) {
  if (!node.text?.startsWith('{"officeV1":')) return null;
  try {return JSON.parse(node.text).officeV1;} catch {return null;}
}
function context(side: Side): Comparison["leftContext"] {
  const orders = side.nodes.filter(e=>e.kind==="order").sort((a,b)=>String(a.origin).localeCompare(String(b.origin),"en"));
  const drafts = orders.map(e=>({origin:e.origin??null,metadata:authored(e)}));
  // A workload refers to the immutable submitted work descriptions, independent of
  // scheduler status and branch-local instance IDs. Legacy inputs without that
  // content remain unknown. A criteria ref requires a single unambiguous contract.
  const observed = drafts.length>0 && drafts.every(d=>d.origin && typeof d.metadata?.title==="string" && typeof d.metadata?.description==="string");
  const workload = observed ? hash(drafts.map(d=>[d.origin,d.metadata.title,d.metadata.description])) : null;
  const criteria = drafts.length===1 ? drafts[0]!.metadata?.criteriaRef : null;
  const criteriaRef = criteria && typeof criteria.id==="string" && /^sha256:[a-f0-9]{64}$/.test(criteria.digest)
    && Number.isSafeInteger(criteria.revision) ? {id:criteria.id,digest:criteria.digest,revision:criteria.revision} : null;
  return {workloadRef:workload?{id:"workload."+workload,digest:"sha256:"+workload}:null,criteriaRef,
    modelRef:null,runtimeRef:null,strategyRef:null,coverage:workload?"partial":"unavailable"};
}
function comparability(left: Comparison["leftContext"], right: Comparison["rightContext"]): Comparison["comparability"] {
  const dimensions = [["workload","workloadRef"],["criteria","criteriaRef"],["model","modelRef"],
    ["runtime","runtimeRef"],["strategy","strategyRef"]] as const;
  const reasons:Comparison["comparability"]["reasons"] = dimensions.map(([dimension,key])=>{
    const a=left[key], b=right[key];
    const relation = !a || !b ? "unknown" : a.digest===b.digest &&
      (key!=="criteriaRef" || left.criteriaRef?.revision===right.criteriaRef?.revision) ? "equal" : "different";
    return {dimension,relation,detail:relation==="unknown"?"One or both fixed cuts lack a verified manifest.":
      relation==="equal"?"The observed manifest digests match.":"The observed manifest digests differ.",
      evidenceRefs:[a,b].filter((v):v is NonNullable<typeof v> => v!=null).map(v=>({id:v.id,digest:v.digest}))};
  });
  const incompatible=reasons.some(r=>(r.dimension==="criteria"||r.dimension==="workload")&&r.relation==="different");
  return {status:incompatible?"not_comparable":reasons.some(r=>r.relation==="unknown")?"unknown":
    reasons.some(r=>r.relation==="different")?"qualified":"equivalent",reasons};
}
function nodeValue(side: Side, e: Entity, dimension: Dimension) {
  const origin=(key:string|null)=> key===null ? null : side.graph.nodes.get(key)?.origin??null;
  if(dimension==="structure") return [e.kind,origin(e.parent),e.links.map(l=>[l.rel,l.external??null,
    l.external?l.to:origin(l.to)]).sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b),"en")),authored(e)?.title??null];
  if(dimension==="state") return [e.state??null,authored(e)?.inactive??null,e.model??null,
    [...side.graph.fences.values()].some(f=>f.scope==="self"?f.root===e.key:contains(side.graph,f.root,e.key))];
  if(dimension==="results") return [e.kind==="acceptance" || e.kind==="artifact" ? e.text??null : null,
    e.refs.map(r=>[r.kind,r.oid]).sort((a,b)=>JSON.stringify(a).localeCompare(JSON.stringify(b),"en"))];
  return null;
}
function compareEntities(left: Side, right: Side, dimensions: Dimension[]) {
  const measured = [...new Set(dimensions.filter(d=>d==="structure"||d==="state"||d==="results"))];
  const result: Row[]=[];
  if (!measured.length) return result;
  const origins = (s:Side)=>new Map(s.nodes.map(e=>[e.origin??instanceId(s.graph.namespace,e.key),e]));
  const l=origins(left),r=origins(right),rightKeys=new Map(right.nodes.map(e=>[e.key,e]));
  for(const id of [...new Set([...l.keys(),...r.keys()])].sort()) {
    const a=l.get(id),b=r.get(id);
    const differentKey=a && !b && rightKeys.has(a.key);
    const changed= measured.filter(d=>!a || !b || hash(nodeValue(left,a,d))!==hash(nodeValue(right,b,d)));
    result.push({originId:id,leftId:a?instanceId(left.graph.namespace,a.key):null,rightId:b?instanceId(right.graph.namespace,b.key):null,
      change:differentKey?"same_key_different_origin":!a?"added":!b?"removed":changed.length?"changed":"unchanged",dimensions:changed});
  }
  return result;
}
function* ancestry(actor:Actor, organization:string, start:Point) {
  const observed=new Map<string,Point>();
  let pos=start;
  for (;;) {
    if(observed.has(pos.branchId)) fail("HISTORY_UNAVAILABLE","Branch lineage contains a cycle.");
    observed.set(pos.branchId,pos);
    const [row]=yield* rows(`SELECT p.descriptor,b.* FROM sobol_control_lineage l
      JOIN sobol_control_points p ON p.id=l.checkpoint_id
      JOIN sobol_control_branches b ON b.branch=l.parent_branch
      JOIN sobol_control_commits c ON c.operation_id=l.publication_id
      WHERE l.branch=? AND b.org=? AND c.seq<=?`,pos.branchId,organization,pos.commitSeq);
    if(!row) break;
    const point=JSON.parse(String(row.descriptor)) as {scope:Scope;readPoint:Point};
    try {
      yield* authorize(actor,row,point.scope,"sobol:history:read",yield* historicalOrgGraph(String(row.branch)));
      yield* authorize(actor,row,point.scope,"sobol:history:read",yield* historicalOrgGraph(String(row.branch),point.readPoint.branchRevision));
    } catch(e) {if(e instanceof OfficeFault && ["FORBIDDEN","NOT_FOUND"].includes(e.code)) break;throw e;}
    pos=point.readPoint;
  }
  return observed;
}
const noMetrics=(at:number):Comparison["leftMetrics"]=>({spent:null,reserved:null,tokens:null,elapsedMs:null,
  coverage:"unavailable",measuredThroughCommitSeq:at});
export function* compareOffice(actor:Actor, scope:Scope, args:Request["args"], cut:number) {
  const left=yield* fixedSide(actor,scope.organizationId,args.left,cut);
  const right=yield* fixedSide(actor,scope.organizationId,args.right,cut);
  const ls=yield* ancestry(actor,scope.organizationId,left.positioned),rs=yield* ancestry(actor,scope.organizationId,right.positioned);
  let ancestor:Point|null=null;
  for(const [id,l] of ls){const r=rs.get(id);if(r){ancestor=l.commitSeq<=r.commitSeq?l:r;break;}}
  const leftContext=context(left),rightContext=context(right);
  return {leftReadPoint:left.positioned,rightReadPoint:right.positioned,items:compareEntities(left,right,args.dimensions),
    commonAncestorReadPoint:ancestor,commonAncestorMetrics:noMetrics(ancestor?.commitSeq??0),
    leftMetrics:noMetrics(left.positioned.commitSeq),rightMetrics:noMetrics(right.positioned.commitSeq),
    leftIncrementalMetrics:noMetrics(left.positioned.commitSeq),rightIncrementalMetrics:noMetrics(right.positioned.commitSeq),
    leftContext,rightContext,comparability:comparability(leftContext,rightContext)} satisfies Comparison;
}
