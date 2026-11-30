import type { SobolInput } from "@t3tools/contracts/sobol-office";
import { saveOfficeConfiguration, type Graph, type OfficeStrategy, type OrgRow } from "./orgTime.ts";
import { contains, fail, hash, keyOf, rows, type Actor, type Program, type Scope } from "./officeAuthority.ts";
import type { NativeSelection } from "./nativeModelSelection.ts";

export type ModelCatalog = ReadonlyMap<string, NativeSelection>;
const grantPrefix = "sobol:model:select:";
export function* permittedModelIds(actor: Actor, branch: OrgRow, scope: Scope, g: Graph, catalog: ModelCatalog): Program<string[]> {
  if (!catalog.size) return [];
  if (actor.owner && actor.principal === branch.creator) return [...catalog.keys()].sort().slice(0, 100);
  const root = keyOf(g, scope.rootId);
  const grants = yield* rows(`SELECT root,permission FROM sobol_control_grants
    WHERE principal=? AND branch=? AND epoch=? AND substr(permission,1,?)=?`,
    actor.principal, scope.branchId, actor.epoch, grantPrefix.length, grantPrefix);
  const ids = grants.filter(row => contains(g, row.root === "" ? null : String(row.root), root))
    .map(row => String(row.permission).slice(grantPrefix.length)).filter(id => catalog.has(id));
  return [...new Set(ids)].sort().slice(0, 100);
}

export function* requireFreshPausedFork(g: Graph): Program<void> {
  const [lineage] = yield* rows("SELECT parent_branch FROM sobol_control_lineage WHERE branch=?", g.branch);
  if (!lineage) fail("BRANCH_ALREADY_ACTIVATED", "Only a fresh fork can be configured.");
  const [active] = yield* rows("SELECT 1 FROM sobol_org_events WHERE branch=? AND kind='resume' LIMIT 1", g.branch);
  if (active) fail("BRANCH_ALREADY_ACTIVATED", "This branch was previously activated.");
  if (![...g.fences.values()].some(f => f.root === null && f.scope === "subtree"))
    fail("BRANCH_NOT_PAUSED", "The target branch must be paused.");
}

export function* configureOfficeBranch(actor: Actor, branch: OrgRow, scope: Scope, g: Graph,
    args: SobolInput<"branch.configure">["args"], catalog: ModelCatalog) {
  if (args.targetBranchId !== scope.branchId || scope.rootId !== null || scope.extent !== "subtree")
    fail("SCOPE_MISMATCH", "Branch configuration requires the entire target branch.");
  yield* requireFreshPausedFork(g);
  if (args.modelId && !(yield* permittedModelIds(actor, branch, scope, g, catalog)).includes(args.modelId))
    fail("MODEL_NOT_ALLOWED", "The model is unavailable in this scope.");
  let strategy: OfficeStrategy | undefined;
  if (args.strategyRef) {
    const key = keyOf(g, args.strategyRef.id);
    const source = key === null ? undefined : g.nodes.get(key);
    if (!source || (source.kind !== "instruction" && source.kind !== "skill") || !source.text
        || Buffer.byteLength(source.text) > 16000 || args.strategyRef.digest !== "sha256:" + hash(source))
      fail("EVIDENCE_INVALID", "The strategy must identify a retained instruction or skill version.");
    strategy = { id: args.strategyRef.id, digest: args.strategyRef.digest, text: source.text };
  }
  const point = yield* saveOfficeConfiguration(g, args.modelId, strategy);
  return { scope, rev: point.at, kind: "branch", id: g.branch, key: null,
    digest: "sha256:" + point.digest, event: "branch.configured", phase: "paused" as const };
}
