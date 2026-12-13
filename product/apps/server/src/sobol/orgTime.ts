import { hostFenceReason } from "./officeHostGuard.ts";
import { createHash } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";

type Scalar = string | number | null;
export type OrgQuery = { sql: string; params: Scalar[] };
export type OrgRow = Record<string, unknown>;
type Program<T> = Generator<OrgQuery, T, OrgRow[]>;
type Link = { rel: string; to: string; external?: string };
type Ref = { kind: string; oid: string };
type Entity = {
  key: string;
  origin?: string;
  kind: string;
  parent: string | null;
  links: Link[];
  refs: Ref[];
  text?: string;
  model?: string;
  state?: string;
};
type Scope = "self" | "subtree";
export type Graph = {
  branch: string;
  namespace: string;
  at: number;
  nodes: Map<string, Entity>;
  imported: { checkpoint: string; decisions: Set<string> } | null;
  fences: Map<string, { root: string | null; scope: Scope }>;
};
type Snapshot = {
  format: "sobol.org.snapshot.v1";
  source: string;
  sourceId: string;
  at: number;
  root: string | null;
  scope: Scope;
  nativeCoverage: "observed" | "unavailable";
  entities: Entity[];
  digest: string;
};
const kinds = new Set(
  "organization matryoshka order plan criteria decision acceptance message obligation knowledge skill instruction session workspace artifact effect lease authority budget".split(
    " ",
  ),
);
const ranks = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
function fail(message: string): never {
  throw new Error(message);
}
function obj(x: unknown): Record<string, unknown> {
  if (!x || typeof x !== "object" || Array.isArray(x)) fail("expected object");
  return x as Record<string, unknown>;
}
function fields(x: Record<string, unknown>, allowed: string[]) {
  if (Object.keys(x).some((k) => !allowed.includes(k))) fail("unknown field");
}
function token(x: unknown, max = 40): string {
  if (
    typeof x !== "string" ||
    x.length > max ||
    !/^[A-Za-z0-9][A-Za-z0-9._:-]*$/.test(x)
  )
    fail("invalid identifier");
  return x;
}
function integer(x: unknown): number {
  if (typeof x !== "number" || !Number.isSafeInteger(x) || x < 0)
    fail("invalid revision");
  return x;
}
function word(x: unknown, max: number): string {
  if (typeof x !== "string" || Buffer.byteLength(x) > max) fail("invalid text");
  return x;
}
function digest(x: unknown): string {
  return createHash("sha256").update(canonical(x), "utf8").digest("hex");
}
export function canonical(x: unknown): string {
  if (
    x === null ||
    typeof x === "string" ||
    typeof x === "boolean" ||
    (typeof x === "number" && Number.isSafeInteger(x))
  )
    return JSON.stringify(x);
  if (Array.isArray(x)) return "[" + x.map(canonical).join(",") + "]";
  const o = obj(x);
  return (
    "{" +
    Object.keys(o)
      .sort(ranks)
      .map((k) => JSON.stringify(k) + ":" + canonical(o[k]))
      .join(",") +
    "}"
  );
}
function sha(x: unknown): string {
  if (typeof x !== "string" || !/^[a-f0-9]{64}$/.test(x))
    fail("invalid SHA-256");
  return x;
}
function arr(x: unknown): unknown[] {
  if (!Array.isArray(x)) fail("expected array");
  return x;
}
function parseEntity(x: unknown): Entity {
  const o = obj(x);
  fields(o, [
    "key",
    "origin",
    "kind",
    "parent",
    "links",
    "refs",
    "text",
    "model",
    "state",
  ]);
  const kind = token(o.kind);
  if (!kinds.has(kind)) fail("unsupported entity kind");
  const links = arr(o.links ?? []).map((v) => {
    const link = obj(v);
    fields(link, ["rel", "to", "external"]);
    return {
      rel: token(link.rel, 96),
      to: token(link.to),
      ...(link.external === undefined
        ? {}
        : { external: token(link.external) }),
    };
  });
  const refs = arr(o.refs ?? []).map((v) => {
    const ref = obj(v);
    fields(ref, ["kind", "oid"]);
    if (
      typeof ref.oid !== "string" ||
      !/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(ref.oid)
    )
      fail("unpinned Git reference");
    return { kind: token(ref.kind, 96), oid: ref.oid };
  });
  return {
    key: token(o.key),
    ...(o.origin === undefined ? {} : { origin: token(o.origin, 128) }),
    kind,
    parent: o.parent == null ? null : token(o.parent),
    links,
    refs,
    ...(o.text === undefined ? {} : { text: word(o.text, 1 << 20) }),
    ...(o.model === undefined ? {} : { model: word(o.model, 256) }),
    ...(o.state === undefined ? {} : { state: token(o.state, 80) }),
  };
}
function scopeOf(x: unknown): Scope {
  if (x === undefined || x === "subtree") return "subtree";
  if (x === "self") return x;
  return fail("unsupported scope");
}
function rootOf(x: unknown): string | null {
  return x == null ? null : token(x);
}
function* sql(statement: string, ...params: Scalar[]): Program<OrgRow[]> {
  return yield { sql: statement, params };
}
function* unique(
  table: "versions" | "imports" | "approvals",
  id: string,
  body: string,
): Program<void> {
  const found = yield* sql(
    "SELECT body FROM sobol_org_" + table + " WHERE digest=?",
    id,
  );
  if (found.length) {
    if (found[0]?.body !== body) fail("digest collision");
    return;
  }
  yield* sql("INSERT INTO sobol_org_" + table + " VALUES(?,?)", id, body);
}
function* head(branch: string): Program<number> {
  const [row] = yield* sql(
    "SELECT COALESCE(MAX(rev),0) AS n FROM sobol_org_events WHERE branch=?",
    branch,
  );
  return integer(row?.n);
}
function namespaceId(v: unknown): string {
  if (typeof v !== "string" || !/^[a-f0-9]{32}$/.test(v))
    fail("invalid branch namespace");
  return v;
}
export function instanceId(branch: string, key: string): string {
  return (
    "s5." +
    Buffer.from(namespaceId(branch), "hex").toString("base64url") +
    "." +
    Buffer.from(token(key)).toString("base64url")
  );
}
function select(
  nodes: Map<string, Entity>,
  root: string | null,
  scope: Scope,
): Map<string, Entity> {
  if (root === null) return new Map(nodes);
  if (!nodes.has(root)) fail("unknown scope root");
  const children = new Map<string, Entity[]>();
  for (const e of nodes.values())
    if (e.parent !== null) {
      const list = children.get(e.parent);
      if (list) list.push(e);
      else children.set(e.parent, [e]);
    }
  const picked = new Map<string, Entity>(),
    stack = [nodes.get(root)!];
  while (stack.length) {
    const e = stack.pop()!;
    if (picked.has(e.key)) fail("cyclic hierarchy");
    picked.set(e.key, e);
    for (const child of children.get(e.key) ?? []) {
      if (
        scope === "self" &&
        (child.kind === "matryoshka" ||
          (child.kind === "order" && nodes.get(root)?.kind === "order"))
      )
        continue;
      stack.push(child);
    }
  }
  return picked;
}
function order(nodes: Map<string, Entity>): Entity[] {
  return [...nodes.values()].sort((a, b) => ranks(a.key, b.key));
}
function validateParents(nodes: Map<string, Entity>) {
  const done = new Set<string>();
  for (const e of nodes.values()) {
    const path = new Set<string>();
    let cursor: Entity | undefined = e;
    while (cursor && !done.has(cursor.key)) {
      if (path.has(cursor.key)) fail("cyclic hierarchy");
      path.add(cursor.key);
      if (cursor.parent !== null && !nodes.has(cursor.parent))
        fail("missing parent");
      cursor = cursor.parent === null ? undefined : nodes.get(cursor.parent);
    }
    for (const k of path) done.add(k);
  }
}
function cut(e: Entity, chosen: Map<string, Entity>, source: string): Entity {
  const lost = e.parent !== null && !chosen.has(e.parent);
  const links = e.links.map((link) =>
    link.external || chosen.has(link.to) ? link : { ...link, external: source },
  );
  if (lost)
    links.push({ rel: "external-parent", to: e.parent!, external: source });
  return { ...e, parent: lost ? null : e.parent, links };
}
function inherited(e: Entity): Entity {
  let state = e.state;
  switch (e.kind) {
    case "effect":
      state =
        e.state === "settled" ||
        e.state === "cancelled" ||
        e.state === "historical"
          ? "historical"
          : "reconcile";
      break;
    case "lease":
    case "authority":
      state = "ungranted";
      break;
    case "budget":
      state = "unfunded";
      break;
    case "session":
      state = e.refs.length ? "portable" : "unavailable";
      break;
    case "workspace":
      state = "detached";
      break;
  }
  return state === undefined ? e : { ...e, state };
}
export function parsedSnapshot(input: unknown): Snapshot {
  const s = obj(input);
  fields(s, [
    "format",
    "source",
    "sourceId",
    "at",
    "root",
    "scope",
    "nativeCoverage",
    "entities",
    "digest",
  ]);
  if (
    s.format !== "sobol.org.snapshot.v1" ||
    (s.nativeCoverage !== "observed" && s.nativeCoverage !== "unavailable")
  )
    fail("unsupported snapshot");
  if (!("root" in s) || !("scope" in s)) fail("missing snapshot scope");
  const entities = arr(s.entities).map(parseEntity);
  const nodes = new Map(entities.map((e) => [e.key, e]));
  if (
    nodes.size !== entities.length ||
    new Set(entities.map((e) => e.origin)).size !== entities.length ||
    entities.some((e) => !e.origin)
  )
    fail("missing or duplicate origin");
  validateParents(nodes);
  const root = rootOf(s.root),
    scope = scopeOf(s.scope);
  if (root !== null && select(nodes, root, scope).size !== nodes.size)
    fail("snapshot outside scope");
  for (const e of nodes.values())
    if (e.links.some((l) => !nodes.has(l.to) && !l.external))
      fail("unmarked external link");
  const body = {
    format: "sobol.org.snapshot.v1" as const,
    source: token(s.source),
    sourceId: namespaceId(s.sourceId),
    at: integer(s.at),
    root,
    scope,
    nativeCoverage: s.nativeCoverage,
    entities: order(nodes),
  };
  if (digest(body) !== sha(s.digest)) fail("snapshot digest mismatch");
  return {
    ...body,
    nativeCoverage: s.nativeCoverage,
    digest: s.digest as string,
  };
}
type Point = {
  branch: string;
  namespace: string;
  at: number;
  root: string | null;
  scope: Scope;
  nativeCoverage: "observed" | "unavailable";
  observations: Entity[];
};
function* point(id: string): Program<Point> {
  const [p] = yield* sql(
    "SELECT p.*,b.namespace FROM sobol_org_points p JOIN sobol_org_branches b USING(branch) WHERE p.digest=?",
    sha(id),
  );
  if (!p) fail("unknown checkpoint");
  if (p.coverage !== "observed" && p.coverage !== "unavailable")
    fail("invalid native coverage");
  return {
    branch: token(p.branch),
    namespace: namespaceId(p.namespace),
    at: integer(p.at),
    root: rootOf(p.root),
    scope: scopeOf(p.scope),
    nativeCoverage: p.coverage,
    observations: arr(JSON.parse(String(p.observations))).map(parseEntity),
  };
}
function viewSnapshot(g: Graph, p: Point): Omit<Snapshot, "digest"> {
  const chosen = select(g.nodes, p.root, p.scope);
  for (const e of p.observations) {
    const prior = chosen.get(e.key);
    if (
      prior &&
      ((!e.key.startsWith("n.") &&
        !(e.kind === "workspace" && e.state === "unsealed")) ||
        prior.origin !== e.origin ||
        prior.kind !== e.kind)
    )
      fail("observation key collision");
    chosen.set(e.key, e);
  }
  return {
    format: "sobol.org.snapshot.v1",
    source: p.branch,
    sourceId: p.namespace,
    at: p.at,
    root: p.root,
    scope: p.scope,
    nativeCoverage: p.nativeCoverage,
    entities: order(chosen).map((e) => cut(e, chosen, p.namespace)),
  };
}
function* graph(branch: string, at?: number): Program<Graph> {
  const layers: {
    branch: string;
    namespace: string;
    at: number;
    base: Point | null;
    baseDigest: string | null;
  }[] = [];
  const visited = new Set<string>();
  let name = branch,
    revision = at;
  let imported: Graph["imported"] = null;
  let nodes = new Map<string, Entity>(),
    fences: Graph["fences"] = new Map();
  while (true) {
    if (visited.has(name)) fail("cyclic lineage");
    visited.add(name);
    const [b] = yield* sql(
      "SELECT namespace,base,imported FROM sobol_org_branches WHERE branch=?",
      name,
    );
    if (!b) fail("unknown branch");
    const latest = yield* head(name),
      n = revision === undefined ? latest : integer(revision);
    if (n > latest) fail("future revision");
    const base = b.base == null ? null : yield* point(String(b.base));
    layers.push({
      branch: name,
      namespace: namespaceId(b.namespace),
      at: n,
      base,
      baseDigest: b.base == null ? null : sha(b.base),
    });
    if (b.imported != null) {
      const [row] = yield* sql(
        "SELECT body FROM sobol_org_imports WHERE digest=?",
        sha(b.imported),
      );
      if (!row) fail("missing imported snapshot");
      const s = parsedSnapshot(JSON.parse(String(row.body)));
      if (s.digest !== b.imported) fail("import digest drift");
      imported = {
        checkpoint: s.digest,
        decisions: new Set(
          s.entities.filter((e) => e.kind === "acceptance").map(digest),
        ),
      };
      nodes = new Map(s.entities.map((e) => [e.key, inherited(e)]));
    }
    if (!base) break;
    name = base.branch;
    revision = base.at;
  }
  for (const layer of layers.reverse()) {
    if (layer.base) {
      const p = layer.base,
        s = viewSnapshot(
          {
            branch: p.branch,
            namespace: p.namespace,
            at: p.at,
            nodes,
            fences,
            imported,
          },
          p,
        );
      if (digest(s) !== layer.baseDigest) fail("fork base integrity failure");
      nodes = new Map(s.entities.map((e) => [e.key, inherited(e)]));
      fences = new Map();
    }
    const rows = yield* sql(
      `SELECT e.rev,e.kind,e.subject,e.value,v.body FROM sobol_org_events e
      LEFT JOIN sobol_org_versions v ON e.kind='put' AND v.digest=e.value WHERE e.branch=? AND e.rev<=? ORDER BY e.rev`,
      layer.branch,
      layer.at,
    );
    if (rows.length !== layer.at) fail("event gap");
    for (const [i, r] of rows.entries()) {
      if (r.rev !== i + 1) fail("event ordinal mismatch");
      if (r.kind === "put") {
        const e = parseEntity(JSON.parse(String(r.body)));
        if (digest(e) !== r.value || e.key !== r.subject)
          fail("entity version integrity failure");
        nodes.set(e.key, e);
      } else {
        const f = JSON.parse(String(r.value)) as {
          root: string | null;
          scope: Scope;
        };
        if (r.kind === "pause") fences.set(String(r.subject), f);
        else if (r.kind === "resume") fences.delete(String(r.subject));
        else fail("unknown fact");
      }
    }
  }
  return {
    branch,
    namespace: layers[layers.length - 1]!.namespace,
    at: layers[layers.length - 1]!.at,
    nodes,
    imported,
    fences,
  };
}
// Snapshot verification needs the immutable version before rendering instance links.
export { graph as historicalOrgGraph };

// The same imported version can appear in multiple independent restores and forks.
// The content seal authenticates bytes. A destination receipt authorizes one branch.
export function portableDecisionScope(
  g: Graph,
  version: string,
): string | null {
  return g.imported?.decisions.has(version) ? g.imported.checkpoint : null;
}

function render(g: Graph, root: string | null, scope: Scope) {
  const n = select(g.nodes, root, scope);
  return {
    branch: g.branch,
    namespace: g.namespace,
    at: g.at,
    entities: order(n).map((e) => {
      const c = cut(e, n, g.namespace);
      return {
        ...c,
        id: instanceId(g.namespace, c.key),
        parentId: c.parent === null ? null : instanceId(g.namespace, c.parent),
        links: c.links.map((l) => ({
          ...l,
          id: l.external ? null : instanceId(g.namespace, l.to),
          external: !!l.external,
          ...(l.external ? { source: l.external } : {}),
        })),
      };
    }),
    paused: [...g.fences.values()],
  };
}
function* continuousScope(
  g: Graph,
  root: string | null,
  scope: Scope,
  since: number,
): Program<boolean> {
  if (since > g.at) fail("invalid future pause boundary");
  const id = digest({ root, scope });
  if (!g.fences.has(id)) return false;
  const [event] = yield* sql(
    "SELECT rev,kind FROM sobol_org_events WHERE branch=? AND subject=? AND kind IN ('pause','resume') AND rev<=? ORDER BY rev DESC LIMIT 1",
    g.branch,
    id,
    g.at,
  );
  return event?.kind === "pause" && integer(event.rev) <= since;
}
// Apply the same native "self" membership used by admission to a complete Office snapshot.
export function pausedOrgMembers(g: Graph): Set<string> {
  const paused=new Set<string>();
  for(const fence of g.fences.values()){
    if(fence.root===null)return new Set(g.nodes.keys());
    for(const key of select(g.nodes,fence.root,fence.scope).keys())paused.add(key);
  }
  return paused;
}
function fenced(g: Graph, key: string): boolean {
  for (const f of g.fences.values())
    if (f.root === null || select(g.nodes, f.root, f.scope).has(key))
      return true;
  return false;
}
function* workspaceWatermark(
  work: string,
  generation: number,
): Program<{ count: number; value: string }> {
  const rows = yield* sql(
    "SELECT invocation_id,action_digest FROM sobol_tool_reservations WHERE work_order_id=? AND generation=? ORDER BY invocation_id",
    work,
    generation,
  );
  return {
    count: rows.length,
    value: digest([
      work,
      generation,
      rows.map((r) => [r.invocation_id, r.action_digest]),
    ]),
  };
}
function* nativeObservations(
  branch: string,
  nodes: Map<string, Entity>,
  includeUnpinned = false,
): Program<{ coverage: "observed" | "unavailable"; observations: Entity[] }> {
  const tables = yield* sql(
    "SELECT name FROM sqlite_schema WHERE type='table' AND name IN ('sobol_model_attempts','sobol_tool_reservations','sobol_bindings','sobol_plan_versions','sobol_plan_blobs')",
  );
  const installed = new Set(tables.map((t) => t.name));
  if (
    !installed.has("sobol_model_attempts") ||
    !installed.has("sobol_tool_reservations")
  )
    return { coverage: "unavailable", observations: [] };
  const observations: Entity[] = [];
  const orders = new Map<string, string>();
  for (const e of nodes.values())
    if (e.kind === "order") orders.set(instanceId(branch, e.key), e.key);
  const ids = [...orders.keys()];
  for (let offset = 0; offset < ids.length; offset += 500) {
    const group = ids.slice(offset, offset + 500),
      marks = group.map(() => "?").join(",");
    const rows = yield* sql(
      `SELECT work_order_id,'model' family,attempt_id item,state, generation FROM sobol_model_attempts WHERE work_order_id IN (${marks})
      UNION ALL SELECT work_order_id,'tool',invocation_id,'unknown', generation FROM sobol_tool_reservations WHERE work_order_id IN (${marks})`,
      ...group,
      ...group,
    );
    function observe(
      parent: string,
      kind: string,
      tag: string,
      identity: unknown,
      text: string,
      state: string,
    ) {
      const key = "n." + digest([branch, parent, tag, identity]).slice(0, 38);
      observations.push({
        key,
        origin: instanceId(branch, key),
        kind,
        parent,
        links: [],
        refs: [],
        text,
        state,
      });
    }
    for (const r of rows) {
      const parent = orders.get(String(r.work_order_id))!;
      const signature = digest([
        branch,
        parent,
        r.family,
        r.item,
        r.generation,
      ]);
      observe(
        parent,
        "effect",
        String(r.family),
        [r.item, r.generation],
        canonical({
          family: r.family,
          receiptDigest: signature,
          generation: r.generation,
        }),
        r.state === "settled" ? "settled" : "unknown",
      );
    }
    if (installed.has("sobol_bindings")) {
      const bindings = yield* sql(
        `SELECT work_order_id,generation,criteria_digest,artifact_digest,worker_id FROM sobol_bindings WHERE work_order_id IN (${marks})`,
        ...group,
      );
      for (const b of bindings) {
        const parent = orders.get(String(b.work_order_id))!;
        if (includeUnpinned) {
          const children = select(nodes, parent, "self");
          const watermark = yield* workspaceWatermark(
            String(b.work_order_id),
            integer(b.generation),
          );
          if (watermark.count) {
            for (const w of children.values()) {
              if (w.kind !== "workspace") continue;
              const tree = w.refs.find((ref) => ref.kind === "workspace-tree");
              if (!tree) continue;
              const proof = canonical({
                format: "sobol.workspace.seal.v1",
                work: String(b.work_order_id),
                generation: integer(b.generation),
                workerFingerprint: digest(sha(b.worker_id)),
                workspace: w.origin,
                tree: tree.oid,
                watermark: watermark.value,
              });
              const sealed = [...children.values()].some(
                (item) =>
                  item.kind === "decision" &&
                  item.key.startsWith("w.") &&
                  item.text === proof,
              );
              if (!sealed)
                observations.push({
                  ...w,
                  state: "unsealed",
                  refs: w.refs.map((ref) =>
                    ref.kind === "workspace-tree"
                      ? { kind: "workspace-baseline", oid: ref.oid }
                      : ref,
                  ),
                });
            }
          }
          for (const kind of ["workspace", "session"])
            if (![...children.values()].some((e) => e.kind === kind))
              observe(
                parent,
                kind,
                "unavailable-" + kind,
                b.generation,
                "No pinned portable state captured",
                "unavailable",
              );
        }
        observe(
          parent,
          "criteria",
          "native-criteria",
          b.generation,
          canonical({ sha256: sha(b.criteria_digest) }),
          "bound",
        );
        observe(
          parent,
          "artifact",
          "native-input",
          b.generation,
          canonical({ sha256: sha(b.artifact_digest) }),
          "input",
        );
      }
    }
    if (
      installed.has("sobol_plan_versions") &&
      installed.has("sobol_plan_blobs")
    ) {
      const plans = yield* sql(
        `SELECT v.work_order_id,v.generation,v.revision,v.digest,b.body FROM sobol_plan_versions v LEFT JOIN sobol_plan_blobs b USING(digest) WHERE v.work_order_id IN (${marks})`,
        ...group,
      );
      for (const p of plans) {
        const body = word(p.body, 1 << 20);
        if (createHash("sha256").update(body).digest("hex") !== sha(p.digest))
          fail("native plan content mismatch");
        const parent = orders.get(String(p.work_order_id))!;
        observe(
          parent,
          "plan",
          "native-plan",
          [p.generation, p.revision],
          canonical({
            generation: p.generation,
            revision: p.revision,
            orderOrigin: nodes.get(parent)!.origin,
            sha256: p.digest,
            plan: JSON.parse(body),
          }),
          "committed",
        );
      }
    }
  }
  return { coverage: "observed", observations };
}
function* append(
  branch: string,
  rev: number,
  kind: string,
  subject: string,
  value: string,
): Program<void> {
  yield* sql(
    "INSERT INTO sobol_org_events VALUES(?,?,?,?,?)",
    branch,
    rev,
    kind,
    subject,
    value,
  );
}
function possible(g: Graph, e: Entity, revoking = false, definitionMove = false) {
  const old = g.nodes.get(e.key);
  if (old && old.kind !== e.kind) fail("origin kind is immutable");
  if (
    !revoking &&
    (fenced(g, e.key) || (e.parent !== null && fenced(g, e.parent)))
  )
    fail("scope paused");
  if (old && old.parent !== e.parent) {
    const subtree = select(g.nodes, e.key, "subtree");
    if(definitionMove) {
      const moved=new Map(g.nodes).set(e.key,e);
      // Check the original hierarchy for cycles before traversing the update.
      if(e.parent!==null&&subtree.has(e.parent))fail("cyclic hierarchy");
      for(const fence of g.fences.values()){
        if(fence.root===null)continue;
        const before=select(g.nodes,fence.root,fence.scope),after=select(moved,fence.root,fence.scope);
        for(const key of subtree.keys())if(before.has(key)!==after.has(key))fail("nested scope paused");
      }
    } else {
      for (const f of g.fences.values())
        if (f.root === null || subtree.has(f.root)) fail("nested scope paused");
    }
  }
  if (e.parent !== null && !g.nodes.has(e.parent)) fail("missing parent");
  let parent = e.parent;
  while (parent !== null) {
    if (parent === e.key) fail("cyclic hierarchy");
    parent = g.nodes.get(parent)?.parent ?? null;
  }
}
const homeWitnessKey = (order: Entity) =>
  "n." + digest(["detached-home", order.origin]).slice(0, 38);

// A private checkpoint may cut the structural owner of an order. Its historical
// home is a read reference; the receiving branch still needs a new scoped grant.
export function detachedHome(nodes: Map<string, Entity>, order: Entity) {
  const e = nodes.get(homeWitnessKey(order));
  if (!e || e.state === "detached-home-disabled") return;
  let boundary: Entity | undefined = order;
  while (
    boundary &&
    !boundary.links.some((l) => l.rel === "external-parent" && l.external)
  ) {
    boundary =
      boundary.parent === null ? undefined : nodes.get(boundary.parent);
  }
  if (!boundary) return;
  if (
    e.kind !== "knowledge" ||
    e.parent !== order.key ||
    e.state !== "detached-home" ||
    !e.text ||
    e.refs.length !== 1 ||
    e.refs[0]?.kind !== "home" ||
    e.links.length !== 1
  )
    fail("invalid detached home evidence");
  const body = obj(JSON.parse(e.text)),
    link = e.links[0]!;
  if (
    body.format !== "sobol.detached-home.v1" ||
    body.orderOrigin !== order.origin ||
    typeof body.ownerOrigin !== "string" ||
    typeof link.external !== "string" ||
    link.rel !== "source-owner" ||
    body.ownerInstance !== instanceId(link.external, link.to) ||
    (body.model !== null && typeof body.model !== "string")
  )
    fail("invalid detached owner provenance");
  return {
    key: e.key,
    ref: e.refs[0],
    ownerOrigin: body.ownerOrigin,
    ownerInstance: String(body.ownerInstance),
    model: typeof body.model === "string" ? body.model : undefined,
  };
}

function homeBoundaryFacts(g: Graph, selection: Map<string, Entity>): Entity[] {
  const facts: Entity[] = [];
  for (const e of selection.values()) {
    if (e.kind !== "order") continue;
    let owner = e.parent === null ? undefined : g.nodes.get(e.parent);
    while (owner && owner.kind !== "matryoshka")
      owner = owner.parent === null ? undefined : g.nodes.get(owner.parent);
    if (!owner || selection.has(owner.key)) continue;
    const homes = owner.refs.filter((r) => r.kind === "home");
    const prior = g.nodes.get(homeWitnessKey(e));
    if (!homes.length) {
      if (prior)
        facts.push({
          ...prior,
          state: "detached-home-disabled",
          refs: [],
          links: [],
          text: "Owner detached its Git home",
        });
      continue;
    }
    if (homes.length !== 1) fail("ambiguous detached owner home");
    const key = homeWitnessKey(e);
    facts.push({
      key,
      origin: g.nodes.get(key)?.origin ?? instanceId(g.namespace, key),
      kind: "knowledge",
      state: "detached-home",
      parent: e.key,
      refs: homes,
      links: [{ rel: "source-owner", to: owner.key, external: g.namespace }],
      text: canonical({
        format: "sobol.detached-home.v1",
        ownerOrigin: owner.origin,
        ownerInstance: instanceId(g.namespace, owner.key),
        orderOrigin: e.origin,
        model: effectiveModel(g.nodes, e.key) ?? null,
      }),
    });
  }
  return facts;
}

function effectiveModel(
  nodes: Map<string, Entity>,
  key: string,
  change?: Entity,
) {
  let cursor = nodes.get(key),
    hasOwner = false;
  while (cursor) {
    if (cursor.key === change?.key) cursor = change;
    if (cursor.model) return cursor.model;
    if (cursor.kind === "matryoshka") hasOwner = true;
    cursor = cursor.parent === null ? undefined : nodes.get(cursor.parent);
  }
  const order = nodes.get(key);
  return !hasOwner && order?.kind === "order"
    ? detachedHome(nodes, order)?.model
    : undefined;
}
function* preserveBoundModel(g: Graph, e: Entity): Program<void> {
  const prior = g.nodes.get(e.key);
  if (!prior || (prior.parent === e.parent && prior.model === e.model)) return;
  if (
    !(yield* sql(
      "SELECT name FROM sqlite_schema WHERE name='sobol_bindings' AND type='table'",
    )).length
  )
    return;
  const changed = [...select(g.nodes, e.key, "subtree").values()]
    .filter(
      (order) =>
        order.kind === "order" &&
        effectiveModel(g.nodes, order.key) !==
          effectiveModel(g.nodes, order.key, e),
    )
    .map((order) => instanceId(g.namespace, order.key));
  for (let i = 0; i < changed.length; i += 500) {
    const group = changed.slice(i, i + 500);
    if (
      (yield* sql(
        `SELECT work_order_id FROM sobol_bindings WHERE work_order_id IN (${group.map(() => "?").join(",")}) LIMIT 1`,
        ...group,
      )).length
    )
      fail("bound model change requires a fresh execution lineage");
  }
}
function* save(
  g: Graph,
  input: Entity,
  externalOrigin = false,
  revoking = false,
  verifiedPublication = false,
  definitionMove = false,
) {
  const known = g.nodes.get(input.key);
  if (/^p\.[a-f0-9]{38}$/.test(input.key) && !verifiedPublication &&
        (input.state === "published" || known?.state === "published"))
    fail("immutable verified publication");
  const origin =
    known?.origin ??
    (externalOrigin ? input.origin : instanceId(g.namespace, input.key));
  if (!origin || (input.origin !== undefined && input.origin !== origin))
    fail("origin identity conflict");
  const e = { ...input, origin };
  if (known?.kind === "message" && canonical(e) !== canonical(known))
    fail("append a message correction with its own origin");
  possible(g, e, revoking, definitionMove);
  yield* preserveBoundModel(g, e);
  const hash = digest(e);
  yield* unique("versions", hash, canonical(e));
  yield* append(g.branch, g.at + 1, "put", e.key, hash);
  return {
    branch: g.branch,
    at: g.at + 1,
    key: e.key,
    id: instanceId(g.namespace, e.key),
    digest: hash,
  };
}
// A reserved native decision is versioned and copied by the existing checkpoint/fork machinery.
const officeConfigKey = "n." + digest(["sobol.office.branch-config.v1"]).slice(0, 38);
export type OfficeStrategy = { readonly id: string; readonly digest: string; readonly text: string };
export function officeConfiguration(g: Graph) {
  const e = g.nodes.get(officeConfigKey);
  if (!e) return undefined;
  if (e.kind !== "decision" || !e.text) fail("invalid branch configuration");
  const body = obj(JSON.parse(e.text));
  if (body.format !== "sobol.office.branch-config.v1") fail("invalid branch configuration");
  const raw = body.strategy == null ? undefined : obj(body.strategy);
  const strategy: OfficeStrategy | undefined = raw ? {
    id: word(raw.id, 192), digest: word(raw.digest, 71), text: word(raw.text, 16000),
  } : undefined;
  return { modelId: e.model, strategy };
}
export function* saveOfficeConfiguration(g: Graph, modelId?: string, strategy?: OfficeStrategy) {
  const prior = officeConfiguration(g);
  const model = modelId ?? prior?.modelId;
  const roots = [...g.nodes.values()].filter(e => e.parent === null && e.key !== officeConfigKey);
  const parent = g.nodes.get(officeConfigKey)?.parent ?? (roots.length === 1 ? roots[0]!.key : null);
  return yield* save(g, {
    key: officeConfigKey, kind: "decision", parent, links: [], refs: [],
    ...(model ? { model } : {}),
    text: canonical({ format: "sobol.office.branch-config.v1", strategy: strategy ?? prior?.strategy ?? null }),
  }, false, true);
}
// A preference belongs to one instance in one execution lineage. Never carry an
// executable override into a fork. Old bindings and their model evidence stay intact.
const profileKey = (g: Graph, key: string) =>
  "n." + digest(["sobol.office.profile.v1", g.namespace, key]).slice(0, 38);

export function* saveOfficeProfile(g: Graph, key: string, model: string, automatic=false) {
  if (g.nodes.get(key)?.kind !== "matryoshka" || !fenced(g, key) || !/^t3\.[a-f0-9]{64}$/.test(model))
    fail("invalid member profile");
  return yield* save(g, {
    key: profileKey(g,key), kind: "decision", parent: key, links: [], refs: [],
    text: canonical({ format: "sobol.office.profile.v1", model, ...(automatic ? {automatic:true} : {}) }),
  }, false, true);
}

export function officeMemberProfile(g: Graph, key: string) {
  let member = g.nodes.get(key);
  while (member && member.kind !== "matryoshka" && member.parent !== null)
    member = g.nodes.get(member.parent);
  if (member?.kind === "matryoshka") {
    const decision = g.nodes.get(profileKey(g, member.key));
    if (decision?.kind === "decision" && decision.parent === member.key && decision.text) {
      const body = obj(JSON.parse(decision.text));
      if (body.format === "sobol.office.profile.v1")
        return {memberKey:member.key,modelId:word(body.model,256),automatic:body.automatic===true};
    }
  }
}

export function inheritedOfficeModel(g: Graph, key: string) {
  return officeConfiguration(g)?.modelId ?? effectiveModel(g.nodes, key);
}

export function officeEntityModel(g: Graph, key: string) {
  const profile=officeMemberProfile(g,key);
  return profile && !profile.automatic ? profile.modelId : inheritedOfficeModel(g,key);
}

// A paused organization can receive new drafts without admitting runtime effects.
// Existing entities, model selection, budgets, leases and fences cannot be edited here.
export function* authorOfficeDraft(graph: Graph, entity: Entity) {
  if ((entity.kind !== "order" && entity.kind !== "criteria") || graph.nodes.has(entity.key)
      || !entity.parent || entity.model || entity.state || entity.refs.length || entity.origin
      || entity.links.some(link => link.external ||
        (link.rel==="assigned"?graph.nodes.get(link.to)?.kind!=="matryoshka":link.rel==="parent-order"?graph.nodes.get(link.to)?.kind!=="order":true)))
    fail("invalid new office draft");
  return yield* save(graph, parseEntity(entity), false, true);
}
// Author-only definitions are recognized by their versioned payload. This
// path cannot edit native observations, review decisions, model selections,
// external references, budget entries, leases or effect records.
export function* writeOfficeDefinition(g:Graph, entity:Entity) {
  const old=g.nodes.get(entity.key);
  if(!["organization","matryoshka","order","criteria","plan"].includes(entity.kind)
    || !entity.text?.startsWith('{"officeV1":') || (old && !old.text?.startsWith('{"officeV1":'))
    || entity.model!==old?.model || entity.state!==old?.state
    || canonical(entity.refs)!==canonical(old?.refs??[]) || entity.origin!==old?.origin)
    fail("unsupported office definition");
  return yield* save(g,parseEntity(entity),false,true,false,true);
}
export function* recordOfficeBudget(g:Graph,key:string,parent:string|null,body:string) {
  const known=g.nodes.get(key);
  if(!parent || (known && (known.kind!=="budget"||known.parent!==parent||known.state!=="funded"))
    || !body.startsWith('{"officeBudget":'))fail("invalid scoped budget");
  return yield* save(g,{key,kind:"budget",parent,state:"funded",text:body,links:[],refs:[]},false,true);
}
function* snapshotFor(checkpoint: string): Program<Snapshot> {
  const p = yield* point(checkpoint);
  const g = yield* graph(p.branch, p.at),
    s = viewSnapshot(g, p);
  if (digest(s) !== checkpoint) fail("checkpoint verification failed");
  return { ...s, digest: checkpoint };
}
type Reply = Record<string, unknown>;
function* approve(
  g: Graph,
  c: Record<string, unknown>,
  verifiedReceipt?: string,
): Program<Reply> {
  integer(c.expected);
  const key = token(c.key),
    item = g.nodes.get(token(c.result)),
    criteria = g.nodes.get(token(c.criteria));
  if (
    g.nodes.has(key) ||
    key.startsWith("n.") ||
    key.startsWith("d.") ||
    key.startsWith("m.") ||
    key.startsWith("w.")
  )
    fail("decision identity already allocated");
  if (
    item?.kind !== "artifact" ||
    !item.refs.length ||
    criteria?.kind !== "criteria" ||
    !criteria.refs.length
  )
    fail("versioned artifact and criteria required");
  const refs = parseEntity({
    key,
    kind: "acceptance",
    refs: [c.evidence],
  }).refs;
  if (refs[0]?.kind !== "evidence") fail("pinned decision evidence required");
  const mode = verifiedReceipt === undefined ? "owner" : "verified";
  const binding = {
    format: "sobol.org.acceptance.v1",
    mode,
    result: item.origin,
    artifactVersion: digest(item),
    artifactRefs: item.refs,
    criteria: criteria.origin,
    criteriaVersion: digest(criteria),
    criteriaRefs: criteria.refs,
    evidence: refs[0],
    ...(verifiedReceipt === undefined
      ? {}
      : { verifiedReceipt: sha(verifiedReceipt) }),
  };
  const decision: Entity = {
    key,
    kind: "acceptance",
    parent: item.parent,
    links: [
      { rel: "result", to: item.key },
      { rel: "criteria", to: criteria.key },
    ],
    refs,
    state: mode + "-accepted",
    text: canonical(binding),
  };
  const saved = yield* save(g, decision);
  yield* unique("approvals", saved.digest, canonical(binding));
  return { ...saved, decisionMode: mode };
}
export function* recordManagedPlan(g:Graph,order:string,generation:number,revision:number,sha256:string,plan:unknown) {
  const producer=g.nodes.get(order);
  if(!producer?.origin || producer.kind!=="order")fail("invalid managed plan producer");
  const key="n."+digest([g.branch,order,"native-plan",[generation,revision]]).slice(0,38);
  if(g.nodes.has(key))fail("immutable managed plan revision");
  return yield* save(g,{key,kind:"plan",parent:order,links:[],refs:[],state:"committed",
    text:canonical({generation,revision,orderOrigin:producer.origin,sha256,plan})});
}

/** Trusted stock T3 admission already verified all four pinned Git objects against the issued tuple. */
export function* recordManagedReviewDecision(g:Graph,cmd:{order:string;result:string;criteria:string;key:string;criteriaOid:string;inputOid:string;receiptOid:string},
  verdict:string,receiptDigest:string,managed:Record<string,unknown>){
  const item=g.nodes.get(cmd.result),criteria=g.nodes.get(cmd.criteria),key=token(cmd.key);
  if(g.nodes.has(key)||/^[nmdpwr]\./.test(key)||item?.kind!=="artifact"||!item.refs.some(r=>r.kind==="artifact")||
    criteria?.kind!=="criteria"||!g.nodes.has(cmd.order)||!["accepted","repair","blocked"].includes(verdict))fail("invalid managed review subject");
  const attachments=[{kind:"evidence",oid:cmd.receiptOid},{kind:"criteria",oid:cmd.criteriaOid},{kind:"input",oid:cmd.inputOid}];
  const links=[{rel:"result",to:item.key},{rel:"criteria",to:criteria.key}];
  if(verdict!=="accepted"){
    return yield* save(g,parseEntity({key,kind:"decision",parent:cmd.order,links,refs:attachments,state:verdict,text:"sha256:"+sha(receiptDigest)}),false,true);
  }
  const binding={format:"sobol.org.acceptance.v1",mode:"verified",result:item.origin,artifactVersion:digest(item),artifactRefs:item.refs,
    criteria:criteria.origin,criteriaVersion:digest(criteria),criteriaRefs:[attachments[1]],evidence:attachments[0],verifiedReceipt:sha(receiptDigest),managed};
  const saved=yield* save(g,parseEntity({key,kind:"acceptance",parent:cmd.order,links,refs:attachments,state:"verified-accepted",text:canonical(binding)}),false,true);
  yield* unique("approvals",saved.digest,canonical(binding));
  return saved;
}
export type AcceptedOrgBinding = {
  item: Entity;
  decision: Entity;
  proof: Record<string, unknown>;
  criteria: Entity;
};
export function* managedReviewAt(g:Graph,version:string,cut:number|null){
  const [receipt]=yield* sql(`SELECT r.reply FROM sobol_org_receipts r JOIN sobol_control_commits c
    ON c.principal='native-writer' AND c.request=r.request AND c.digest='sha256:'||r.digest
    WHERE c.branch=? AND c.operation='native.observe' AND (? IS NULL OR c.seq<=?)
      AND json_extract(r.reply,'$.namespace')=? AND json_extract(r.reply,'$.checkpoint')=?
      AND json_extract(r.reply,'$.digest')=? AND json_type(r.reply,'$.envelope.sourceReceiptOid')='text'
    ORDER BY c.seq LIMIT 1`,g.branch,cut,cut,g.namespace,g.imported!.checkpoint,version);
  return receipt;
}

export function* acceptedBinding(
  source: Graph,
  key: string,
  selected: string,
  cut: number|null = null,
): Program<AcceptedOrgBinding> {
  const item = source.nodes.get(key);
  const decision = source.nodes.get(selected);
  if (
    !item ||
    item.kind !== "artifact" ||
    !item.refs.length ||
    decision?.kind !== "acceptance" ||
    !decision.text
  )
    fail("accepted immutable artifact and its decision required");
  const [seal] = yield* sql(
    "SELECT body FROM sobol_org_approvals WHERE digest=?",
    digest(decision),
  );
  if (!seal || seal.body !== decision.text)
    fail("unattested decision on this installation");
  const proof = obj(JSON.parse(decision.text));
  const imported = portableDecisionScope(source, digest(decision));
  if (proof.mode === "verified" && imported !== null) {
    const [local] = proof.managed!==undefined ? [yield* managedReviewAt(source,digest(decision),cut)] : yield* sql(
      `SELECT 1 FROM sobol_org_receipts WHERE request GLOB 'sobol.reattest:*'
         AND json_extract(reply,'$.format')='sobol.portable-review-reattest.v1'
         AND json_extract(reply,'$.namespace')=? AND json_extract(reply,'$.checkpoint')=?
         AND json_extract(reply,'$.digest')=? LIMIT 1`,
      source.namespace,
      imported,
      digest(decision),
    );
    if (!local) fail("verified result requires reattestation for this branch");
  }
  const criteriaLink = decision.links.find(
    (l) => l.rel === "criteria" && !l.external,
  );
  const criteria = criteriaLink ? source.nodes.get(criteriaLink.to) : undefined;
  if (
    proof.format !== "sobol.org.acceptance.v1" ||
    proof.result !== item.origin ||
    proof.artifactVersion !== digest(item) ||
    !criteria ||
    proof.criteria !== criteria.origin ||
    proof.criteriaVersion !== digest(criteria)
  )
    fail("stale decision binding");
  return { item, decision, proof, criteria };
}
// Record a human/delegated disposition in the existing immutable organization
// event stream. This can settle an inherited effect only when a locally
// verified independent review binds a witness artifact to this exact version.
export function* retainOfficeDecision(
  g: Graph,
  subjectKey: string,
  key: string,
  body: { format: string; request: string; decision: "approved" | "rejected" | "deferred"; at: number; evidenceRefs: ReadonlyArray<{id:string;digest:string}> },
  evidenceKeys: ReadonlyArray<string>,
) {
  const subject = g.nodes.get(subjectKey);
  if (!subject || g.nodes.has(key) || !/^d\.[a-f0-9]{38}$/u.test(key) || body.at !== g.at + 1) {
    fail("invalid owner decision coordinates");
  }
  const evidence = evidenceKeys.map(k=>g.nodes.get(k)!);
  let settled: "settled" | "cancelled" | undefined;
  let witness: Entity | undefined;
  if (subject.kind === "effect" && body.decision === "approved") {
    if (subject.state !== "reconcile") return null;
    const external=evidence.find(e=>e?.kind==="knowledge" && e.parent===subject.key && e.state==="verified" && e.key.startsWith("n."));
    if(external){
      const request="sobol.effectEvidence:"+digest([g.namespace,subject.origin,"sha256:"+digest(subject)]);
      const [row]=yield* sql("SELECT reply FROM sobol_org_receipts WHERE request=?",request);
      if(!row)return null;
      const registered=obj(JSON.parse(String(row.reply)));
      if(registered.format!=="sobol.local-effect-evidence.v1" || registered.namespace!==g.namespace ||
         registered.branch!==g.branch || registered.version!==digest(external))return null;
      const outcome=obj(obj(registered.verified).body).outcome;
      if(outcome!=="applied" && outcome!=="not_applied")return null;
      witness=external;
      settled=outcome==="applied"?"settled":"cancelled";
    } else {
      const review = evidence.find(e=>e?.kind === "acceptance" && e.state === "verified-accepted");
      witness = evidence.find(e=>e?.kind === "artifact" && review?.links.some(l=>!l.external && l.rel === "result" && l.to === e.key));
      if (!review || !witness?.text) return null;
      let observed: Record<string,unknown>;
      try { observed = obj(JSON.parse(witness.text)); } catch { return null; }
      if (observed.format !== "sobol.external-effect.observation.v1" || observed.effectOrigin !== subject.origin ||
        observed.effectDigest !== "sha256:"+digest(subject) || !["applied","not_applied"].includes(String(observed.outcome))) return null;
      // Fail closed if the portable proof was never re-attested on this receiver.
      try {
        const verified = yield* acceptedBinding(g,witness.key,review.key);
        if (verified.proof.mode !== "verified") return null;
      } catch (error) {
        if (error instanceof Error && ["unattested decision on this installation","verified result requires reattestation for this branch","stale decision binding","accepted immutable artifact and its decision required"].includes(error.message)) return null;
        throw error;
      }
      settled = observed.outcome === "applied" ? "settled" : "cancelled";
    }
  }
  const entry = yield* save(g,parseEntity({key,kind:"decision",parent:subjectKey,state:body.decision,
    text:canonical(body),links:evidence.map(e=>({rel:"evidence",to:e.key})),refs:[]}),false,true);
  if (!settled || !witness) return entry;
  const next = yield* graph(g.branch,entry.at);
  const updated = yield* save(next,parseEntity({...subject,state:settled,refs:witness.refs}),false,true);
  return {...entry,at:updated.at};
}



// A publication is a new fact in the target. Its only Git payload is the selected
// result blob. Native links stay qualified to the source, including its verifier.
export function* publishOfficeArtifact(
  target: Graph, source: Graph, resultKey: string, decisionKey: string, targetParent: string | null,
  provenance: {artifactDigest:string; acceptanceDigest:string; criteriaDigest:string; criteriaRevision:number; sourceCommitSeq:number},
) {
  const {item,decision,criteria,proof} = yield* acceptedBinding(source,resultKey,decisionKey,provenance.sourceCommitSeq);
  if (proof.mode !== "verified" || !item.origin || !decision.origin || !criteria.origin)
    fail("independent verified result required");
  const data = item.refs.filter(ref=>ref.kind === "artifact");
  if (data.length !== 1) fail("ambiguous result content");
  if (target.branch === source.branch) fail("transfer requires distinct branches");
  const collision = target.nodes.get(resultKey);
  if (collision && (collision.origin !== item.origin || canonical(collision.refs)!==canonical(item.refs)))
    fail("target result conflict");
  let producer = item.parent ? source.nodes.get(item.parent) : undefined;
  while (producer && producer.kind !== "order") producer = producer.parent ? source.nodes.get(producer.parent) : undefined;
  if (!producer) fail("verified producer order is unavailable");
  const key = "p." + digest([source.namespace,item.origin,targetParent]).slice(0,38);
  const body = {format:"sobol.office.publication.v1",sourceBranch:source.branch,sourceNamespace:source.namespace,
    sourceRevision:source.at,sourceOrigin:item.origin,sourceProducerWorkOrderId:instanceId(source.namespace,producer.key),
    decisionOrigin:decision.origin,criteriaOrigin:criteria.origin,...provenance};
  const projected:Entity = {key, kind:"artifact", parent:targetParent, refs:[data[0]!],links:[
    {rel:"published-from",to:item.key,external:source.namespace},
    {rel:"source-acceptance",to:decision.key,external:source.namespace},
    {rel:"source-criteria",to:criteria.key,external:source.namespace},
  ],state:"published",text:canonical(body)};
  const current=target.nodes.get(key);
  if (current) {
    if (canonical({...projected,origin:current.origin})!==canonical(current)) fail("target result conflict");
    return {at:target.at,key,id:instanceId(target.namespace,key),digest:digest(current)};
  }
  return yield* save(target,parseEntity(projected),false,true,true);
}

export function* recordParentAgreement(
  branch: string,
  expected: number,
  entity: unknown,
): Program<Reply> {
  const g = yield* graph(branch),
    e = parseEntity(entity);
  if (
    g.at !== expected ||
    e.kind !== "decision" ||
    e.state !== "agreed" ||
    !/^d\.[0-9a-f]{38}$/.test(e.key) ||
    g.nodes.has(e.key) ||
    !e.parent ||
    g.nodes.get(e.parent)?.kind !== "order"
  )
    fail("invalid or finalized parent agreement");
  return yield* save(g, e);
}
// Persist the canonical snapshot identity for this exact graph revision.
// A historical request never samples present-day sessions, tools or workers.
function* retainOrganizationPoint(g: Graph, p: Point): Program<Reply> {
  const body = viewSnapshot(g, p);
  const checkpoint = digest(body);
  const existing = yield* sql("SELECT digest FROM sobol_org_points WHERE digest=?", checkpoint);
  if (existing.length === 0) {
    yield* sql(
      "INSERT INTO sobol_org_points(digest,branch,at,root,scope,coverage,observations) VALUES(?,?,?,?,?,?,?)",
      checkpoint, p.branch, p.at, p.root, p.scope, p.nativeCoverage, canonical(p.observations),
    );
  }
  return { branch: p.branch, at: p.at, checkpoint, entities: body.entities.length, nativeCoverage: p.nativeCoverage };
}

// Called inside the native attempt writer, or after its terminal workspace was
// observed twice and pinned by the host. Only this issuer can attach the bytes.
// The portable workspace survives re-identification. A staged tree is not an execution.
export const nativeDispatched = "sobol.native-workspace.dispatched.v1";
export const officeFileKey=(order:string,name:string,oid:string,input=false)=>(input?"i.":"r.")+digest([order,name,oid]).slice(0,38);
export function* recordNativeOrderWorkspace(g:Graph,order:string,workspace:string,tree?:string,files:readonly {name:string;oid:string;digest?:string;reviewInput?:boolean}[]=[],input=false){
  if(g.nodes.get(order)?.kind!=="order" || (tree!==undefined&&!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(tree)))fail("invalid native work order workspace");
  const prior=g.nodes.get(workspace);
  if(prior && (prior.kind!=="workspace" || prior.parent!==order))fail("native work order workspace conflict");
  const ws:Entity={...prior,key:workspace,kind:"workspace",parent:order,links:prior?.links??[],
    ...(input ? {} : {text:nativeDispatched}),
    refs:tree?[{kind:"workspace-tree",oid:tree}]:[],state:tree?"sealed":"unsealed"};
  let current=g;
  if(!prior || canonical(ws)!==canonical(prior)){
    const point=yield* save(current,ws,false,true);
    current=yield* graph(g.branch,point.at);
  }
  for(const file of files){
    if((!input&&!file.name.startsWith("results/"))||!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(file.oid))fail("invalid native result file");
    const key=officeFileKey(order,file.name,file.oid,input);
    const artifact:Entity={key,kind:"artifact",parent:order,links:[],refs:[{kind:"artifact",oid:file.oid}],state:input?"input":"produced",
      text:JSON.stringify({officeV1:{title:Array.from(file.name).slice(0,160).join(""),path:file.name,role:input?"input":"result",...(input?{digest:file.digest??null,reviewInput:!!file.reviewInput}:{})}})};
    const known=current.nodes.get(key);
    if(known){
      if(canonical({...artifact,origin:known.origin})!==canonical(known))fail("conflicting native result artifact");
      continue;
    }
    const point=yield* save(current,artifact,false,true);
    current=yield* graph(g.branch,point.at);
  }
  return current.at;
}

export type NativeExternalEffect = {format:"sobol.native-tool-effect.v1";operationId:string;actionDigest:string;
  workOrderId:string;threadId:string;runId:string;attemptId:string;generation:number;providerThreadId:string;turnItemId:string;nativeItemId:string|null};
export function* recordNativeExternalEffect(g:Graph, order:string, observation:NativeExternalEffect) {
  if (g.nodes.get(order)?.kind!=="order" || instanceId(g.namespace,order)!==observation.workOrderId) fail("external effect has no bound work order");
  const key="n."+digest(["external",g.namespace,order,observation.attemptId,observation.turnItemId]).slice(0,38);
  const prior=g.nodes.get(key);
  // The first observed invocation establishes an unresolved fact. A late
  // terminal tool result cannot settle a remote effect or reopen a decision.
  if (prior) {
    const earlier=prior.text ? obj(JSON.parse(prior.text)) : {};
    if (prior.kind!=="effect" || prior.parent!==order ||
        canonical({...earlier,nativeItemId:null})!==canonical({...observation,nativeItemId:null}) ||
        (earlier.nativeItemId && observation.nativeItemId && earlier.nativeItemId!==observation.nativeItemId))
      fail("conflicting native external effect");
    return;
  }
  yield* save(g,{key,kind:"effect",parent:order,state:"unknown",text:canonical(observation),refs:[],links:[]},false,true);
}

export function* retainExternalObservation(g:Graph,effect:string,request:string,verified:object){
  const key="n."+digest(["external-witness",request]).slice(0,38);
  if(g.nodes.has(key))fail("external witness already exists");
  return yield* save(g,{key,kind:"knowledge",parent:effect,state:"verified",refs:[],links:[],
    text:canonical({format:"sobol.local-effect-evidence.v1",verified})},false,true);
}

export function* retainHistoricalOfficePoint(g: Graph, root: string | null, scope: Scope) {
  return yield* retainOrganizationPoint(g, {
    branch: g.branch, namespace: g.namespace, at: g.at, root, scope,
    nativeCoverage: "unavailable", observations: [],
  });
}

function* mutate(
  op: string,
  c: Record<string, unknown>,
  branch: string,
  verifiedReceipt?: string,
): Program<Reply> {
  if (op === "fork" || op === "restore") {
    if (
      (yield* sql(
        "SELECT branch FROM sobol_org_branches WHERE branch=?",
        branch,
      )).length
    )
      fail("branch already exists");
    let base: string | null = null,
      imported: string | null = null;
    if (op === "fork") {
      base = sha(c.checkpoint);
      yield* point(base);
    } else {
      const s = parsedSnapshot(c.snapshot);
      imported = s.digest;
      yield* unique("imports", s.digest, canonical(s));
    }
    const [row] = yield* sql(
      "INSERT INTO sobol_org_branches(branch,base,imported) VALUES(?,?,?) RETURNING namespace",
      branch,
      base,
      imported,
    );
    return {
      branch,
      namespace: namespaceId(row?.namespace),
      at: 0,
      checkpoint: base ?? imported,
    };
  }
  const g = yield* graph(branch);
  if (c.expected !== undefined && integer(c.expected) !== g.at)
    fail("stale target revision");
  if (op === "put") {
    integer(c.expected);
    const e = parseEntity(c.entity);
    if (
      e.key.startsWith("n.") ||
      e.key.startsWith("d.") ||
      e.key.startsWith("m.") ||
      e.key.startsWith("w.")
    )
      fail("native evidence is immutable");
    if (
      e.kind === "acceptance" &&
      ["owner-accepted", "verified-accepted"].includes(e.state ?? "")
    )
      fail("use an explicit acceptance decision");
    const prior = g.nodes.get(e.key);
    if (
      prior?.kind === "acceptance" &&
      ["owner-accepted", "verified-accepted"].includes(prior.state ?? "")
    )
      fail("immutable acceptance decision");
    if (
      prior?.kind === "effect" &&
      prior.state === "reconcile" &&
      canonical(e) !== canonical(prior)
    )
      fail("use evidenced reconciliation");
    return yield* save(g, e);
  }
  if (op === "accept") return yield* approve(g, c, verifiedReceipt);
  const root = rootOf(c.root),
    scope = scopeOf(c.scope);
  if (root !== null && !g.nodes.has(root)) fail("unknown scope root");
  if (root === null && scope === "self")
    fail("self requires an explicit scope root");
  if (op === "pause" || op === "resume") {
    if (
      op === "resume" &&
      c.fenceAt !== undefined &&
      !(yield* continuousScope(g, root, scope, integer(c.fenceAt)))
    )
      fail("resume pause was interrupted");
    const f = { root, scope },
      id = digest(f);
    if ((op === "pause") === g.fences.has(id))
      return { branch, at: g.at, root, scope, paused: op === "pause" };
    yield* append(branch, g.at + 1, op, id, canonical(f));
    return { branch, at: g.at + 1, root, scope, paused: op === "pause" };
  }
  if (op === "checkpoint") {
    const selection = select(g.nodes, root, scope);
    const n = yield* nativeObservations(g.namespace, selection, true);
    const cutsOwner = root !== null && g.nodes.get(root)?.kind !== "matryoshka";
    const retained = cutsOwner
      ? [...n.observations, ...homeBoundaryFacts(g, selection)]
      : n.observations;
    const p: Point = {
      branch,
      namespace: g.namespace,
      at: g.at,
      root,
      scope,
      // Facts already persisted at this revision can be recovered from the immutable branch stream.
      observations: retained.filter((e) => {
        const known = g.nodes.get(e.key);
        return !known || canonical(known) !== canonical(e);
      }),
      nativeCoverage: n.coverage,
    };
    return yield* retainOrganizationPoint(g, p);
  }
  if (op === "repin") {
    integer(c.expected);
    const prior = g.nodes.get(token(c.key));
    if (!prior || prior.kind !== "workspace" || prior.state !== "detached")
      fail("only a detached workspace accepts an immutable tree");
    const e = parseEntity({ ...prior, refs: [c.ref] });
    if (e.refs[0]?.kind !== "workspace-tree")
      fail("pinned workspace-tree required");
    let owner: Entity | undefined = e;
    while (owner && owner.kind !== "order")
      owner = owner.parent === null ? undefined : g.nodes.get(owner.parent);
    if (
      owner &&
      (yield* sql(
        "SELECT name FROM sqlite_schema WHERE name='sobol_bindings' AND type='table'",
      )).length &&
      (yield* sql(
        "SELECT 1 FROM sobol_bindings WHERE work_order_id=?",
        instanceId(g.namespace, owner.key),
      )).length
    )
      fail("workspace already bound");
    return yield* save(g, e);
  }
  if (op === "reconcile") {
    integer(c.expected);
    const key = token(c.key),
      prior = g.nodes.get(key);
    if (prior?.kind !== "effect" || prior.state !== "reconcile")
      fail("only unresolved inherited effects can be reconciled");
    // Portable production recovery requires the independently verified, scope-bound
    // observation consumed by decision.record. A raw object ref cannot establish its outcome.
    if ((yield* sql("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='sobol_control_restores'")).length &&
      (yield* sql("SELECT 1 FROM sobol_control_restores WHERE branch=?",branch)).length)
      fail("portable recovery requires a verified effect decision");
    if (c.state !== "settled" && c.state !== "cancelled")
      fail("invalid reconciliation outcome");
    const e = parseEntity({ ...prior, refs: c.refs, state: c.state });
    if (!e.refs.length) fail("immutable reconciliation evidence required");
    return yield* save(g, e);
  }
  if (op === "transfer") {
    integer(c.expected);
    const from = token(c.from),
      source = yield* graph(from);
    if (integer(c.sourceAt) !== source.at) fail("stale source revision");
    if (from === branch) fail("transfer requires distinct branches");
    const key = token(c.key);
    const { item, decision, proof } = yield* acceptedBinding(
      source,
      key,
      token(c.decision),
    );
    // Results cross as publications. Keep links qualified to their source. They cannot enroll
    // another order or obligation or make a coincidentally named target into a dependency.
    const chosen = new Map([[key, item]]),
      copy = cut(item, chosen, source.namespace);
    const existing = g.nodes.get(key);
    if (
      existing &&
      canonical(existing) !== canonical(copy) &&
      canonical(existing) !== canonical(item)
    )
      fail("target result conflict");
    const saved = existing
      ? {
          branch,
          at: g.at,
          key,
          id: instanceId(g.namespace, key),
          digest: digest(existing),
        }
      : yield* save(g, copy, true);
    return {
      ...saved,
      from,
      sourceAt: source.at,
      sourceDigest: digest(item),
      decision: decision.key,
      decisionMode: proof.mode,
      decisionDigest: digest(decision),
    };
  }
  return fail("unsupported mutation");
}
const commands: Record<string, string[]> = {
  catalog: ["branch"],
  init: ["branch"],
  put: ["branch", "request", "expected", "entity"],
  view: ["branch", "at", "root", "scope", "fenceAt"],
  replay: ["branch", "at", "root", "scope"],
  pause: ["branch", "request", "expected", "root", "scope"],
  resume: ["branch", "request", "expected", "root", "scope", "fenceAt"],
  checkpoint: ["branch", "request", "expected", "root", "scope"],
  fork: ["branch", "request", "checkpoint"],
  export: ["checkpoint"],
  restore: ["branch", "request", "snapshot"],
  compare: ["branch", "other", "at", "otherAt"],
  accept: [
    "branch",
    "request",
    "expected",
    "key",
    "result",
    "criteria",
    "evidence",
  ],
  transfer: [
    "branch",
    "request",
    "expected",
    "from",
    "sourceAt",
    "key",
    "decision",
  ],
  repin: ["branch", "request", "expected", "key", "ref"],
  reconcile: ["branch", "request", "expected", "key", "state", "refs"],
};
function* commandsProgram(
  input: unknown,
  verifiedReceipt?: string,
): Program<Reply> {
  const c = obj(input),
    op = token(c.op),
    accepted = Object.hasOwn(commands, op) ? commands[op] : undefined;
  if (!accepted) fail("unsupported operation");
  fields(c, ["op", ...accepted]);
  if (op === "catalog") {
    const branches = yield* sql(
      "SELECT b.branch,COALESCE((SELECT MAX(e.rev) FROM sobol_org_events e WHERE e.branch=b.branch),0) AS at FROM sobol_org_branches b ORDER BY b.branch",
    );
    const points =
      c.branch === undefined
        ? []
        : yield* sql(
            "SELECT digest AS checkpoint,branch,at,root,scope FROM sobol_org_points WHERE branch=? ORDER BY at DESC,digest",
            token(c.branch),
          );
    return { branches, points };
  }
  if (op === "export") return yield* snapshotFor(sha(c.checkpoint));
  const branch = token(c.branch);
  if (op === "init") {
    const [known] = yield* sql(
      "SELECT namespace,base,imported FROM sobol_org_branches WHERE branch=?",
      branch,
    );
    if (known && (known.base != null || known.imported != null))
      fail("branch already has an origin");
    const row =
      known ??
      (yield* sql(
        "INSERT INTO sobol_org_branches(branch,base,imported) VALUES(?,NULL,NULL) RETURNING namespace",
        branch,
      ))[0];
    return { branch, namespace: namespaceId(row?.namespace), at: 0 };
  }
  if (op === "view" || op === "replay" || op === "compare") {
    const g = yield* graph(
      branch,
      c.at === undefined ? undefined : integer(c.at),
    );
    if (op === "compare") {
      const other = yield* graph(
        token(c.other),
        c.otherAt === undefined ? undefined : integer(c.otherAt),
      );
      const added: string[] = [],
        removed: string[] = [],
        changed: string[] = [];
      for (const key of [
        ...new Set([...g.nodes.keys(), ...other.nodes.keys()]),
      ].sort(ranks)) {
        const a = g.nodes.get(key),
          b = other.nodes.get(key);
        if (!a) added.push(key);
        else if (!b) removed.push(key);
        else if (a.origin !== b.origin) {
          added.push(key);
          removed.push(key);
        } else if (canonical(a) !== canonical(b)) changed.push(key);
      }
      return {
        branch,
        other: other.branch,
        at: g.at,
        otherAt: other.at,
        added,
        removed,
        changed,
      };
    }
    const root = rootOf(c.root),
      scope = scopeOf(c.scope),
      view = render(g, root, scope);
    return c.fenceAt === undefined
      ? view
      : {
          ...view,
          fenceContinuous: yield* continuousScope(
            g,
            root,
            scope,
            integer(c.fenceAt),
          ),
        };
  }
  if (typeof c.request === "string" && c.request.startsWith("sobol.reattest:"))
    fail("reserved portable review receipt");
  const request = token(c.request, 160),
    commandDigest =
      verifiedReceipt === undefined
        ? digest(c)
        : digest([c, "verified", verifiedReceipt]);
  const [prior] = yield* sql(
    "SELECT digest,reply FROM sobol_org_receipts WHERE request=?",
    request,
  );
  if (prior) {
    if (prior.digest !== commandDigest)
      fail("request id reused with different command");
    return obj(JSON.parse(String(prior.reply)));
  }
  const reply = yield* mutate(op, c, branch, verifiedReceipt);
  yield* sql(
    "INSERT INTO sobol_org_receipts VALUES(?,?,?)",
    request,
    commandDigest,
    canonical(reply),
  );
  return reply;
}
// Trusted host entry only. Caller verifies stopped worker, frozen bytes, Git tree and attestation
// before entering this T3 transaction. The native generation and tool watermark are checked here.
export function* recordOrgSealProgram(input: unknown): Program<Reply> {
  const c = obj(input);
  fields(c, [
    "op",
    "branch",
    "order",
    "workspace",
    "expected",
    "request",
    "ref",
    "observedWorker",
    "generation",
  ]);
  if (c.op !== "seal") fail("seal command required");
  const branch = token(c.branch),
    orderKey = token(c.order),
    workspaceKey = token(c.workspace),
    request = token(c.request, 160),
    generation = integer(c.generation);
  const commandDigest = digest(c),
    worker = sha(c.observedWorker);
  const [prior] = yield* sql(
    "SELECT digest,reply FROM sobol_org_receipts WHERE request=?",
    request,
  );
  if (prior) {
    if (prior.digest !== commandDigest) fail("seal request conflict");
    return obj(JSON.parse(String(prior.reply)));
  }
  const g = yield* graph(branch),
    o = g.nodes.get(orderKey);
  const floor = integer(c.expected);
  if (o?.kind !== "order" || !fenced(g, orderKey) || floor > g.at)
    fail("seal requires the paused order");
  // Unrelated branches of this tree can progress during the host's two scans. An uninterrupted
  // fence covering this order at both ends is the relevant boundary, even if resumed then repaused.
  const before = floor === g.at ? g : yield* graph(branch, floor);
  const resumed = new Set(
    (yield* sql(
      "SELECT DISTINCT subject FROM sobol_org_events WHERE branch=? AND rev>? AND kind='resume'",
      branch,
      floor,
    )).map((e) => String(e.subject)),
  );
  const covers = (v: Graph, f: { root: string | null; scope: Scope }) =>
    f.root === null || select(v.nodes, f.root, f.scope).has(orderKey);
  const continuous = [...before.fences].some(
    ([id, f]) =>
      g.fences.has(id) && !resumed.has(id) && covers(before, f) && covers(g, f),
  );
  if (!continuous) fail("seal pause was interrupted");
  const work = instanceId(g.namespace, orderKey),
    [binding] = yield* sql(
      "SELECT worker_id,generation FROM sobol_bindings WHERE work_order_id=?",
      work,
    );
  if (
    !binding ||
    binding.worker_id !== worker ||
    binding.generation !== generation
  )
    fail("seal native binding mismatch");
  const children = select(g.nodes, orderKey, "self"),
    existing = children.get(workspaceKey);
  if (
    existing?.kind !== "workspace" &&
    (g.nodes.has(workspaceKey) || /^[ndw]\./.test(workspaceKey))
  )
    fail("invalid workspace identity");
  if (
    [...children.values()].some(
      (e) => e.kind === "workspace" && e.key !== workspaceKey,
    )
  )
    fail("ambiguous sealed workspace");
  const ws = parseEntity({
    ...existing,
    key: workspaceKey,
    kind: "workspace",
    parent: existing?.parent ?? orderKey,
    refs: [c.ref],
    state: "sealed",
  });
  if (ws.refs[0]?.kind !== "workspace-tree")
    fail("exact workspace tree required");
  const stored = yield* save(g, ws, false, true);
  const watermark = yield* workspaceWatermark(work, generation);
  const origin = existing?.origin ?? instanceId(g.namespace, ws.key);
  const proof = canonical({
    format: "sobol.workspace.seal.v1",
    work,
    generation,
    workerFingerprint: digest(worker),
    workspace: origin,
    tree: ws.refs[0].oid,
    watermark: watermark.value,
  });
  const key = "w." + digest([request, proof]).slice(0, 38);
  if (g.nodes.has(key)) fail("seal receipt collision");
  const evidence = yield* save(
    { ...g, at: integer(stored.at) },
    {
      key,
      kind: "decision",
      parent: orderKey,
      links: [{ rel: "seals-workspace", to: workspaceKey }],
      refs: [],
      state: "sealed",
      text: proof,
    },
    false,
    true,
  );
  const point = yield* mutate(
    "checkpoint",
    { root: orderKey, scope: "self", expected: evidence.at },
    branch,
  );
  const reply = {
    branch,
    at: evidence.at,
    checkpoint: point.checkpoint,
    workspace: workspaceKey,
    tree: ws.refs[0].oid,
    watermark: watermark.value,
    observedTools: watermark.count,
  };
  yield* sql(
    "INSERT INTO sobol_org_receipts VALUES(?,?,?)",
    request,
    commandDigest,
    canonical(reply),
  );
  return reply;
}
// The private escrow projection and this retained scoped fact commit on the same writer.
export function* recordOrgDelegationFact(
  branch: string,
  expected: number,
  entity: unknown,
  prepareRootFunding = false,
): Program<Reply> {
  const g = yield* graph(token(branch)),
    e = parseEntity(entity);
  if (
    g.at !== expected ||
    !/^d\.[0-9a-f]{38}$/.test(e.key) ||
    g.nodes.has(e.key) ||
    e.kind !== "obligation" ||
    !e.parent ||
    g.nodes.get(e.parent)?.kind !== "order" ||
    !["enrolled", "closed"].includes(e.state ?? "")
  )
    fail("invalid delegation fact");
  // An explicitly funded root escrow may be provisioned before the first
  // native activation. Publishing its retained envelope does not lift any fence.
  if (prepareRootFunding && (e.state !== "enrolled" || e.links.length !== 0))
    fail("invalid root funding fact");
  return yield* save(g, e, false, e.state === "closed" || prepareRootFunding);
}
export function* orgProgram(input: unknown): Program<Reply> {
  return yield* commandsProgram(input);
}
export function* recordOrgDecisionProgram(
  input: unknown,
  verifiedReceiptDigest: string,
): Program<Reply> {
  if (obj(input).op !== "accept")
    fail("only a verified acceptance is supported here");
  return yield* commandsProgram(input, sha(verifiedReceiptDigest));
}
export type OrgAdmission = {
  strategy?: OfficeStrategy;
  automatic?: true;
  tracked: boolean;
  allowed: boolean;
  branch?: string;
  key?: string;
  model?: string;
  reason?: string;
};
export function parseInstanceId(
  id: string,
): { namespace: string; key: string } | null {
  const parts = id.split(".");
  if (parts.length !== 3) return null;
  const ns = Buffer.from(parts[1]!, "base64url").toString("hex"),
    key = Buffer.from(parts[2]!, "base64url").toString();
  if (
    !/^[a-f0-9]{32}$/.test(ns) ||
    !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,39}$/.test(key) ||
    instanceId(ns, key) !== id
  )
    return null;
  return { namespace: ns, key };
}
function* resolveInstance(
  id: string,
): Program<{ branch: string; key: string } | null> {
  const instance = parseInstanceId(id);
  if (!instance) return null;
  const [row] = yield* sql(
    "SELECT branch FROM sobol_org_branches WHERE namespace=?",
    instance.namespace,
  );
  return row ? { branch: token(row.branch), key: instance.key } : null;
}
export function* orgAdmissionProgram(id: string): Program<OrgAdmission> {
  if (!id.startsWith("s5.")) return { tracked: false, allowed: true };
  const resolved = yield* resolveInstance(id);
  if (!resolved)
    return { tracked: true, allowed: false, reason: "invalid-instance" };
  const { branch, key } = resolved;
  const hostReason = yield* hostFenceReason(branch);
  if (hostReason) return {tracked:true,allowed:false,branch,key,reason:hostReason};
  const g = yield* graph(branch),
    e = g.nodes.get(key);
  if (!e || e.kind !== "order")
    return {
      tracked: true,
      allowed: false,
      branch,
      key,
      reason: "unknown-order",
    };
  if (fenced(g, key))
    return { tracked: true, allowed: false, branch, key, reason: "paused" };
  for (const member of select(g.nodes, key, "self").values())
    if (member.kind === "effect" && member.state === "reconcile")
      return {
        tracked: true,
        allowed: false,
        branch,
        key,
        reason: "reconcile",
      };
  for (const member of select(g.nodes, key, "self").values()) {
    if (
      member.kind === "workspace" &&
      member.state === "detached" &&
      member.refs.filter((ref) => ref.kind === "workspace-tree").length !== 1
    )
      return {
        tracked: true,
        allowed: false,
        branch,
        key,
        reason: "workspace-unavailable",
      };
  }
  const model = officeEntityModel(g, key);
  const strategy = officeConfiguration(g)?.strategy;
  return {
    tracked: true,
    allowed: true,
    branch,
    key,
    ...(model ? { model } : {}),
    ...(officeMemberProfile(g,key)?.automatic ? {automatic:true as const} : {}),
    ...(strategy ? { strategy } : {}),
  };
}
// Native communications are inert journal facts. A completed message may arrive after a pause.
export function* recordVisibleMessageProgram(
  orderId: string,
  message: {
    source: string;
    role: "user" | "assistant";
    updatedAt: string;
    sha256?: string;
    inline?: string;
    oid?: string;
    omitted?: "credential" | "size";
  },
): Program<void> {
  const member = yield* resolveInstance(orderId);
  if (!member) fail("unknown message owner");
  const g = yield* graph(member.branch);
  if (g.nodes.get(member.key)?.kind !== "order") fail("unknown message order");
  const { oid, ...info } = message;
  const key =
    "m." +
    digest([
      info.source,
      info.role,
      info.updatedAt,
      info.sha256 ?? info.omitted,
    ]).slice(0, 38);
  const entity: Entity = {
    key,
    kind: "message",
    parent: member.key,
    links: [],
    refs: oid ? [{ kind: "visible-transcript", oid }] : [],
    state: oid ? "visible" : "omitted",
    text: canonical({ schema: "sobol.visible-message.v1", ...info }),
  };
  const known = g.nodes.get(key);
  if (known) {
    if (canonical({ ...entity, origin: known.origin }) !== canonical(known))
      fail("message identity conflict");
    return;
  }
  yield* save(g, entity, false, true);
}

// Called by native T3 immediately after its ledger mutation inside the same transaction.
export function* captureOrgNativeProgram(
  id: string,
): Program<{ captured: number }> {
  if (!id.startsWith("s5.")) return { captured: 0 };
  const resolved = yield* resolveInstance(id);
  if (!resolved) fail("unknown tracked instance namespace");
  const { branch, key } = resolved;
  const g = yield* graph(branch),
    order = g.nodes.get(key);
  if (!order || order.kind !== "order") fail("unknown tracked work order");
  const { observations } = yield* nativeObservations(
    g.namespace,
    new Map([[key, order]]),
  );
  let count = 0;
  for (const e of observations.sort((a, b) => ranks(a.key, b.key))) {
    const prior = g.nodes.get(e.key);
    if (prior) {
      if (
        prior.origin !== e.origin ||
        prior.parent !== e.parent ||
        prior.kind !== e.kind
      )
        fail("native evidence identity conflict");
      if (canonical(prior) === canonical(e)) continue;
    }
    const body = canonical(e),
      hash = digest(e);
    yield* unique("versions", hash, body);
    yield* append(branch, g.at + ++count, "put", e.key, hash);
  }
  return { captured: count };
}
export function runOrg<T = Reply>(
  db: DatabaseSync,
  command: unknown,
  program?: Program<T>,
): T {
  const it = program ?? (orgProgram(command) as Program<T>);
  let step = it.next();
  while (!step.done) {
    const { sql: statement, params } = step.value;
    const rows = db.prepare(statement).all(...params);
    step = it.next(rows);
  }
  return step.value;
}
export function orgTransaction(db: DatabaseSync, command: unknown): Reply {
  const op = obj(command).op;
  const read =
    op === "catalog" ||
    op === "view" ||
    op === "replay" ||
    op === "export" ||
    op === "compare";
  db.exec(read ? "BEGIN" : "BEGIN IMMEDIATE");
  try {
    const reply = runOrg(db, command);
    db.exec("COMMIT");
    return reply;
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
}

/** An inert publication of an independently verified review. Native d.* identities
 * already reject generic puts. A recorded verdict can arrive after execution pauses. */
export function* recordOfficeReviewMarker(graph:Graph,producer:string,reviewer:string,decision:string,eventId:string,evidenceDigest:string,receiptOid:string,verdict:"accepted"|"rejected",imageOids:readonly string[]=[]){
  const order=graph.nodes.get(producer),reviewOrder=graph.nodes.get(reviewer),signed=graph.nodes.get(decision);
  if(order?.kind!=="order" || reviewOrder?.kind!=="order" || producer===reviewer ||
    !signed?.refs.some(ref=>ref.kind==="evidence"&&ref.oid===receiptOid) ||
    !/^sha256:[a-f0-9]{64}$/.test(evidenceDigest))fail("invalid independent review marker");
  const key="d."+digest(["sobol.office.review.v1",order.origin,reviewOrder.origin,eventId,evidenceDigest]).slice(0,38);
  if(graph.nodes.has(key))fail("review identity already exists");
  return yield* save(graph,parseEntity({key,kind:"decision",parent:producer,
    links:[{rel:"native-review",to:decision},{rel:"review-order",to:reviewer}],
    refs:[{kind:"evidence",oid:receiptOid},...imageOids.map(oid=>({kind:"review-image",oid}))],state:verdict,text:canonical({officeV1:{review:{id:eventId,digest:evidenceDigest}}})
  }),false,true);
}
