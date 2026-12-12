import {
  parseSobolInput,
  type OwnerOverview,
  type SobolInput,
} from "@t3tools/contracts/sobol-office";
import type { Entity, Expected, Scope } from "./model";

export type Account = OwnerOverview["accounts"][number];
export type GoalDraft = {
  title: string;
  description: string;
  assigneeId: string;
  criterion: string;
  verification: string;
};
type Context = { scope: Scope; expected: Expected; requestId: string };

export function goalRequest(context: Context, draft: GoalDraft, members: readonly Entity[]) {
  if (
    context.scope.extent !== "subtree" ||
    !members.some((e) => e.kind === "matryoshka" && e.id === draft.assigneeId)
  ) {
    throw Error("Выберите ответственного из текущего дома.");
  }
  if (
    ![draft.title, draft.description, draft.criterion, draft.verification].every((v) => v.trim())
  ) {
    throw Error("Укажите цель, описание, критерий и способ проверки.");
  }
  return parseSobolInput("workOrder.create", {
    ...context,
    args: {
      title: draft.title.trim(),
      description: draft.description.trim(),
      priority: "normal",
      parentWorkOrderId: null,
      assigneeId: draft.assigneeId,
      criteria: {
        kind: "draft",
        draft: {
          items: [
            {
              id: "completion",
              description: draft.criterion.trim(),
              required: true,
              verification: { kind: "domain", instruction: draft.verification.trim() },
            },
          ],
        },
      },
    },
  });
}

function difference(limit: number | null, spent: number | null, reserved: number | null) {
  if (limit === null || spent === null || reserved === null) return null;
  const left = limit - spent - reserved;
  return Number.isSafeInteger(left) ? left : null;
}

export function remaining({ limit, spent, reserved }: Account) {
  const available =
    limit.money &&
    reserved.money &&
    spent.money &&
    limit.money.currency === reserved.money.currency &&
    limit.money.currency === spent.money.currency
      ? difference(limit.money.minorUnits, spent.money.minorUnits, reserved.money.minorUnits)
      : null;
  return {
    money:
      available === null || !limit.money
        ? null
        : { minorUnits: available, currency: limit.money.currency },
    tokens: difference(limit.tokens, spent.tokens, reserved.tokens),
    wallTimeMs: difference(limit.wallTimeMs, spent.wallTimeMs, reserved.wallTimeMs),
  };
}

export function limits(tokens: string, minutes: string) {
  const wallTimeMs = Number(minutes) * 60_000;
  if (
    ![Number(tokens), Number(minutes), wallTimeMs].every((v) => Number.isSafeInteger(v) && v > 0)
  ) {
    throw Error("Задайте положительное целое число токенов и минут.");
  }
  return { tokens: Number(tokens), wallTimeMs, money: null };
}

export function allocate(
  context: Context,
  source: Account,
  targetId: string,
  tokens: string,
  minutes: string,
) {
  const amount = limits(tokens, minutes);
  const left = remaining(source);
  if (
    !targetId ||
    source.subjectId === targetId ||
    source.limit.money ||
    left.tokens === null ||
    left.wallTimeMs === null ||
    amount.tokens > left.tokens ||
    amount.wallTimeMs > left.wallTimeMs
  ) {
    throw Error(
      "Для локального выделения нужен достаточный подтверждённый остаток токенов и времени.",
    );
  }
  const input: SobolInput<"budget.allocate"> = {
    ...context,
    args: {
      amount,
      sourceBudgetId: source.id,
      sourceBudgetRevision: source.revision,
      sourceScope: context.scope,
      targetScope: { ...context.scope, rootId: targetId, extent: "subtree" },
      targetExpected: context.expected,
    },
  };
  return parseSobolInput("budget.allocate", input);
}
