import { checked, type Call, type Scope, type Snapshot } from "./model";
import type { SobolInput, SobolOutput } from "@t3tools/contracts/sobol-office";
export type Capabilities = Extract<SobolOutput<"capabilities.get">, { data: unknown }>["data"];
export type Branch = Extract<
  SobolOutput<"branches.list">,
  { data: unknown }
>["data"]["items"][number];
export type Page = {
  snapshot: Snapshot;
  capabilities: Capabilities;
  branches: readonly Branch[];
  more: boolean;
  limit: number;
  observedThrough: number;
  liveExpected: import("./model").Expected | null;
};
export async function loadPage(
  call: Call,
  scope: Scope,
  cut: number | undefined,
  limit: number,
  previous: Page | null,
  active: () => boolean,
): Promise<Page> {
  const point: SobolInput<"organization.get">["readPoint"] =
    cut === undefined ? { mode: "live" } : { mode: "at", branchId: scope.branchId, commitSeq: cut };
  const input = {
    scope,
    readPoint: point,
    args: { includeInactive: true },
    page: { limit: Math.min(limit, 200) },
  };
  const [head, capabilities] = await Promise.all([
    call("organization.get", input),
    call("capabilities.get", { scope, args: {}, readPoint: { mode: "live" } }),
  ]);
  const snap = checked(head),
    capabilityRead = checked(capabilities),
    cap = capabilityRead.data;
  if (!active()) throw Error("Scope changed");
  if (
    cut === undefined &&
    previous &&
    previous.snapshot.readPoint.commitSeq === snap.readPoint.commitSeq &&
    previous.capabilities.serverEpoch === cap.serverEpoch &&
    previous.capabilities.bindingEpoch === cap.bindingEpoch &&
    previous.capabilities.grantEpoch === cap.grantEpoch &&
    previous.capabilities.policyRevision === cap.policyRevision &&
    JSON.stringify(previous.capabilities.availableOperations) ===
      JSON.stringify(cap.availableOperations) &&
    limit === previous.limit
  )
    return previous;
  const fixed = {
    mode: "at" as const,
    branchId: scope.branchId,
    commitSeq: snap.readPoint.commitSeq,
  };
  const result = await collectPages(
    { rows: snap.data.entities, page: snap.page, readPoint: snap.readPoint },
    input,
    limit,
    async (nextInput) => {
      const next = checked(await call("organization.get", nextInput));
      return { rows: next.data.entities, page: next.page, readPoint: next.readPoint };
    },
    active,
  );
  const branches = cap.availableOperations.includes("branches.list")
    ? checked(
        await call("branches.list", { scope, args: {}, readPoint: fixed, page: { limit: 200 } }),
      ).data.items
    : [];

  let liveBranch = branches.find((b) => b.id === scope.branchId),
    liveRevision = snap.readPoint.branchRevision;
  if (cut !== undefined && cap.availableOperations.includes("branches.list")) {
    const current = checked(
      await call("organization.get", {
        scope,
        readPoint: { mode: "live" },
        args: {},
        page: { limit: 1 },
      }),
    );
    const livePoint = {
      mode: "at" as const,
      branchId: scope.branchId,
      commitSeq: current.readPoint.commitSeq,
    };
    const currentBranches = checked(
      await call("branches.list", { scope, args: {}, readPoint: livePoint, page: { limit: 200 } }),
    );
    liveBranch = currentBranches.data.items.find((b) => b.id === scope.branchId);
    liveRevision = current.readPoint.branchRevision;
  }
  const liveExpected = liveBranch
    ? {
        branchRevision: liveRevision,
        policyRevision: liveBranch.policyRevision,
        activationGeneration: liveBranch.activationGeneration,
      }
    : null;
  return {
    snapshot: { ...snap, data: { ...snap.data, entities: result.rows } },
    capabilities: cap,
    branches,
    more: result.more,
    limit,
    observedThrough: cut === undefined ? snap.readPoint.commitSeq : capabilityRead.readPoint.commitSeq,
    liveExpected,
  };
}

type Slice<Row> = {
  rows: readonly Row[];
  page: {hasMore:boolean;nextCursor:string|null};
  readPoint: {branchId:string;commitSeq:number};
};

/** The cursor authenticates the original live/fixed selector and the original page size. */
export async function collectPages<Row>(
  first: Slice<Row>,
  initial: SobolInput<"organization.get">,
  limit: number,
  fetchNext: (input: SobolInput<"organization.get">) => Promise<Slice<Row>>,
  active: () => boolean,
): Promise<{rows:Row[];more:boolean}> {
  const rows = [...first.rows];
  let page = first.page;
  const seen = new Set<string>();
  while (page.hasMore && rows.length < limit) {
    if (!active()) throw Error("Scope changed");
    if (!page.nextCursor || seen.has(page.nextCursor)) throw Error("Некорректный курсор следующей страницы");
    seen.add(page.nextCursor);
    const next = await fetchNext({...initial, page: {...initial.page, cursor: page.nextCursor}});
    if (!active()) throw Error("Scope changed");
    if (next.readPoint.commitSeq !== first.readPoint.commitSeq || next.readPoint.branchId !== first.readPoint.branchId) {
      throw Error("Сменился срез");
    }
    rows.push(...next.rows);
    page = next.page;
  }
  return {rows:rows.slice(0,limit),more:rows.length>limit||page.hasMore};
}
