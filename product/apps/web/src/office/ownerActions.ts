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

// The local wall time is interpreted once at review. Retries reuse this exact instant.
export function localDeadline(value: string) {
  if (value === "") return undefined;
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value);
  const date = new Date(value);
  const parts = [
    date.getFullYear(),
    date.getMonth() + 1,
    date.getDate(),
    date.getHours(),
    date.getMinutes(),
  ];
  if (!match || !(date.getTime() > 0) || parts.some((v, i) => v !== Number(match[i + 1]))) {
    throw Error("Проверьте дату и время в вашем часовом поясе.");
  }
  return date.getTime();
}

export function deadlineLabel(ms: number) {
  return new Date(ms).toLocaleString("ru-RU", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    timeZoneName: "shortOffset",
  });
}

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

function positiveUnits(value: string) {
  if (!/^[1-9][0-9]*$/.test(value) || !Number.isSafeInteger(Number(value)))
    throw Error("Задайте положительное целое число расчётных единиц XTS.");
  return Number(value);
}
export function opening(
  tokens: string,
  minutes: string,
  estimate?: { units: string; input: string; output: string },
) {
  const base = limits(tokens, minutes);
  if (!estimate)
    return { amount: base, tariff: { inputTokenMinorUnits: 0, outputTokenMinorUnits: 0 } };
  const inputTokenMinorUnits = positiveUnits(estimate.input);
  const outputTokenMinorUnits = positiveUnits(estimate.output);
  if (!Number.isSafeInteger(Math.max(inputTokenMinorUnits, outputTokenMinorUnits) * base.tokens))
    throw Error("Сумма по тарифу слишком велика для точного учёта.");
  return {
    amount: {
      ...base,
      money: { currency: "XTS" as const, minorUnits: positiveUnits(estimate.units) },
    },
    tariff: { inputTokenMinorUnits, outputTokenMinorUnits },
  };
}

export function allocate(
  context: Context,
  source: Account,
  targetId: string,
  tokens: string,
  minutes: string,
  units?: string,
) {
  const left = remaining(source);
  const money =
    source.limit.money?.currency === "XTS"
      ? { currency: "XTS", minorUnits: positiveUnits(units ?? "") }
      : null;
  if (
    source.limit.money &&
    (!money ||
      !left.money ||
      left.money.currency !== money.currency ||
      left.money.minorUnits < money.minorUnits)
  )
    throw Error("Проверьте остаток расчётных единиц XTS.");
  const amount = { ...limits(tokens, minutes), money };
  if (
    !targetId ||
    source.subjectId === targetId ||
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

export type ExamLimit = { units: number; expiresAt: number };
export type StageIntent = Context & { workOrderId: string; advisorExam?: ExamLimit };

export function examLimit(requests: string, localExpiry: string, now: number): ExamLimit {
  const units = Number(requests);
  if (!/^[1-9][0-9]{0,3}$/.test(requests) || units > 1000)
    throw Error("Укажите от 1 до 1000 запросов к модели.");
  const end = localDeadline(localExpiry);
  if (!end || end <= now) throw Error("Укажите время окончания экзамена в будущем.");
  return { units, expiresAt: Math.floor(end / 1000) };
}

function sameLimit(expected: ExamLimit | undefined, actual: ExamLimit | undefined) {
  return expected === undefined
    ? actual === undefined
    : expected.units === actual?.units && expected.expiresAt === actual.expiresAt;
}
type Staged = {
  purpose?: string;
  advisorExam?: ExamLimit;
  workOrderId: string;
  requestId?: string;
  reviewInputPath: string;
  inputs: { path: string; digest: string }[];
  branchRevision: number;
  commitSeq: number;
};

export function readStagedInput(input: StageIntent, response: unknown) {
  const result = response as Staged;
  const file =
    Array.isArray(result?.inputs) && result.inputs.length === 1 ? result.inputs[0] : null;
  if (
    !file ||
    result.workOrderId !== input.workOrderId ||
    (result.requestId !== undefined && result.requestId !== input.requestId) ||
    !sameLimit(input.advisorExam, result.advisorExam) ||
    (result.purpose === "advisor-qualification") !== !!input.advisorExam ||
    (input.advisorExam && result.requestId !== input.requestId) ||
    result.reviewInputPath !== "goal.md" ||
    file.path !== result.reviewInputPath ||
    !/^sha256:[a-f0-9]{64}$/.test(file.digest) ||
    !Number.isSafeInteger(result.commitSeq) ||
    result.commitSeq < 1 ||
    !Number.isSafeInteger(result.branchRevision) ||
    result.branchRevision <= input.expected.branchRevision
  ) {
    throw Error("Нет подтверждения записи задания. Сверьте его с текущей версией поручения.");
  }
  return {
    workOrderId: result.workOrderId,
    ...(input.advisorExam ? { advisorExam: input.advisorExam } : {}),
    path: file.path,
    digest: file.digest,
    commitSeq: result.commitSeq,
  };
}

export function verifyStagedInput(
  scope: Scope,
  receipt: ReturnType<typeof readStagedInput>,
  overview: OwnerOverview,
) {
  const matches = overview.inputs?.filter(
    (item) => item.workOrderId === receipt.workOrderId && item.path === receipt.path,
  );
  if (
    scope.branchId !== overview.branchId ||
    receipt.commitSeq > overview.commitSeq ||
    matches?.length !== 1 ||
    matches[0]?.digest !== receipt.digest ||
    !sameLimit(receipt.advisorExam, matches[0].advisorExam) ||
    (receipt.advisorExam && (!matches[0].managed || matches[0].advisorExam?.state !== "active"))
  ) {
    throw Error("Сохранённое задание пока не удалось сверить. Обновите сводку перед запуском.");
  }
  return matches[0];
}

export type AllowanceIntent = StageIntent & { units: number; childUnits: number };

export function allowanceIntent(
  context: StageIntent,
  units: number,
  childUnits: number,
): AllowanceIntent {
  if (
    !Number.isSafeInteger(units) ||
    !Number.isSafeInteger(childUnits) ||
    units > 1000 ||
    units < 2 ||
    childUnits < 1 ||
    childUnits >= units
  )
    throw Error(
      "Всего нужно от 2 до 1000 попыток. На дочернее поручение выделите минимум одну попытку и меньше общего лимита.",
    );
  return { ...context, units, childUnits };
}

export function canGrantAllowance(overview: OwnerOverview, id: string) {
  return (
    overview.allowances !== undefined &&
    !overview.allowances.some((item) => item.workOrderId === id) &&
    !overview.delegations?.some((item) => item.workOrderId === id) &&
    overview.inputs?.some(
      (item) => item.workOrderId === id && item.path === "goal.md" && !item.managed,
    ) &&
    overview.accounts.some((account) => account.subjectId === id) &&
    !overview.trace.some((run) => run.workOrderId === id) &&
    overview.goals.some((goal) => goal.id === id && goal.decision !== "complete")
  );
}

export function verifyAllowance(input: AllowanceIntent, reply: unknown, overview: OwnerOverview) {
  const grant = reply as NonNullable<OwnerOverview["allowances"]>[number];
  const matches = overview.allowances?.filter((item) => item.workOrderId === input.workOrderId);
  const saved = matches?.[0];
  if (
    !grant ||
    overview.branchId !== input.scope.branchId ||
    !saved ||
    matches?.length !== 1 ||
    input.workOrderId !== grant.workOrderId ||
    grant.units !== input.units ||
    grant.childUnits !== input.childUnits ||
    !/^sha256:[a-f0-9]{64}$/.test(grant.profileDigest) ||
    grant.profileDigest !== saved.profileDigest ||
    saved.units !== grant.units ||
    saved.childUnits !== grant.childUnits
  ) {
    throw Error(
      "Не удалось сверить полномочия для этого поручения. До запуска проверьте сохранённые ограничения.",
    );
  }
  return { ...saved, commitSeq: overview.commitSeq };
}

// A lost reply is not a failed write. A matching summary proves the limits
// currently in force, not who submitted them or which request committed them.
export function allowanceReadback(input: AllowanceIntent, fresh: OwnerOverview | null) {
  if (!fresh || fresh.branchId !== input.scope.branchId || !Array.isArray(fresh.allowances))
    return "unknown";
  const entries = fresh.allowances.filter((item) => item.workOrderId === input.workOrderId);
  const grant = entries[0];
  if (!grant) return canGrantAllowance(fresh, input.workOrderId) ? "retry" : "unknown";
  if (entries.length !== 1 || !/^sha256:[a-f0-9]{64}$/.test(grant.profileDigest)) return "unknown";
  return grant.units === input.units && grant.childUnits === input.childUnits
    ? "matches"
    : "conflict";
}

export type RevocationIntent = Context & { workOrderId: string };
export type Grant = NonNullable<OwnerOverview["delegations"]>[number];

export function currentGrant(overview: OwnerOverview | null, id: string) {
  const matches = overview?.delegations?.filter((g) => g.workOrderId === id);
  return matches?.length === 1 ? matches[0] : undefined;
}

export function verifyRevocation(input: RevocationIntent, reply: unknown, overview: OwnerOverview) {
  const r = reply as {
    requestId: string;
    workOrderId: string;
    closedCount: number;
    state: string;
    commitSeq: number;
  };
  const item = currentGrant(overview, input.workOrderId);
  if (
    !r ||
    r.requestId !== input.requestId ||
    r.workOrderId !== input.workOrderId ||
    r.state !== "closed" ||
    !Number.isSafeInteger(r.closedCount) ||
    r.closedCount < 1 ||
    !Number.isSafeInteger(r.commitSeq) ||
    r.commitSeq <= 0 ||
    overview.commitSeq < r.commitSeq ||
    overview.branchId !== input.scope.branchId ||
    item?.state !== "closed" ||
    overview.allowances?.some((a) => a.workOrderId === input.workOrderId) ||
    overview.inputs?.some(
      (a) =>
        a.workOrderId === input.workOrderId && a.advisorExam && a.advisorExam.state !== "closed",
    )
  )
    throw Error("Статус разрешения не подтверждён. Сверьте его с текущей сводкой.");
  return { commitSeq: r.commitSeq, closedCount: r.closedCount };
}
