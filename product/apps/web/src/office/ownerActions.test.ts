import type { OwnerOverview } from "@t3tools/contracts/sobol-office";
import { describe, expect, it } from "vite-plus/test";
import {
  allowanceIntent,
  verifyRevocation,
  canGrantAllowance,
  examLimit,
  allowanceReadback,
  verifyAllowance,
  readStagedInput,
  verifyStagedInput,
  allocate,
  goalRequest,
  localDeadline,
  deadlineLabel,
  limits,
  opening,
  remaining,
  type Account,
} from "./ownerActions";
import type { Entity } from "./model";
import { label, receiptError, officeReadError } from "./OwnerLabels";

const context = {
  scope: { organizationId: "org", branchId: "main", rootId: null, extent: "subtree" as const },
  requestId: "234ec0f9-28e1-4122-aac4-1e95c130d3ed",
  expected: { branchRevision: 7, policyRevision: 1, activationGeneration: 3 },
};
const member: Entity = {
  id: "a",
  originId: "source",
  kind: "matryoshka",
  role: "advisor",
  executionState: "paused",
  title: "Advisor",
  parentId: "org",
  modelId: null,
  runtimeId: null,
  nativeSessionId: null,
  stateEvidenceRef: null,
  activeWorkOrderId: null,
};
const draft = {
  title: "Portal",
  description: "Ship",
  assigneeId: "a",
  criterion: "Available",
  verification: "Open it",
};
const source: Account = {
  id: "account",
  revision: 5,
  subjectId: "org",
  limit: limits("500", "50"),
  spent: limits("100", "15"),
  reserved: limits("100", "5"),
};
describe("owner commands", () => {
  it("preserves the local minute and rejects normalized or non-local inputs", () => {
    expect(localDeadline("")).toBeUndefined();
    const instant = new Date(2032, 1, 29, 11, 42).getTime();
    expect(localDeadline("2032-02-29T11:42")).toBe(instant);
    expect(deadlineLabel(instant)).toContain("11:42");
    expect(deadlineLabel(instant)).toContain("2032");
    for (const raw of [
      "2031-02-29T10:01",
      "2030-01-02T24:00",
      "2031-01-02T10:12Z",
      "invalid",
      "1969-01-01T10:12",
    ]) {
      expect(() => localDeadline(raw)).toThrow("Проверьте дату");
    }
  });
  it("explains a missing allocation only for the matching resume refusal", () => {
    const error = {
      code: "FORBIDDEN",
      detail: "A current allocation from the parent work order is required.",
    };
    expect(receiptError("scope.resume", error)).toContain("из родительского поручения");
    expect(receiptError("scope.pause", error)).toBe(error.detail);
    expect(receiptError("scope.resume", { ...error, detail: "Other" })).toBe("Other");
    expect(receiptError("scope.resume", { ...error, code: "OTHER" })).toBe(error.detail);
  });
  it("explains unresolved work when switching profiles without hiding other errors", () => {
    const error = {
      code: "EXTERNAL_EFFECT_UNRESOLVED",
      detail: "Reconcile prior work and charges before switching.",
    };
    expect(receiptError("branch.configure", error)).toContain("незавершённые запуски и списания");
    expect(receiptError("branch.fork", error)).toBe(error.detail);
    expect(receiptError("branch.configure", { code: "OTHER", detail: "reason" })).toBe("reason");
    expect(receiptError("branch.configure", null)).toBeUndefined();
    expect(label("developer")).toBe("Разработчик");
    expect(label("INVALID")).toBe("Допуск недействителен");
  });
  it("binds a measurable goal to the scoped instance, never its shared origin", () => {
    const result = goalRequest(context, draft, [member]);
    expect(result.args).toMatchObject({
      assigneeId: "a",
      criteria: {
        draft: { items: [{ required: true, verification: { instruction: "Open it" } }] },
      },
    });
    expect(() => goalRequest(context, { ...draft, assigneeId: "source" }, [member])).toThrow();
    expect(() => goalRequest(context, { ...draft, criterion: "   " }, [member])).toThrow();
  });
  it("keeps both test rates exact and reserves only uncommitted XTS", () => {
    const rate = { units: "300", input: "1", output: "2" };
    const quoted = opening("300", "30", rate);
    expect(quoted.amount.money).toEqual({ currency: "XTS", minorUnits: 300 });
    expect(opening("300", "30").amount.money).toBeNull();
    for (const bad of ["0", "-1", "1.3", "", String(Number.MAX_SAFE_INTEGER)])
      expect(() => opening("300", "30", { ...rate, input: bad })).toThrow();
    const money = (minorUnits: number) => ({ currency: "XTS", minorUnits });
    const counter = {
      ...source,
      limit: { ...source.limit, money: money(300) },
      reserved: { ...source.reserved, money: money(25) },
      spent: { ...source.spent, money: money(75) },
    };
    expect(allocate(context, counter, "task", "300", "30", "200").args.amount.money).toEqual(
      money(200),
    );
    for (const units of ["201", "1.5", "0", undefined])
      expect(() => allocate(context, counter, "task", "300", "30", units)).toThrow();
    expect(() =>
      allocate(
        context,
        { ...counter, limit: { ...counter.limit, money: { currency: "USD", minorUnits: 300 } } },
        "task",
        "300",
        "30",
        "5",
      ),
    ).toThrow();
  });
  it("does not commit spent, held, unknown or mixed-currency amounts twice", () => {
    expect(remaining(source)).toEqual(limits("300", "30"));
    const request = allocate(context, source, "task", "300", "30");
    expect(request.args.sourceBudgetRevision).toBe(5);
    expect(request.args.targetScope).toEqual({ ...context.scope, rootId: "task" });
    expect(request.args.targetExpected).toEqual(context.expected);
    expect(() => allocate(context, source, "task", "301", "30")).toThrow();
    expect(() => allocate(context, source, "task", "300", "31")).toThrow();
    const incomplete = { ...source, spent: { ...source.spent, tokens: null } };
    expect(remaining(incomplete).tokens).toBeNull();
    expect(() => allocate(context, incomplete, "task", "10", "1")).toThrow();
    const money = { currency: "USD", minorUnits: 100 };
    expect(
      remaining({
        ...source,
        limit: { ...source.limit, money },
        spent: { ...source.spent, money },
        reserved: { ...source.reserved, money: { ...money, currency: "EUR" } },
      }).money,
    ).toBeNull();
    for (const n of ["", "-1", "0", "1.5", "Infinity", "999999999999999999999"])
      expect(() => limits("10", n)).toThrow();
  });
});

it("rejects foreign, corrupt or unconfirmed goal material", () => {
  const input = { ...context, workOrderId: "task" };
  const file = { path: "goal.md", digest: "sha256:" + "a".repeat(64) };
  const result = {
    workOrderId: "task",
    branchRevision: 8,
    commitSeq: 19,
    reviewInputPath: "goal.md",
    inputs: [file],
  };
  const receipt = readStagedInput(input, result);
  expect(() => readStagedInput(input, { ...result, workOrderId: "other" })).toThrow();
  expect(() =>
    readStagedInput(input, { ...result, inputs: [{ ...file, digest: "invalid" }] }),
  ).toThrow();
  const saved = { ...file, workOrderId: "task", managed: false };
  const overview = {
    branchId: "main",
    commitSeq: 19,
    canFund: false,
    accounts: [],
    goals: [],
    profiles: [],
    windows: [],
    trace: [],
    signals: [],
    exams: [],
    inputs: [saved],
  };
  expect(verifyStagedInput(input.scope, receipt, overview)).toEqual(saved);
  expect(() =>
    verifyStagedInput(input.scope, receipt, { ...overview, branchId: "fork" }),
  ).toThrow();
  expect(() => verifyStagedInput(input.scope, receipt, { ...overview, commitSeq: 18 })).toThrow();
  expect(() =>
    verifyStagedInput(input.scope, receipt, {
      ...overview,
      inputs: [{ ...saved, digest: "sha256:" + "c".repeat(64) }],
    }),
  ).toThrow();
});

it("checks local bounds, exact goal, branch and grant digest before reporting delegation", () => {
  const target = { ...context, workOrderId: "task" };
  for (const [units, child] of [
    [0, 0],
    [1, 1],
    [2, 2],
    [4, 0],
    [1001, 2],
    [4, 1.2],
  ] as const)
    expect(() => allowanceIntent(target, units, child)).toThrow();
  const input = allowanceIntent(target, 5, 2);
  const reply = {
    workOrderId: "task",
    units: 5,
    childUnits: 2,
    profileDigest: "sha256:" + "a".repeat(64),
  };
  const board = {
    branchId: "main",
    commitSeq: 15,
    canFund: false,
    accounts: [],
    goals: [],
    profiles: [],
    trace: [],
    windows: [],
    exams: [],
    signals: [],
    allowances: [reply],
  };
  expect(verifyAllowance(input, reply, board).commitSeq).toBe(15);
  expect(allowanceReadback(input, null)).toBe("unknown");
  expect(allowanceReadback(input, board)).toBe("matches");
  expect(allowanceReadback(input, { ...board, branchId: "other" })).toBe("unknown");
  expect(allowanceReadback(input, { ...board, allowances: [reply, reply] })).toBe("unknown");
  expect(
    allowanceReadback(input, { ...board, allowances: [{ ...reply, profileDigest: "invalid" }] }),
  ).toBe("unknown");
  expect(allowanceReadback(input, { ...board, allowances: [{ ...reply, childUnits: 1 }] })).toBe(
    "conflict",
  );
  expect(allowanceReadback(input, { ...board, allowances: [] })).toBe("unknown");
  for (const wrong of [
    { ...reply, childUnits: 1 },
    { ...reply, units: 7 },
    { ...reply, workOrderId: "other" },
    { ...reply, profileDigest: "sha256:" + "d".repeat(64) },
  ])
    expect(() => verifyAllowance(input, reply, { ...board, allowances: [wrong] })).toThrow();
  expect(() => verifyAllowance(input, reply, { ...board, branchId: "other" })).toThrow();
});

it("explains a disconnected read without showing raw transport details or hiding business errors", () => {
  for (const reason of ["All fibers interrupted without error", "38c4d41cc5a9 is not connected."]) {
    expect(officeReadError(reason)).toMatch(/Нет связи с организацией/);
    expect(officeReadError(reason)).not.toContain(reason);
  }
  expect(officeReadError("Получена сводка другой ветви.")).toBe("Получена сводка другой ветви.");
});

it("verifies the exact exam mandate on the retained goal at a fresh cut", () => {
  const expiry = "2030-01-21T11:24";
  const advisorExam = examLimit("12", expiry, 0);
  expect(advisorExam).toEqual({ units: 12, expiresAt: new Date(expiry).getTime() / 1000 });
  for (const units of ["", "0", "1001", "1.5", "1e2"])
    expect(() => examLimit(units, expiry, 0)).toThrow();
  expect(() => examLimit("1", "", 0)).toThrow();
  expect(() => examLimit("1", expiry, new Date(expiry).getTime())).toThrow();
  const base = { ...context, workOrderId: "exam" };
  const input = { ...base, advisorExam };
  const file = { path: "goal.md", digest: "sha256:" + "f".repeat(64) };
  const result = {
    workOrderId: "exam",
    purpose: "advisor-qualification",
    advisorExam,
    requestId: base.requestId,
    commitSeq: 19,
    branchRevision: 8,
    reviewInputPath: "goal.md",
    inputs: [file],
  };
  const receipt = readStagedInput(input, result);
  expect(() => readStagedInput(base, result)).toThrow();
  expect(() => readStagedInput(input, { ...result, advisorExam: undefined })).toThrow();
  expect(() => readStagedInput(input, { ...result, purpose: "managed-work-plan" })).toThrow();
  expect(() => readStagedInput(input, { ...result, requestId: undefined })).toThrow();
  const saved = {
    ...file,
    workOrderId: "exam",
    managed: true,
    advisorExam: { ...advisorExam, state: "active" as const },
  };
  const overview = {
    branchId: "main",
    commitSeq: 19,
    canFund: false,
    accounts: [],
    goals: [],
    profiles: [],
    windows: [],
    trace: [],
    signals: [],
    exams: [],
    inputs: [saved],
  };
  expect(verifyStagedInput(base.scope, receipt, overview)).toEqual(saved);
  for (const changed of [
    { units: 13 },
    { expiresAt: advisorExam.expiresAt + 1 },
    { state: "closed" as const },
    { state: "expired" as const },
  ]) {
    expect(() =>
      verifyStagedInput(base.scope, receipt, {
        ...overview,
        inputs: [{ ...saved, advisorExam: { ...saved.advisorExam, ...changed } }],
      }),
    ).toThrow();
  }
});

it("confirms a revocation only against the requested order, exact receipt and a fresh closed grant", () => {
  const cmd = { ...context, workOrderId: "exam" };
  const reply = {
    workOrderId: "exam",
    requestId: cmd.requestId,
    state: "closed",
    closedCount: 1,
    commitSeq: 18,
  };
  const item = {
    workOrderId: "exam",
    parentOrderId: null,
    units: 5,
    returned: 3,
    state: "closed" as const,
    descendants: 0,
    running: false,
    unsettled: true,
  };
  const current = { branchId: "main", commitSeq: 19, delegations: [item] } as OwnerOverview;
  expect(verifyRevocation(cmd, reply, current)).toEqual({ commitSeq: 18, closedCount: 1 });
  for (const change of [
    { workOrderId: "other" },
    { requestId: "other" },
    { closedCount: 0 },
    { state: "active" },
    { commitSeq: 20 },
  ])
    expect(() => verifyRevocation(cmd, { ...reply, ...change }, current)).toThrow();
  for (const view of [
    { ...current, branchId: "other" },
    { ...current, delegations: [item, item] },
    { ...current, delegations: [] },
    { ...current, delegations: [{ ...item, state: "active" as const }] },
  ])
    expect(() => verifyRevocation(cmd, reply, view)).toThrow();
  expect(
    canGrantAllowance(
      {
        ...current,
        allowances: [],
        trace: [],
        accounts: [{ subjectId: "exam" }],
        inputs: [{ workOrderId: "exam", path: "goal.md", managed: false }],
      } as OwnerOverview,
      "exam",
    ),
  ).toBe(false);
});
