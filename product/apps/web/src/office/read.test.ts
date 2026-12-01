import { expect, it } from "vite-plus/test";
import { collectPages, readBranches, readHistoryEvents } from "./read";
import type { Call } from "./model";
import type { SobolInput } from "@t3tools/contracts/sobol-office";

const input: SobolInput<"organization.get"> = {
  scope: { organizationId: "org", branchId: "branch", rootId: null, extent: "subtree" },
  readPoint: { mode: "live" },
  args: { includeInactive: true },
  page: { limit: 200 },
};
const first = {
  rows: Array.from({ length: 200 }, (_, i) => i),
  readPoint: { branchId: "branch", commitSeq: 35 },
  page: { hasMore: true, nextCursor: "sealed" },
};

it("reads a live cursor with the original signed page size and presents 201 of 260 rows", async () => {
  let calls = 0;
  const result = await collectPages(
    first,
    input,
    201,
    async (request) => {
      calls++;
      expect(request).toEqual({ ...input, page: { limit: 200, cursor: "sealed" } });
      return {
        rows: Array.from({ length: 60 }, (_, i) => 200 + i),
        readPoint: first.readPoint,
        page: { hasMore: false, nextCursor: null },
      };
    },
    () => true,
  );
  expect(calls).toBe(1);
  expect(result).toEqual({ rows: Array.from({ length: 201 }, (_, i) => i), more: true });
});
it("discards a completed second page after the selection changed mid-read", async () => {
  let active = true;
  await expect(
    collectPages(
      first,
      input,
      201,
      async () => {
        active = false;
        return {
          rows: [200],
          readPoint: first.readPoint,
          page: { hasMore: false, nextCursor: null },
        };
      },
      () => active,
    ),
  ).rejects.toThrow("Scope changed");
});
it("rejects mixed fixed cuts and a repeated cursor", async () => {
  await expect(
    collectPages(
      first,
      input,
      201,
      async () => ({ ...first, rows: [200], readPoint: { branchId: "branch", commitSeq: 36 } }),
      () => true,
    ),
  ).rejects.toThrow("Сменился срез");
  await expect(
    collectPages(
      first,
      input,
      400,
      async () => ({ ...first, rows: [] }),
      () => true,
    ),
  ).rejects.toThrow("курсор");
});

it("keeps the active branch available for CAS beyond the visible branch list", async () => {
  let calls = 0;
  const readPoint = { mode: "at" as const, branchId: "branch", commitSeq: 35 };
  const call = async (op: string, raw: unknown) => {
    const request = raw as SobolInput<"branches.list">;
    expect(op).toBe("branches.list");
    expect(request).toEqual({
      scope: input.scope,
      readPoint,
      args: {},
      page: { limit: 200, cursor: calls ? "more" : null },
    });
    const ids = calls++ ? ["branch"] : Array.from({ length: 200 }, (_, i) => "b" + i);
    return {
      readPoint,
      data: { items: ids.map((id) => ({ id })) },
      page: { hasMore: calls === 1, nextCursor: calls === 1 ? "more" : null },
    };
  };
  const rows = await readBranches(call as Call, input.scope, readPoint, 200, () => true);
  expect(rows.rows).toHaveLength(200);
  expect(rows.current?.id).toBe("branch");
  expect(rows.more).toBe(true);
  expect(calls).toBe(2);
});


it("retains the original anchored event window across byte-limited and filtered pages", async () => {
  const frames = [[5], [], [109, 201]];
  const cursors = [null, "second", "third"];
  const through = [5, 78, 201];
  let calls = 0;
  const call = async (op: string, raw: unknown) => {
    const n = calls++;
    const readPoint = {mode:"at",branchId:input.scope.branchId,commitSeq:201};
    expect(op).toBe("events.read");
    expect(raw).toEqual({scope:input.scope,readPoint,args:{afterCommitSeq:1},page:{limit:200,cursor:cursors[n]}});
    return {readPoint, data:{headCommitSeq:201, deliveredThroughCommitSeq:through[n],
      events:frames[n]!.map((commitSeq)=>({branchId:input.scope.branchId,commitSeq}))},
      page:{hasMore:n<2,nextCursor:cursors[n+1]??null}};
  };
  const events = await readHistoryEvents(call as Call, input.scope, 201, () => true);
  expect(events.map((e) => e.commitSeq)).toEqual([5, 109, 201]);
  expect(calls).toBe(3);
});

it("rejects an event continuation that cannot advance, and discards a superseded read", async () => {
  let active = true;
  const readPoint = {mode:"at",branchId:input.scope.branchId,commitSeq:35};
  const empty = {readPoint, data:{headCommitSeq:35,deliveredThroughCommitSeq:0,events:[]},
    page:{hasMore:true,nextCursor:"same"}};
  await expect(readHistoryEvents((async () => empty) as Call, input.scope, 35, () => active)).rejects.toThrow("курсор");
  const cancelled = async () => {active=false; return empty;};
  await expect(readHistoryEvents(cancelled as Call, input.scope, 35, () => active)).rejects.toThrow("Scope changed");
});
