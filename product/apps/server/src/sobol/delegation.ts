import { checksumRepairAction, checksumRepairCommand, enrolledRepair, healthScope } from "./healthRepair.ts";
import { agree } from "./agreement.ts";
// Finite owner commands. OpenCode remains the only executor of a child's work order.
import { createHash } from "node:crypto";
import {
  canonical,
  orgProgram,
  orgAdmissionProgram,
  recordOrgDelegationFact,
  type OrgQuery,
  type OrgRow,
} from "./orgTime.ts";
type Program<T> = Generator<OrgQuery, T, OrgRow[]>;
type Cmd = Record<string, unknown>;
type Member = {
  key: string;
  id: string;
  parent: string | null;
  kind: string;
  state?: string;
  text?: string;
  links: {rel: string; to: string; external: boolean}[];
};
type View = { at: number; entities: Member[] };
type Grant = {
  work_order: string;
  parent_order: string | null;
  units: number;
  actions: string;
  lineage: string;
  expires_at: number | null;
  state: "active" | "closed";
  returned: number;
  spent: number;
  active_escrow: number;
  descendant_spent: number;
};
const operations: Record<string, string[]> = {
  "delegation.fund": ["order", "units", "actions", "expiresAt"],
  "delegation.allocate": ["parent", "order", "units", "actions", "expiresAt"],
  "delegation.repair-profile": [],
  "delegation.repair": ["parent", "order", "health", "expiresAt"],
  "delegation.close": ["order"],
  "delegation.cancel": ["order"],
  "delegation.inspect": ["order"],
  "delegation.agree": ["order", "decisions"],
};
export const delegationSchema = [
  `CREATE TABLE sobol_delegation_grants(
     work_order TEXT PRIMARY KEY, parent_order TEXT REFERENCES sobol_delegation_grants(work_order),
     units INTEGER NOT NULL CHECK(units BETWEEN 1 AND 1000), actions TEXT NOT NULL CHECK(json_valid(actions)),
     lineage TEXT NOT NULL CHECK(json_valid(lineage)), expires_at INTEGER,
     state TEXT NOT NULL CHECK(state IN ('active','closed')), returned INTEGER NOT NULL DEFAULT 0
     CHECK(returned>=0 AND returned<=units)) STRICT`,
  "CREATE INDEX sobol_delegation_children ON sobol_delegation_grants(parent_order)",
  "CREATE TABLE sobol_delegation_receipts(request TEXT PRIMARY KEY,digest TEXT NOT NULL,reply TEXT NOT NULL) STRICT",
  `CREATE TRIGGER sobol_delegation_close_only BEFORE UPDATE ON sobol_delegation_grants WHEN
    OLD.state<>'active' OR NEW.state<>'closed' OR NEW.work_order<>OLD.work_order OR NEW.parent_order IS NOT OLD.parent_order
    OR NEW.units<>OLD.units OR NEW.actions<>OLD.actions OR NEW.lineage<>OLD.lineage OR NEW.expires_at IS NOT OLD.expires_at
    BEGIN SELECT RAISE(ABORT,'immutable delegation'); END`,
  ...["grants", "receipts"].flatMap((table) => {
    const key = table === "grants" ? "work_order" : "request";
    return [
      `CREATE TRIGGER sobol_delegation_${table}_no_delete BEFORE DELETE ON sobol_delegation_${table} BEGIN SELECT RAISE(ABORT,'retained delegation'); END`,
      `CREATE TRIGGER sobol_delegation_${table}_no_replace BEFORE INSERT ON sobol_delegation_${table} WHEN EXISTS(SELECT 1 FROM sobol_delegation_${table} WHERE ${key}=NEW.${key}) BEGIN SELECT RAISE(ABORT,'immutable delegation'); END`,
    ];
  }),
  "CREATE TRIGGER sobol_delegation_receipt_no_update BEFORE UPDATE ON sobol_delegation_receipts BEGIN SELECT RAISE(ABORT,'immutable delegation receipt'); END",
  `CREATE TRIGGER sobol_delegation_model_limit BEFORE INSERT ON sobol_model_attempts
   WHEN EXISTS(SELECT 1 FROM sobol_delegation_grants g WHERE g.work_order=NEW.work_order_id AND
     (g.state<>'active' OR g.expires_at<=unixepoch() OR
      (SELECT COUNT(*) FROM sobol_model_attempts WHERE work_order_id=g.work_order) +
      COALESCE((SELECT SUM(units-returned) FROM sobol_delegation_grants WHERE parent_order=g.work_order),0)>=g.units))
   BEGIN SELECT RAISE(ABORT,'delegation model budget exhausted, expired or closed'); END`,
  `CREATE TRIGGER sobol_delegation_tool_scope BEFORE INSERT ON sobol_tool_reservations
   WHEN EXISTS(SELECT 1 FROM sobol_delegation_grants g WHERE g.work_order=NEW.work_order_id AND
     (g.state<>'active' OR g.expires_at<=unixepoch() OR NOT EXISTS(SELECT 1 FROM json_each(g.actions) WHERE value=NEW.action_digest)))
   BEGIN SELECT RAISE(ABORT,'tool outside delegated authority'); END`,
];
function requireValue(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}
function id(value: unknown, max = 160): string {
  requireValue(
    typeof value === "string" &&
      value.length <= max &&
      /^[A-Za-z0-9][A-Za-z0-9._:-]*$/.test(value),
    "invalid identifier",
  );
  return value;
}
function* sql(
  statement: string,
  ...params: (string | number | null)[]
): Program<OrgRow[]> {
  return yield { sql: statement, params };
}
function* view(branch: string): Program<View> {
  return (yield* orgProgram({ op: "view", branch })) as unknown as View;
}
function member(v: View, key: string): Member {
  const e = v.entities.find((item) => item.key === key);
  requireValue(e?.kind === "order", "unknown delegated work order");
  return e;
}
function lineage(v: View, target: Member): string[] {
  const index = new Map(v.entities.map((e) => [e.key, e]));
  const path: string[] = [];
  for (let key = target.parent; key !== null; ) {
    const e = index.get(key);
    requireValue(e, "missing owner hierarchy");
    if (e.kind === "matryoshka") path.push(e.id);
    key = e.parent;
  }
  return path;
}
// A keeper and a worker are separate members of a canonical Office module.
// Only a live, scoped Office caller may issue this kind of child allocation.
function keeperLineage(v: View, parent: Member, child: Member, moduleId: string) {
  const module = v.entities.find((entity) => entity.id === moduleId);
  const keeper = v.entities.find((entity) => entity.key === parent.parent);
  const worker = v.entities.find((entity) => entity.key === child.parent);
  if (module?.kind !== "organization" || module.parent === null || keeper?.kind !== "matryoshka" ||
      keeper.parent !== module.key || worker?.kind !== "matryoshka" || worker.id === keeper.id) return null;
  const definition = (entity: Member) => entity.text?.startsWith('{"officeV1":') ? JSON.parse(entity.text).officeV1 : null;
  const assignment = module.links.filter((link) => link.rel === "guardian" && !link.external);
  const keeperDefinition = definition(keeper);
  if (definition(module)?.module !== true || keeperDefinition?.role !== "guardian" || keeperDefinition.inactive ||
      assignment.length !== 1 || assignment[0]?.to !== keeper.key) return null;
  let branch: Member | undefined = worker;
  while (branch && branch.key !== module.key) {
    const parentKey: string | null = branch.parent;
    branch = v.entities.find((entity) => entity.key === parentKey);
  }
  return branch ? {owners: lineage(v, child), module: module.id, keeper: keeper.id} : null;
}
function* balance(work: string): Program<Grant | undefined> {
  const [unified] = yield* sql("SELECT 1 FROM sqlite_schema WHERE name='sobol_delegated_physical_spend'");
  const attempts = unified
    ? "SELECT COUNT(*) FROM sobol_delegated_physical_spend WHERE work=g.work_order"
    : "SELECT COUNT(*) FROM sobol_model_attempts WHERE work_order_id=g.work_order";
  const [row] = yield* sql(
    `SELECT g.*, (${attempts}) AS spent,
    COALESCE((SELECT SUM(units) FROM sobol_delegation_grants WHERE parent_order=g.work_order AND state='active'),0) AS active_escrow,
    COALESCE((SELECT SUM(units-returned) FROM sobol_delegation_grants WHERE parent_order=g.work_order AND state='closed'),0) AS descendant_spent
    FROM sobol_delegation_grants g WHERE work_order=?`,
    work,
  );
  return row as Grant | undefined;
}
function free(g: Grant) {
  return g.units - g.spent - g.active_escrow - g.descendant_spent - g.returned;
}
// An independently bound order can have a stricter escrow than its native model grant.
export function* remainingDelegatedAttempts(
  work: string,
): Program<number | undefined> {
  if (
    !(yield* sql(
      "SELECT 1 FROM sqlite_schema WHERE name='sobol_delegation_grants'",
    )).length
  )
    return;
  const grant = yield* balance(work);
  return grant ? free(grant) : undefined;
}
function actions(value: unknown) {
  requireValue(
    Array.isArray(value) &&
      value.length <= 128 &&
      value.every((v) => typeof v === "string" && /^[0-9a-f]{64}$/.test(v)),
    "invalid action digests",
  );
  const list = [...new Set<string>(value)].sort();
  requireValue(list.length === value.length, "duplicate action digest");
  return list;
}
function* now(): Program<number> {
  const [r] = yield* sql("SELECT unixepoch() AS t");
  return Number(r?.t);
}
function live(g: Grant, at: number) {
  return g.state === "active" && (g.expires_at === null || g.expires_at > at);
}
function* validChain(v: View, grant: Grant, at: number): Program<boolean> {
  let current: Grant | undefined = grant;
  const seen = new Set<string>();
  while (current) {
    const entry = v.entities.find((e) => e.id === current?.work_order);
    if (seen.has(current.work_order) || !live(current, at) || !entry) return false;
    if (canonical(lineage(v, entry)) !== current.lineage) {
      const retained = JSON.parse(current.lineage);
      const parentId = current.parent_order;
      const parent = v.entities.find((entity) => entity.id === parentId);
      if (!parent || typeof retained?.module !== "string" ||
          canonical(keeperLineage(v, parent, entry, retained.module)) !== current.lineage) return false;
    }
    seen.add(current.work_order);
    if (current.parent_order === null) return true;
    current = yield* balance(current.parent_order);
  }
  return false;
}
function protectedBy(v: View, target: Member) {
  const ownerIds = lineage(v, target);
  const keys = new Map(v.entities.map((e) => [e.key, e]));
  return v.entities.some((e) => {
    if (e.kind !== "obligation" || !e.key.startsWith("d.") || e.parent === null)
      return false;
    if (e.parent === target.key) return true;
    const funded = keys.get(e.parent);
    return funded && ownerIds.slice(1).includes(lineage(v, funded)[0] ?? "");
  });
}
export function recognizedDelegation(op: unknown) {
  return typeof op === "string" && Object.hasOwn(operations, op);
}
export function* checkDelegatedOrder(
  branch: string,
  key: string,
  workId: string,
): Program<boolean> {
  const v = yield* view(branch),
    target = member(v, key);
  if (target.id !== workId) return false;
  if (!protectedBy(v, target)) return true;
  // A restored obligation needs a live local D1 ledger before it can act.
  if (!(yield* sql("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='sobol_delegation_grants'")).length) return false;
  const grant = yield* balance(workId);
  return !!grant && (yield* validChain(v, grant, yield* now()));
}
export function* enrolledAdvisorExam(work:string):Program<boolean> {
  if (!(yield* sql("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_input_imports'")).length) return false;
  return !!(yield* sql(`SELECT 1 FROM sobol_control_input_imports WHERE json_extract(response,'$.purpose')='advisor-qualification'
    AND json_extract(response,'$.workOrderId')=? LIMIT 1`,work)).length;
}
export function* delegationProgram(c: Cmd, keeperModule?: string): Program<Record<string, unknown>> {
  if (c.op === "delegation.repair-profile") {
    requireValue(Object.keys(c).every(key => key === "op" || key === "branch"), "unsupported repair profile parameters");
    return {profile: "sobol.workspace-checksum-health.v1", command: checksumRepairCommand,
      actionDigest: checksumRepairAction, units: 1, maxLifetimeSeconds: 900};
  }
  const op = String(c.op),
    read = op === "delegation.inspect",
    keys = operations[op];
  requireValue(
    recognizedDelegation(op) &&
      keys &&
      Object.keys(c).every((k) =>
        [
          "op",
          "branch",
          ...(read ? [] : ["request", "expected"]),
          ...keys,
        ].includes(k),
      ),
    "unsupported delegation command",
  );
  const branch = id(c.branch, 40),
    stamp = createHash("sha256").update(canonical(c)).digest("hex"),
    request = read ? "" : id(c.request, 120);
  if (!read) {
    const [old] = yield* sql(
      "SELECT digest,reply FROM sobol_delegation_receipts WHERE request=?",
      request,
    );
    if (old) {
      requireValue(old.digest === stamp, "delegation request conflict");
      return JSON.parse(String(old.reply));
    }
  }
  const v = yield* view(branch),
    target = member(v, id(c.order, 40)),
    prior = yield* balance(target.id),
    t = yield* now();
  if (read)
    return prior
      ? {
          branch,
          order: target.key,
          state: prior.state,
          units: prior.units,
          spent: prior.spent,
          activeEscrow: prior.active_escrow,
          descendantSpent: prior.descendant_spent,
          returned: prior.returned,
          available: free(prior),
          parentOrderId: prior.parent_order,
          expiresAt: prior.expires_at,
          admissible: yield* validChain(v, prior, t),
        }
      : {
          branch,
          order: target.key,
          state: "unfunded",
          available: 0,
          admissible: false,
        };
  requireValue(
    Number.isSafeInteger(c.expected) && c.expected === v.at,
    "stale organization revision",
  );
  let rev = v.at;
  const published: string[] = [];
  function* fact(
    order: Member,
    state: string,
    parent: Member | undefined,
    details: Record<string, unknown>,
  ): Program<void> {
    const key =
      "d." +
      createHash("sha256")
        .update(canonical([stamp, order.id]))
        .digest("hex")
        .slice(0, 38);
    const saved = yield* recordOrgDelegationFact(branch, rev, {
      key,
      kind: "obligation",
      state,
      parent: order.key,
      links: parent ? [{ rel: "delegated-by", to: parent.key }] : [],
      refs: [],
      text: canonical({ op, ...details }),
    }, op === "delegation.fund");
    rev = Number(saved.at);
    published.push(key);
  }
  let agreement: string | undefined, agreementDigest: string | undefined;
  let repair;
  if (op === "delegation.agree") {
    const saved = yield* agree(c);
    rev = Number(saved.at);
    agreement = String(saved.key);
    agreementDigest = String(saved.digest);
    published.push(agreement);
  } else if (op === "delegation.close" || op === "delegation.cancel") {
    requireValue(prior?.state === "active", "inactive delegation");
    const tree = yield* sql(
      `WITH RECURSIVE subtree(work,depth) AS (VALUES(?,0) UNION ALL
      SELECT g.work_order,s.depth+1 FROM sobol_delegation_grants g JOIN subtree s ON g.parent_order=s.work WHERE g.state='active')
      SELECT work FROM subtree ORDER BY depth DESC,work`,
      target.id,
    );
    requireValue(
      op === "delegation.cancel" || tree.length === 1,
      "close live child allocations first",
    );
    for (const row of tree) {
      const g = yield* balance(String(row.work)),
        order = v.entities.find((e) => e.id === row.work);
      requireValue(
        g && order && g.active_escrow === 0,
        "incomplete subtree closure",
      );
      const returned = free(g);
      requireValue(returned >= 0, "delegation ledger imbalance");
      yield* sql(
        "UPDATE sobol_delegation_grants SET state='closed',returned=? WHERE work_order=?",
        returned,
        g.work_order,
      );
      yield* fact(order, "closed", undefined, {
        returned,
        spent: g.spent,
        descendantSpent: g.descendant_spent,
      });
    }
  } else {
    requireValue(!prior, "work order already enrolled");
    const [activity] = yield* sql(
      `SELECT EXISTS(SELECT 1 FROM sobol_model_attempts WHERE work_order_id=?) OR
      EXISTS(SELECT 1 FROM sobol_tool_reservations WHERE work_order_id=?) AS started`,
      target.id,
      target.id,
    );
    requireValue(
      activity?.started === 0,
      "work already admitted before delegation",
    );
    if (op === "delegation.fund" &&
        (yield* sql("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='sobol_control_native_orders'")).length) {
      const issued = yield* sql("SELECT 1 FROM sobol_control_native_orders WHERE order_id=? LIMIT 1",target.id);
      requireValue(!issued.length, "work already issued before delegation");
    }
    const repairing = op === "delegation.repair";
    const units = repairing ? 1 : c.units;
    requireValue(
      typeof units === "number" &&
        Number.isSafeInteger(units) &&
        units > 0 &&
        units <= 1000,
      "invalid attempt units",
    );
    const allowed = repairing ? [checksumRepairAction] : actions(c.actions),
      line = lineage(v, target);
    requireValue(line.length, "work order requires a matryoshka owner");
    const proposed = c.expiresAt ?? null;
    requireValue(
      proposed === null ||
        (typeof proposed === "number" &&
          Number.isSafeInteger(proposed) &&
          proposed > t),
      "invalid future deadline",
    );
    let deadline: number | null =
      typeof proposed === "number" ? proposed : null;
    let parent: Member | undefined;
    let issuedLineage: string[] | NonNullable<ReturnType<typeof keeperLineage>> = line;
    if (op === "delegation.allocate" || repairing) {
      parent = member(v, id(c.parent, 40));
      requireValue(!(yield* enrolledAdvisorExam(parent.id)), "advisor exam cannot delegate authority");
      requireValue(!(yield* enrolledRepair(parent.id)), "repair cannot delegate authority");
      const from = yield* balance(parent.id);
      requireValue(
        (yield* orgAdmissionProgram(parent.id)).allowed &&
          from &&
          (yield* validChain(v, from, t)) &&
          free(from) >= units,
        "insufficient live parent escrow",
      );
      const [parentOwner] = lineage(v, parent);
      if (!repairing && keeperModule) {
        const assignment = keeperLineage(v, parent, target, keeperModule);
        requireValue(assignment, "child must belong to a subordinate instance");
        issuedLineage = assignment;
      } else requireValue(parentOwner && line.indexOf(parentOwner) > 0, "child must belong to a subordinate instance");
      if (repairing) {
        requireValue(deadline !== null && deadline <= t + 900, "repair requires a bounded deadline");
        repair = yield* healthScope(branch, parent, target, id(c.health, 40), v.entities);
      }
      const inherited = new Set<string>(JSON.parse(from.actions));
      requireValue(
        allowed.every((a) => inherited.has(a)),
        "delegation action escalation",
      );
      deadline ??= from.expires_at;
      requireValue(
        from.expires_at === null ||
          (deadline !== null && deadline <= from.expires_at),
        "delegation deadline escalation",
      );
    } else {
      // An owner may independently fund a new root after a fork. For descendant work
      // under an enrolled ancestor the existing parent escrow is the only funding route.
      const markers = v.entities.filter(
        (e) =>
          e.key.startsWith("d.") &&
          e.kind === "obligation" &&
          e.parent !== target.key &&
          e.parent !== null,
      );
      requireValue(
        !markers.some((e) => {
          const p = v.entities.find((n) => n.key === e.parent);
          return p && line.slice(1).includes(lineage(v, p)[0] ?? "");
        }),
        "descendant requires parent escrow",
      );
    }
    yield* sql(
      "INSERT INTO sobol_delegation_grants(work_order,parent_order,units,actions,lineage,expires_at,state) VALUES(?,?,?,?,?,?,'active')",
      target.id,
      parent?.id ?? null,
      units,
      JSON.stringify(allowed),
      canonical(issuedLineage),
      deadline,
    );
    yield* fact(target, "enrolled", parent, {
      units,
      ...(repair ? { repair } : {}),
      actions: allowed,
      expiresAt: deadline,
      lineage: issuedLineage,
    });
  }
  const receipt = {
    at: rev,
    branch,
    order: target.key,
    orderId: target.id,
    events: published,
    ...(agreement ? { agreement, agreementDigest } : {}),
    ...(repair ? { repair } : {}),
  };
  yield* sql(
    "INSERT INTO sobol_delegation_receipts VALUES(?,?,?)",
    request,
    stamp,
    canonical(receipt),
  );
  return receipt;
}
