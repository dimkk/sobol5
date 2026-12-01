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
  branchLimit: number;
  moreBranches: boolean;
  currentBranch: Branch | undefined;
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
  branchLimit = 200,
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
    limit === previous.limit &&
    branchLimit === previous.branchLimit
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
  const visible = cap.availableOperations.includes("branches.list")
    ? await readBranches(call, scope, fixed, branchLimit, active)
    : { rows: [], more: false, current: undefined };
  let liveBranch = visible.current,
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
    liveBranch = (await readBranches(call, scope, livePoint, 1, active)).current;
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
    branches: visible.rows,
    branchLimit,
    currentBranch: visible.current,
    moreBranches: visible.more,
    more: result.more,
    limit,
    observedThrough:
      cut === undefined ? snap.readPoint.commitSeq : capabilityRead.readPoint.commitSeq,
    liveExpected,
  };
}

type Slice<Row> = {
  rows: readonly Row[];
  page: { hasMore: boolean; nextCursor: string | null };
  readPoint: { branchId: string; commitSeq: number };
};

/** The cursor authenticates the original live/fixed selector and the original page size. */
export async function collectPages<Row>(
  first: Slice<Row>,
  initial: SobolInput<"organization.get">,
  limit: number,
  fetchNext: (input: SobolInput<"organization.get">) => Promise<Slice<Row>>,
  active: () => boolean,
): Promise<{ rows: Row[]; more: boolean }> {
  const rows = [...first.rows];
  let page = first.page;
  const seen = new Set<string>();
  while (page.hasMore && rows.length < limit) {
    if (!active()) throw Error("Scope changed");
    if (!page.nextCursor || seen.has(page.nextCursor))
      throw Error("Некорректный курсор следующей страницы");
    seen.add(page.nextCursor);
    const next = await fetchNext({
      ...initial,
      page: { ...initial.page, cursor: page.nextCursor },
    });
    if (!active()) throw Error("Scope changed");
    if (
      next.readPoint.commitSeq !== first.readPoint.commitSeq ||
      next.readPoint.branchId !== first.readPoint.branchId
    ) {
      throw Error("Сменился срез");
    }
    rows.push(...next.rows);
    page = next.page;
  }
  return { rows: rows.slice(0, limit), more: rows.length > limit || page.hasMore };
}

export async function readBranches(
  call: Call,
  scope: Scope,
  readPoint: { mode: "at"; branchId: string; commitSeq: number },
  limit: number,
  active: () => boolean,
) {
  const rows: Branch[] = [];
  let current: Branch | undefined;
  let cursor: string | null = null,
    more = false;
  const seen = new Set<string>();
  while (active()) {
    const page:Extract<SobolOutput<"branches.list">,{data:unknown}> = checked(
      await call("branches.list", { scope, readPoint, args: {}, page: { limit: 200, cursor } }),
    );
    if (!active()) throw Error("Scope changed");
    if (
      page.readPoint.branchId !== readPoint.branchId ||
      page.readPoint.commitSeq !== readPoint.commitSeq
    )
      throw Error("Сменился срез");
    current ??= page.data.items.find((b) => b.id === scope.branchId);
    const count = Math.max(0, limit - rows.length);
    rows.push(...page.data.items.slice(0, count));
    more ||= page.data.items.length > count || (rows.length === limit && page.page.hasMore);
    if (!page.page.hasMore || (current && rows.length === limit)) return { rows, current, more };
    cursor = page.page.nextCursor;
    if (!cursor || seen.has(cursor)) throw Error("Некорректный курсор следующей страницы");
    seen.add(cursor);
  }
  throw Error("Scope changed");
}

/** A bounded commit range can span multiple event pages under the native response byte budget. */
export async function readHistoryEvents(call: Call, scope: Scope, seq: number, active: () => boolean) {
  const readPoint = { mode: "at" as const, branchId: scope.branchId, commitSeq: seq };
  const afterCommitSeq = Math.max(0, seq - 200);
  const events: Extract<SobolOutput<"events.read">, { data: unknown }>["data"]["events"][number][] = [];
  let cursor: string | null = null, through = afterCommitSeq;
  while (active()) {
    const result: Extract<SobolOutput<"events.read">, { data: unknown }> = checked(await call("events.read", {
      scope, readPoint, args: { afterCommitSeq }, page: { limit: 200, cursor },
    }));
    if (!active()) throw Error("Scope changed");
    const delivered = result.data.deliveredThroughCommitSeq;
    if (result.readPoint.branchId !== scope.branchId || result.readPoint.commitSeq !== seq ||
        result.data.headCommitSeq !== seq || delivered < through || delivered > seq ||
        result.data.events.some((event) => event.branchId !== scope.branchId || event.commitSeq <= through || event.commitSeq > delivered))
      throw Error("Сменился срез событий");
    events.push(...result.data.events);
    if (!result.page.hasMore) {
      if (delivered !== seq) throw Error("Выборка событий не достигла среза");
      return events;
    }
    cursor = result.page.nextCursor;
    if (!cursor || delivered <= through) throw Error("Некорректный курсор событий");
    through = delivered;
  }
  throw Error("Scope changed");
}
