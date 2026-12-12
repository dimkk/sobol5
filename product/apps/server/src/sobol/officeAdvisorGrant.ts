import type { SobolInput, SobolOperation } from "@t3tools/contracts/sobol-office";
import { contains, fail, keyOf, rows, type Actor, type Program, type Scope } from "./officeAuthority.ts";
import { historicalOrgGraph, parseInstanceId, type Graph, type OrgRow } from "./orgTime.ts";

const sourceRights = new Set(["sobol:read", "sobol:history:read", "sobol:resources:read", "sobol:branch:fork", "sobol:budget:allocate"]);
const experimentRights = new Set(["sobol:read", "sobol:history:read", "sobol:resources:read", "sobol:branch:configure", "sobol:control", "sobol:budget:allocate"]);
const reads = new Set<SobolOperation>(["events.read","organization.get","entity.get","resources.get","operation.get","branches.list","compare","capabilities.get"]);
function activeModule(graph: Graph, key: string | null): boolean {
  const module=key===null ? undefined : graph.nodes.get(key);
  if (!module?.parent || module.kind!=="organization" || !module.text?.startsWith('{"officeV1":')) return false;
  const definition=JSON.parse(module.text).officeV1;
  return definition.module===true && !definition.inactive;
}

export function inIssuedOrder(actor: Actor, graph: Graph, root: string | null): boolean {
  if (!actor.workOrder) return true;
  const order = parseInstanceId(actor.workOrder);
  return !!order && order.namespace === graph.namespace && graph.nodes.has(order.key) && contains(graph,order.key,root);
}

const experimentLineage = `SELECT l.branch,l.parent_branch,pt.root
  FROM sobol_control_lineage l JOIN sobol_control_points pt ON pt.id=l.checkpoint_id AND pt.branch=l.parent_branch
  JOIN sobol_control_commits pub ON pub.operation_id=l.publication_id AND pub.branch=l.branch
  WHERE pub.operation='branch.fork' AND pub.event_type='branch.created' AND pub.principal=?
    AND pt.extent='subtree' AND l.continuation='portable'`;

// Offline native commands may append fences before the Office stamp is published.
export function* unchangedNativeFences(branch:string,issuingRevision:number,repair?:{activation:string;root:string}):Program<boolean>{
  let floor=issuingRevision+1, ownRelease=0;
  if(repair){
    // A keeper's receipt delivery can add budget revisions before this signed child is released.
    // Identify its one immutable resume event. Every other fence after the queue cut still revokes it.
    const [release]=yield* rows(`SELECT e.rev FROM sobol_org_receipts r
      JOIN sobol_org_events e ON e.branch=? AND e.rev=json_extract(r.reply,'$.at') AND e.kind='resume'
      WHERE r.request=? AND json_extract(r.reply,'$.branch')=e.branch AND json_extract(r.reply,'$.paused')=0
        AND json_extract(r.reply,'$.root')=? AND json_extract(r.reply,'$.scope')='self'
        AND json_extract(e.value,'$.root')=? AND json_extract(e.value,'$.scope')='self' AND e.rev>?`,
      branch,"h2."+repair.activation,repair.root,repair.root,issuingRevision);
    if(!release)return false;
    floor=issuingRevision;
    ownRelease=Number(release.rev);
  }
  const [later]=yield* rows("SELECT 1 FROM sobol_org_events WHERE branch=? AND rev>? AND rev<>? AND kind IN ('pause','resume') LIMIT 1",
    branch,floor,ownRelease);
  return !later;
}

function* canonicalAdvisor(actor: Actor): Program<{source:OrgRow;graph:Graph}|undefined> {
  if (!actor.workOrder || !actor.principal.startsWith("native:")) return undefined;
  const [source] = yield* rows(`SELECT a.branch,a.org,a.revision,a.generation+1 AS issued,b.generation AS current,j.order_key,b.advisor,b.creator FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation AND a.status IN ('ready','running')
    JOIN sobol_control_branches b ON b.branch=a.branch AND b.generation>=a.generation+1 AND b.creator=a.principal
    JOIN sobol_org_branches o ON o.branch=a.branch AND o.base IS NULL AND o.imported IS NULL
    WHERE j.thread=? AND j.order_id=? AND a.generation+1=? AND j.settled=0`,
    actor.principal.slice("native:".length), actor.workOrder, actor.epoch);
  if (!source || !source.advisor) return undefined;
  const graph = yield* historicalOrgGraph(String(source.branch));
  const order = graph.nodes.get(String(source.order_key)), advisor = graph.nodes.get(String(source.advisor));
  if (order?.kind !== "order" || order.parent !== advisor?.key || advisor?.kind !== "matryoshka" ||
      !order.links.some(l => l.rel === "assigned" && l.to === advisor.key) ||
      !advisor.text?.startsWith('{"officeV1":')) return undefined;
  const advisorDefinition=JSON.parse(advisor.text).officeV1;
  if (advisorDefinition.inactive || advisorDefinition.role!=="advisor") return undefined;
  if ((yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_delegate_bounds'")).length &&
      (yield* rows("SELECT 1 FROM sobol_control_delegate_bounds WHERE work=?",actor.workOrder)).length) return undefined;
  return {source,graph};
}

// A branch-wide generation is the optimistic command stamp. An already issued
// advisor can span only owner changes on a different, individually named order.
// Match every intervening native fence to the original owner receipt at its own
// generation; retirement, restoration, legacy writers and unexplained gaps fail.
function* disjointOwnerFences(source:OrgRow,graph:Graph):Program<boolean>{
  const issued=Number(source.issued),current=Number(source.current);
  if(current<=issued)return false;
  const [pending]=yield* rows("SELECT fences FROM sobol_control_pending WHERE branch=?",graph.branch);
  if(pending && Number(pending.fences)>0)return false;
  const events=yield* rows(`SELECT e.rev,e.kind,json_extract(e.value,'$.root') AS root,json_extract(e.value,'$.scope') AS extent,
    c.generation,c.principal,json_extract(c.receipt,'$.status') AS status
    FROM sobol_org_events e LEFT JOIN sobol_control_commits c ON c.branch=e.branch AND c.rev=e.rev
      AND c.operation='scope.'||e.kind AND c.subject=json_extract(e.value,'$.root')
      AND json_extract(c.receipt,'$.audit.actual.activationGeneration')=c.generation-1
      AND ((e.kind='pause' AND c.event_type='scope.paused' AND json_extract(c.receipt,'$.phase')='paused')
        OR (e.kind='resume' AND EXISTS (SELECT 1 FROM sobol_control_activation_receipts r
          JOIN sobol_control_activations a ON a.id=r.operation AND a.branch=c.branch
          WHERE r.seq=c.seq AND r.receipt=c.receipt AND a.principal=c.principal AND a.root=c.subject
            AND a.extent='self' AND a.generation+1=c.generation AND json_extract(r.receipt,'$.phase')='ready')))
    WHERE e.branch=? AND e.rev>? AND e.kind IN ('pause','resume') ORDER BY e.rev`,
    graph.branch,Number(source.revision)+1);
  if(events.length!==current-issued)return false;
  const order=String(source.order_key);
  for(const [i,event] of events.entries()){
    if(event.generation!==issued+i+1 || event.principal!==source.creator || event.extent!=="self" ||
       typeof event.root!=="string" || (event.kind==="pause" ? event.status!=="succeeded" : event.status!=="running"))return false;
    const atFence=yield* historicalOrgGraph(graph.branch,Number(event.rev));
    if(atFence.nodes.get(event.root)?.kind!=="order" || !atFence.nodes.has(order) ||
       contains(atFence,order,event.root) || contains(atFence,event.root,order))return false;
  }
  return true;
}

export function* advisorAfterSiblingChanges(actor:Actor):Program<boolean>{
  const advisor=yield* canonicalAdvisor(actor);
  return !!advisor && (yield* disjointOwnerFences(advisor.source,advisor.graph));
}

export function* advisorGrant(actor: Actor, target: Graph, root: string | null, permission: string): Program<boolean> {
  const advisor=yield* canonicalAdvisor(actor);
  if(!advisor)return false;
  const {source,graph}=advisor;
  const valid=source.current===source.issued ? yield* unchangedNativeFences(graph.branch,Number(source.revision))
    : yield* disjointOwnerFences(source,graph);
  if(!valid)return false;
  if (target.branch === source.branch) return activeModule(graph,root) && sourceRights.has(permission);
  if (root !== null || (!experimentRights.has(permission) && !/^sobol:model:select:t3\.[a-f0-9]{64}$/.test(permission))) return false;
  const [lineage] = yield* rows(experimentLineage+" AND l.branch=? AND l.parent_branch=?",actor.principal,target.branch,graph.branch);
  if (!lineage || typeof lineage.root !== "string" || !activeModule(graph,lineage.root)) return false;
  const [right] = yield* rows(`SELECT 1 FROM sobol_control_grants WHERE principal=? AND epoch=?
    AND branch=? AND root=? AND permission='sobol:branch:fork'`,actor.principal,actor.epoch,graph.branch,lineage.root);
  return !!right;
}

export function* revokeAdvisorForks(actor: Actor, source: Graph, root: string | null): Program<void> {
  if (root === null || !actor.principal.startsWith("native:")) return;
  const children = yield* rows(experimentLineage+" AND l.parent_branch=? AND pt.root=?",actor.principal,source.branch,root);
  for (const child of children) yield* rows("DELETE FROM sobol_control_grants WHERE principal=? AND epoch=? AND branch=?",
    actor.principal,actor.epoch,String(child.branch));
}

// Some Office operations share a permission string. Funding from a named
// module may move only its own wallet into its advisor-created child.
export function* checkAdvisorOperation(actor: Actor, graph: Graph, scope: Scope, operation: SobolOperation, input: unknown): Program<void> {
  const root=keyOf(graph,scope.rootId);
  if (inIssuedOrder(actor,graph,root) || reads.has(operation)) return;
  if (operation==="branch.fork" || operation==="branch.configure" || operation==="scope.resume") return;
  if (operation==="budget.allocate") {
    const {args}=input as SobolInput<"budget.allocate">;
    const wallet=graph.nodes.get(keyOf(graph,args.sourceBudgetId)!);
    const [child]=yield* rows(experimentLineage+" AND l.parent_branch=? AND l.branch=? AND pt.root=?",
      actor.principal,graph.branch,args.targetScope.branchId,root);
    if (root && wallet?.kind==="budget" && wallet.parent===root && child && args.targetScope.rootId===null &&
        args.targetScope.extent==="subtree" && args.sourceScope.branchId===graph.branch && args.sourceScope.rootId===scope.rootId) return;
  }
  fail("FORBIDDEN","The explicit advisor grant does not authorize this operation.");
}
