import { newOfficeId } from "./officePlatform.ts";
import type { SobolInput, SobolOutput } from "@t3tools/contracts/sobol-office";
import { contains, fail, hash, keyOf, type Program, type Scope } from "./officeAuthority.ts";
import { instanceId, retainOfficeDecision, type Graph } from "./orgTime.ts";
import type { Change } from "./officeProgram.ts";

type Entity = Graph["nodes"] extends Map<string, infer E> ? E : never;
type Item = Extract<SobolOutput<"attention.list">, {data: unknown}>["data"]["items"][number];
type Args = SobolInput<"decision.record">["args"];
type Disposition = { request: string; decision: Args["decision"]; deferUntil: string | null; at: number };
const rank = { info: 0, warning: 1, critical: 2 };

function disposition(entity: Entity): Disposition | undefined {
  if (entity.kind !== "decision" || !entity.key.startsWith("d.") || !entity.text) return;
  try {
    const body = JSON.parse(entity.text);
    if (body.format === "sobol.office.decision.v1" && typeof body.request === "string" && Number.isSafeInteger(body.at)) return body;
  } catch { /* A native decision may carry another representation. */ }
}

function attentionKind(entity: Entity): [Item["kind"], Item["severity"], string, string] | undefined {
  if (entity.kind === "effect" && ["unknown", "reconcile"].includes(entity.state ?? "")) return ["decision_request", "critical", "Resolve uncertain external effect", "The native effect has no confirmed outcome."];
  if (["decision", "obligation"].includes(entity.kind) && ["requested", "needs-decision"].includes(entity.state ?? "")) return ["decision_request", "warning", "Owner decision requested", "The organizational graph contains an open request."];
  if (entity.kind === "acceptance" && ["verified-accepted","owner-accepted","rejected"].includes(entity.state ?? "")) return ["acceptance_result","info","Review result", "Recorded review status: " + entity.state];
  if (entity.kind === "budget" && ["exhausted","unfunded"].includes(entity.state ?? "")) return ["resource_limit","warning","Resource limit", "Recorded budget status: " + entity.state];
  if (entity.state === "failed") return ["critical_error","critical","Execution failure","The selected entity records a failure."];
  if (entity.state === "blocked") return ["blocker","warning","Blocked work","The selected entity records a blocker."];
}

export function attentionItems(graph: Graph, visible: ReadonlySet<string>, filters: SobolInput<"attention.list">["args"]): Item[] {
  const decisions = new Map<string,Disposition>();
  for (const e of graph.nodes.values()) {
    // Disposition is part of the request projection even in a self-scoped query.
    if (!e.parent || !visible.has(e.parent)) continue;
    const d = disposition(e);
    if (d && (decisions.get(d.request)?.at ?? -1) < d.at) decisions.set(d.request,d);
  }
  const items: Item[] = [];
  for (const key of visible) {
    const subject = graph.nodes.get(key);
    if (!subject) continue;
    const state = attentionKind(subject);
    if (!state) continue;
    let [kind,severity,title,reason] = state;
    const subjectId = instanceId(graph.namespace,subject.key);
    const id = "attention:" + hash([graph.branch,subjectId,hash(subject),kind]);
    const response = decisions.get(id);
    if (response && kind === "decision_request") {
      if (response.decision === "deferred") reason = "Deferred until " + response.deferUntil + ".";
      else if (subject.kind === "effect") {
        kind = "blocker";
        reason = "An owner response exists. The native effect still has no confirmed outcome.";
      } else continue;
    }
    if (filters.kinds && !filters.kinds.includes(kind)) continue;
    if (rank[severity] < rank[filters.minimumSeverity ?? "info"]) continue;
    items.push({id,subjectId,kind,severity,title,reason,observedAt:null,evidenceRefs:[{id:subjectId,digest:"sha256:"+hash(subject)}],
      suggestedOperation:kind === "decision_request" ? "decision.record" : null});
  }
  return items.sort((a,b)=>rank[b.severity]-rank[a.severity] || (a.id < b.id ? -1 : 1));
}

export function* recordOfficeDecision(graph: Graph, scope: Scope, args: Args): Program<Change> {
  const root = keyOf(graph,scope.rootId);
  const visible = new Set([...graph.nodes.keys()].filter(key=>scope.extent === "self" ? key === root : contains(graph,root,key)));
  const item = attentionItems(graph,visible,{kinds:["decision_request"]}).find(item=>item.id===args.decisionRequestId);
  if (!item) fail("NOT_FOUND","This scope has no open decision request with that identity.");
  const subject = graph.nodes.get(keyOf(graph,item.subjectId)!)!;
  // IDs alone never attest bytes. Check version and visibility on this branch.
  const evidence = args.evidenceRefs.map(ref => {
    const entity = [...visible].map(key=>graph.nodes.get(key)!).find(e=>instanceId(graph.namespace,e.key)===ref.id);
    if (!entity || !["artifact","acceptance","criteria","knowledge"].includes(entity.kind) || ref.digest!=="sha256:"+hash(entity)) {
      return fail("EVIDENCE_INVALID","Decision evidence is unavailable or has a different immutable version.");
    }
    return entity;
  });
  const key = "d." + hash(newOfficeId()).slice(0,38);
  const body = {format:"sobol.office.decision.v1",request:item.id,decision:args.decision,rationale:args.rationale,
    deferUntil:args.deferUntil,evidenceRefs:args.evidenceRefs,at:graph.at+1};
  const native = yield* retainOfficeDecision(graph,subject.key,key,body,evidence.map(e=>e.key));
  if (!native) fail("EVIDENCE_INVALID","The effect requires a verified outcome for this exact effect and version.");
  return {scope,rev:native.at,kind:"decision",id:native.id,key:subject.key,digest:"sha256:"+native.digest,event:"operation.changed",phase:null};
}
