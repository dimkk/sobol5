import { expect, it } from "vite-plus/test";
import { collectPages, readBranches } from "./read";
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
