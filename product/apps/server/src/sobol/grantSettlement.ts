import {
  canonical,
  instanceId,
  type Graph,
  type OrgQuery,
  type OrgRow,
} from "./orgTime.ts";

function requireSettlement<T>(value: T): asserts value {
  if (!value) throw Error("delegation_settlement_mismatch");
}

export function* reconcileGrants(
  g: Graph,
  parentId: string,
): Generator<OrgQuery, OrgRow[], OrgRow[]> {
  const allocations = yield {
    sql: `WITH RECURSIVE accounts(work) AS (
      VALUES(?) UNION SELECT g.work_order FROM sobol_delegation_grants g JOIN accounts a ON g.parent_order=a.work)
      SELECT g.*, (SELECT COUNT(*) FROM sobol_model_attempts a WHERE a.work_order_id=g.work_order) AS own
      FROM accounts t JOIN sobol_delegation_grants g ON g.work_order=t.work ORDER BY g.work_order`,
    params: [parentId],
  };
  // Captured ancestor facts remain historical in another namespace. Only the
  // local writer's immutable enrollments and closures describe these accounts.
  type Marker = NonNullable<ReturnType<Graph["nodes"]["get"]>>;
  const events = new Map<string, { enrolled: Marker[]; closed: Marker[] }>();
  const delegated = new Map<string, number>();
  for (const e of g.nodes.values()) {
    if (
      e.kind !== "obligation" ||
      !e.key.startsWith("d.") ||
      !e.parent ||
      e.origin !== instanceId(g.namespace, e.key) ||
      (e.state !== "enrolled" && e.state !== "closed")
    )
      continue;
    const member = instanceId(g.namespace, e.parent);
    const markers = events.get(member) ?? { enrolled: [], closed: [] };
    markers[e.state].push(e);
    events.set(member, markers);
    if (e.state === "enrolled") {
      for (const link of e.links.filter(
        (l) => l.rel === "delegated-by" && !l.external,
      )) {
        const from = instanceId(g.namespace, link.to);
        delegated.set(from, (delegated.get(from) ?? 0) + 1);
      }
    }
  }
  const spend = new Map<string, { count: number; charged: number }>();
  for (const a of allocations) {
    if (a.parent_order === null) continue;
    const from = String(a.parent_order),
      sub = spend.get(from) ?? { count: 0, charged: 0 };
    sub.count++;
    sub.charged += Number(a.units) - Number(a.returned);
    spend.set(from, sub);
  }
  for (const a of allocations) {
    const work = String(a.work_order),
      markers = events.get(work);
    const sub = spend.get(work) ?? { count: 0, charged: 0 };
    requireSettlement(
      a.state === "closed" &&
        markers?.enrolled.length === 1 &&
        markers.closed.length === 1 &&
        sub.count === (delegated.get(work) ?? 0),
    );
    const opened = markers.enrolled[0]!,
      closed = markers.closed[0]!;
    requireSettlement(opened.text && closed.text && opened.parent);
    const terms = JSON.parse(opened.text),
      settlement = JSON.parse(closed.text);
    const parentLink = opened.links.find(
      (l) => l.rel === "delegated-by" && !l.external,
    );
    const parentWork = parentLink
      ? instanceId(g.namespace, parentLink.to)
      : null;
    requireSettlement(
      parentWork === a.parent_order &&
        terms.units === a.units &&
        terms.expiresAt === a.expires_at &&
        canonical(terms.actions) === a.actions &&
        canonical(terms.lineage) === a.lineage &&
        settlement.spent === a.own &&
        settlement.returned === a.returned &&
        settlement.descendantSpent === sub.charged &&
        Number(a.units) === Number(a.returned) + Number(a.own) + sub.charged,
    );
    const owners: string[] = [];
    let node = g.nodes.get(opened.parent);
    requireSettlement(node?.kind === "order");
    while (node?.parent !== null && node?.parent !== undefined) {
      node = g.nodes.get(node.parent);
      if (node?.kind === "matryoshka")
        owners.push(instanceId(g.namespace, node.key));
    }
    requireSettlement(canonical(owners) === a.lineage);
  }
  return allocations;
}
