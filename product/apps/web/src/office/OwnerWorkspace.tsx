import { useEffect, useEffectEvent, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { uuidV4Unsafe } from "effect/crypto/SecureRandom";
import { settlePromise } from "@t3tools/client-runtime/state/runtime";
import type { EnvironmentId } from "@t3tools/contracts";
import type {
  OwnerOverview,
  OwnerProfileIntent,
  SobolInput,
} from "@t3tools/contracts/sobol-office";
import { Alert, AlertDescription, AlertTitle } from "../components/ui/alert";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Textarea } from "../components/ui/textarea";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "../components/ui/table";
import { ProjectSetup } from "./ProjectSetup";
import { GoalBrief, type Brief } from "./GoalBrief";
import { OfficeChoice } from "./OfficeChoice";
import { label, officeReadError, receiptError, trialNotice } from "./OwnerLabels";
import { checked, type Call, type Expected, type Receipt, type Scope } from "./model";
import {
  createTimedGoal,
  fundOrganization,
  grantAllowance,
  revokeAllowance,
  stageGoal,
  ownerOverview,
  setOwnerProfile,
  type FirstFunding,
} from "./native";
import { indexOffice } from "./organization";
import {
  allocate,
  goalRequest,
  deadlineLabel,
  localDeadline,
  opening,
  remaining,
  verifyStagedInput,
  examLimit,
  type ExamLimit,
  verifyAllowance,
  allowanceReadback,
  canGrantAllowance,
  allowanceIntent,
  currentGrant,
  verifyRevocation,
  type RevocationIntent,
  type Grant,
  type AllowanceIntent,
  type StageIntent,
  type Account,
} from "./ownerActions";
import type { Page } from "./read";

type Props = {
  environmentId: EnvironmentId;
  scope: Scope;
  call: Call;
  page: Page;
  selected: string | undefined;
  expected: Expected | null;
  onReceipt: (receipt: Receipt) => void;
  onVerification?: (unconfirmed: boolean) => void;
  restoreAllowance?: AllowanceIntent | null;
  onAllowance?: (input: AllowanceIntent | null) => void;
  inspect: (id: string) => void;
  reload: () => void;
  loadMore: () => void;
  reviewOperation: (operation: "structure.change" | "scope.resume" | "scope.pause") => void;
};
type ProfileMethod = NonNullable<OwnerOverview["methods"]>[number];
type MethodCheck = { method: ProfileMethod; commitSeq: number; modelId: string };
function sameVersion(a: ProfileMethod, b: ProfileMethod) {
  return a.memberId === b.memberId && a.digest === b.digest && a.parent === b.parent;
}
function methodAction(method: ProfileMethod) {
  return (
    (method.action === "adopt" ? "Применить процедуру" : "Откатить процедуру") +
    " «" +
    method.title +
    "»"
  );
}
function methodStatus(
  check: MethodCheck,
  active: OwnerOverview | null,
  modelId: string | null | undefined,
) {
  const { method, commitSeq } = check;
  if (!active || active.commitSeq < commitSeq)
    return "Сверяем версию процедуры с данными организации…";
  const canRevert = active.methods?.some((m) => m.action === "revert" && sameVersion(m, method));
  if (modelId !== check.modelId || canRevert !== (method.action === "adopt"))
    return "Изменение записано, но текущую версию процедуры подтвердить не удалось. Обновите сводку и проверьте профиль.";
  return (
    (method.action === "adopt" ? "Применение проверено" : "Откат проверен") +
    " на срезе " +
    active.commitSeq +
    ". Перед запуском проверьте допуск к роли."
  );
}
type Pending = { summary: string } & (
  | { action: "workOrder.create"; input: SobolInput<"workOrder.create"> & { deadlineMs?: number } }
  | { action: "owner.fund"; input: FirstFunding }
  | { action: "budget.allocate"; input: SobolInput<"budget.allocate"> }
  | { action: "owner.stage"; input: StageIntent; brief: Brief }
  | { action: "owner.allowance"; input: AllowanceIntent }
  | { action: "owner.revoke"; input: RevocationIntent; grant: Grant }
  | { action: "owner.profile"; input: OwnerProfileIntent; method?: ProfileMethod }
);
function reviewAllowance(input: AllowanceIntent): Pending {
  return {
    action: "owner.allowance",
    input,
    summary:
      "Всего попыток с учётом родительского поручения — " +
      input.units +
      ". На каждое дочернее поручение — " +
      input.childUnits +
      " из общего лимита.",
  };
}
const allowanceLimits =
  "Разрешается читать только goal.md и по одному разу записать результат в results/result.txt и исправление в results/corrected.txt. Перезапись исключена. Платные вызовы не разрешены. Потребуется независимая приёмка.";
const forecast = {
  continue: "Можно продолжать",
  switch: "Рекомендуется смена профиля",
  wait: "Отложить до пополнения",
  escalate: "Нужно решение владельца",
  unknown: "Прогноз недоступен",
  complete: "Завершено",
};
const routeReason: Record<string, string> = {
  forbidden: "Нет разрешения",
  unqualified: "Нет действующего допуска",
  offline: "Среда недоступна",
  unfunded: "Нет бюджета",
  reconcile: "Нужна сверка расходов",
  "unknown-history": "Недостаточно истории",
  "unknown-estimate": "Нет оценки работы",
  "unknown-telemetry": "Нет данных о потреблении",
  "unknown-price": "Неизвестен тариф",
  busy: "Среда занята",
  deadline: "Не укладывается в срок",
  budget: "Не хватает бюджета",
  limit: "Превышен лимит",
  pace: "Нужно снизить темп",
};
const value = (n: number | null) => (n === null ? "Нет данных" : n.toLocaleString("ru-RU"));
function amount(a: Account["limit"]) {
  const parts = [
    a.tokens !== null && value(a.tokens) + " ток.",
    a.wallTimeMs !== null && value(a.wallTimeMs / 1000) + "\u00a0с",
    a.money && value(a.money.minorUnits) + " мин. ед. " + a.money.currency,
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "Нет данных";
}
const runtime = (harness: string) =>
  harness === "hermes" ? "Hermes Agent" : harness === "opencode" ? "OpenCode" : harness;
const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

// The page and all its data must disappear when the stream is invalidated.
// While re-authorizing, show only the state of the owner's last submission.
export function AllowanceWaiting({ reload }: { reload: () => void }) {
  return (
    <section className="so-owner">
      <section className="so-confirm" aria-label="Сверка полномочий">
        <h3>Проверяем сохранение полномочий</h3>
        <p role="alert">
          Подтверждение изменения не получено. Запрос мог выполниться. Дождитесь свежей сводки или
          запустите сверку ещё раз.
        </p>
        <div className="so-toolbar">
          <Button disabled>Повторить этот запрос</Button>
          <Button variant="outline" onClick={reload}>
            Сверить полномочия
          </Button>
          <Button variant="ghost" disabled>
            Назад
          </Button>
        </div>
      </section>
    </section>
  );
}

export function OwnerWorkspace({
  environmentId,
  scope,
  call,
  page,
  selected,
  expected,
  onReceipt,
  onVerification,
  restoreAllowance,
  onAllowance,
  inspect,
  reload,
  loadMore,
  reviewOperation,
}: Props) {
  const [readId, reread] = useState(0);
  const [summary, show] = useState<{ data: OwnerOverview; readId: number } | null>(null);
  const overview = summary?.readId === readId ? summary.data : null;
  const [failure, fail] = useState("");
  const [notice, notify] = useState("");
  const [methodCheck, checkMethod] = useState<MethodCheck | null>(null);
  const [formError, warn] = useState("");
  const [pending, review] = useState<Pending | null>(() =>
    restoreAllowance ? reviewAllowance(restoreAllowance) : null,
  );
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const [inFlight, busy] = useState(false);
  const sending = useRef(false);
  const reviewRegion = useRef<HTMLElement>(null);
  const [uncertain, reconcile] = useState(!!restoreAllowance);
  const verifying = uncertain || !!failure;
  useEffect(() => {
    onVerification?.(verifying);
    return () => onVerification?.(false);
  }, [verifying, onVerification]);

  function checkAgain() {
    // Invalidate even a previously successful read of the same cut. A delayed
    // response to a read started before the write cannot authorize a retry.
    fail("");
    reread((id) => id + 1);
  }
  const [action, choose] = useState<Pending["action"] | null>(
    restoreAllowance ? "owner.allowance" : null,
  );
  const [memberId, setMember] = useState(() =>
    page.snapshot.data.entities.some((e) => e.id === selected && e.kind === "matryoshka")
      ? selected
      : page.snapshot.data.advisorId,
  );
  const [profileId, setProfile] = useState("");
  const [sourceId, setSource] = useState("");
  const [targetId, setTarget] = useState("");
  const [allowanceId, setAllowanceId] = useState(restoreAllowance?.workOrderId ?? "");
  const [units, setUnits] = useState("");
  const [childUnits, setChildUnits] = useState("");
  const [priced, setPriced] = useState(false);
  const [xts, setXts] = useState("");
  const [inRate, setInRate] = useState("");
  const [outRate, setOutRate] = useState("");
  function resetEstimate() {
    setPriced(false);
    setXts("");
    setInRate("");
    setOutRate("");
  }
  const [tokens, setTokens] = useState("");
  const [minutes, setMinutes] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [criterion, setCriterion] = useState("");
  const [deadline, setDeadline] = useState("");
  const [verification, setVerification] = useState("");
  const seq = page.snapshot.readPoint.commitSeq;
  const { entities } = page.snapshot.data;
  const { byId, path } = indexOffice(entities);
  const members = entities.filter((e) => e.kind === "matryoshka");
  const member = members.find((e) => e.id === memberId);
  const operations = page.capabilities.availableOperations;
  const active =
    overview?.commitSeq === seq && overview.branchId === scope.branchId ? overview : null;
  const waitingForAllowance = pending?.action === "owner.allowance" && uncertain && !active;
  useEffect(() => {
    if (pending && !waitingForAllowance) reviewRegion.current?.focus();
  }, [pending, waitingForAllowance]);
  const profiles =
    active?.profiles.filter((p) => page.capabilities.allowedModelIds.includes(p.modelId)) ?? [];
  const profile = profiles.find((p) => p.modelId === profileId);
  const methods = active?.methods?.filter((item) => item.memberId === member?.id) ?? [];
  const currentProfile = profiles.find((p) => p.modelId === member?.modelId);
  const isAutomatic = !!member && active?.automaticMembers?.includes(member.id) === true;
  const canAutomate =
    !!member &&
    !isAutomatic &&
    !!currentProfile &&
    active?.automaticEligible?.includes(member.id) === true;
  const exams =
    active && member && profile
      ? active.exams.filter((e) => e.memberId === member.id && e.modelId === profile.modelId)
      : [];
  const sources =
    active?.accounts.filter(
      (a) =>
        (!a.limit.money || a.limit.money.currency === "XTS") &&
        a.limit.tokens !== null &&
        a.limit.wallTimeMs !== null,
    ) ?? [];
  const source = sourceId
    ? sources.find((a) => a.id === sourceId)
    : sources.length === 1
      ? sources[0]
      : undefined;
  const targets = entities.filter(
    (e) =>
      (e.kind === "order" || e.kind === "organization" || e.kind === "matryoshka") &&
      source &&
      path(e).some((part) => part.id === source.subjectId) &&
      !active?.accounts.some((a) => a.subjectId === e.id),
  );
  const target = targets.find((e) => e.id === targetId);
  const pausedGoal = (id: string) =>
    page.currentBranch?.executionState === "paused" || byId.get(id)?.executionState === "paused";
  const allowanceTitle =
    active?.briefs?.find((item) => item.workOrderId === allowanceId)?.title ??
    byId.get(allowanceId)?.title;
  const accountName = (id: string) => byId.get(id)?.title ?? id;
  const name = (id: string) => active?.profiles.find((p) => p.modelId === id)?.model ?? id;
  const profileName = (id: string) => {
    const current = active?.profiles.find((p) => p.modelId === id);
    return current ? [runtime(current.harness), current.model, current.effort].join(" · ") : id;
  };
  const destination = (e: (typeof entities)[number]) =>
    path(e)
      .map((part) => part.title)
      .join(" / ");
  // Disambiguate repeated titles consistently in the ledger, picker and confirmation.
  const labels = new Map<string, string>();
  const matches = new Map<string, Account[]>();
  for (const account of active?.accounts ?? []) {
    const title = accountName(account.subjectId);
    const group = matches.get(title) ?? [];
    group.push(account);
    matches.set(title, group);
  }
  for (const [title, accounts] of matches) {
    if (accounts.length === 1) continue;
    const paths = accounts.map(({ subjectId }) => {
      const entity = byId.get(subjectId);
      return entity ? destination(entity) : title;
    });
    const distinct = new Set(paths).size === paths.length;
    accounts.forEach((a, i) =>
      labels.set(a.id, distinct ? paths[i]! : paths[i]! + " · счёт " + (i + 1)),
    );
  }
  const ledgerName = (a: Account) => labels.get(a.id) ?? accountName(a.subjectId);
  const refreshPage = useEffectEvent(reload);
  const requestedCut = useRef<number | null>(null);
  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    let attempts = 0;
    async function read() {
      try {
        const response = await ownerOverview(environmentId, scope);
        if (!current) return;
        if (response.commitSeq !== seq || response.branchId !== scope.branchId) {
          fail("Состояние изменилось. Обновите сводку, чтобы сверить лимиты и действия.");
          show(null);
          if (
            uncertain &&
            response.branchId === scope.branchId &&
            response.commitSeq > seq &&
            requestedCut.current !== response.commitSeq
          ) {
            requestedCut.current = response.commitSeq;
            refreshPage();
          }
          return;
        }
        requestedCut.current = null;
        fail("");
        show({ data: response, readId });
      } catch (error) {
        if (!current) return;
        show(null);
        fail(officeReadError(errorText(error)));
        // Only retry the read, never the owner's command.
        if (uncertain && attempts < 5) timer = setTimeout(read, 250 * 2 ** attempts++);
      }
    }
    void read();
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [scope, environmentId, seq, page.capabilities, readId, uncertain]);

  // One bounded, cut-matched summary read for the whole workspace. Orders outside that
  // page or lacking history have unknown plan state, never an inferred missing plan.
  const [planSummary, setPlanSummary] = useState<{
    scope: Scope;
    seq: number;
    available: Set<string>;
  } | null>(null);
  const canListPlans =
    !!active?.inputs?.some((file) => !file.managed) && operations.includes("workOrders.list");
  useEffect(() => {
    if (!canListPlans) return;
    let current = true;
    void call("workOrders.list", {
      scope,
      readPoint: { mode: "at", branchId: scope.branchId, commitSeq: seq },
      args: {},
      page: { limit: 200 },
    })
      .then((reply) => {
        const result = checked(reply);
        if (
          !current ||
          result.readPoint.branchId !== scope.branchId ||
          result.readPoint.commitSeq !== seq
        )
          return;
        setPlanSummary({
          scope,
          seq,
          available: new Set(
            result.data.items.filter((order) => order.planRef).map((order) => order.id),
          ),
        });
      })
      .catch(() => {
        if (current) setPlanSummary(null);
      });
    return () => {
      current = false;
    };
  }, [scope, seq, canListPlans, call]);
  const planned =
    canListPlans && planSummary?.scope === scope && planSummary.seq === seq
      ? planSummary.available
      : undefined;

  function prepare() {
    if (!active || !expected || pending) return;
    warn("");
    const context = { scope, expected, requestId: uuidV4Unsafe() };
    try {
      if (
        action === "owner.allowance" &&
        allowanceTitle &&
        pausedGoal(allowanceId) &&
        canGrantAllowance(active, allowanceId)
      ) {
        const input = allowanceIntent(
          { ...context, workOrderId: allowanceId },
          Number(units),
          Number(childUnits),
        );
        review(reviewAllowance(input));
      } else if (action === "workOrder.create" && member && operations.includes(action)) {
        const deadlineMs = localDeadline(deadline);
        const input = goalRequest(
          context,
          { title, description, criterion, verification, assigneeId: member.id },
          members,
        );
        review({
          action,
          input: deadlineMs === undefined ? input : { ...input, deadlineMs },
          summary:
            "Поставить цель «" +
            title +
            "». Ответственный — " +
            destination(member) +
            ". Бюджет можно выделить отдельно.",
        });
      } else if (action === "owner.fund" && active.canFund) {
        const { amount, tariff } = opening(
          tokens,
          minutes,
          priced ? { units: xts, input: inRate, output: outRate } : undefined,
        );
        review({
          action,
          input: {
            ...context,
            amount,
            tariff,
          },
          summary:
            "Первый локальный лимит организации — " +
            value(amount.tokens) +
            " токенов на " +
            minutes +
            " мин. Денежный бюджет не выделяется." +
            (amount.money
              ? " Лимит в расчётных единицах XTS — " +
                value(amount.money.minorUnits) +
                ". Входной токен — " +
                tariff.inputTokenMinorUnits +
                ", выходной — " +
                tariff.outputTokenMinorUnits +
                ". Тариф общий для всех профилей."
              : ""),
        });
      } else if (action === "budget.allocate" && source && target && operations.includes(action)) {
        const input = allocate(context, source, target.id, tokens, minutes, xts);
        review({
          action,
          input,
          summary:
            "Перенести " +
            amount(input.args.amount) +
            " со счёта «" +
            ledgerName(source) +
            "» получателю «" +
            destination(target) +
            "». Доступный остаток источника уменьшится.",
        });
      } else if (
        action === "owner.profile" &&
        member &&
        profile &&
        member.executionState === "paused"
      ) {
        review({
          action,
          input: { ...context, args: { entityId: member.id, modelId: profile.modelId } },
          summary:
            (isAutomatic ? "Автоматический выбор будет выключен. " : "") +
            destination(member) +
            " получит профиль " +
            runtime(profile.harness) +
            " · " +
            profile.model +
            " · " +
            profile.effort +
            ". Скрытый контекст другой среды не переносится. Запуск оформляется отдельно.",
        });
      } else warn("Проверьте доступность выбранного действия, исполнителя и ресурсов.");
    } catch (error) {
      warn(errorText(error));
    }
  }

  function prepareMethod(method: ProfileMethod) {
    if (
      !expected ||
      action !== "owner.profile" ||
      pending ||
      !currentProfile ||
      member?.executionState !== "paused" ||
      !methods.includes(method)
    )
      return;
    warn("");
    review({
      action,
      method,
      input: {
        scope,
        expected,
        requestId: uuidV4Unsafe(),
        args: {
          entityId: member.id,
          modelId: currentProfile.modelId,
          strategyRef: { id: method.action, digest: method.digest },
        },
      },
      summary:
        methodAction(method) +
        " для экземпляра «" +
        destination(member) +
        "». Модель сохранится — " +
        profileName(currentProfile.modelId) +
        ".",
    });
  }

  function prepareAutomatic() {
    if (
      !active ||
      !expected ||
      action !== "owner.profile" ||
      pending ||
      !member ||
      !canAutomate ||
      !currentProfile ||
      member.executionState !== "paused"
    )
      return;
    warn("");
    review({
      action,
      input: {
        scope,
        expected,
        requestId: uuidV4Unsafe(),
        args: { entityId: member.id, modelId: currentProfile.modelId, automatic: true },
      },
      summary:
        "Включить автоматический выбор для «" +
        destination(member) +
        "». Вместо закреплённого профиля " +
        profileName(currentProfile.modelId) +
        " при следующем запуске будут сравниваться доступные профили с подтверждённым допуском. Без подходящего профиля работа останется на паузе. Бюджет и полномочия не изменятся.",
    });
  }

  function prepareBrief(brief: Brief, advisorExam?: ExamLimit) {
    if (
      !active ||
      !expected ||
      action ||
      pending ||
      (advisorExam && !active.advisorExamEligible?.includes(brief.workOrderId)) ||
      active.inputs?.some((item) => item.workOrderId === brief.workOrderId) ||
      active.trace.some((run) => run.workOrderId === brief.workOrderId)
    )
      return;
    begin("owner.stage");
    review({
      action: "owner.stage",
      brief,
      input: {
        scope,
        expected,
        requestId: uuidV4Unsafe(),
        workOrderId: brief.workOrderId,
        ...(advisorExam ? { advisorExam } : {}),
      },
      summary: advisorExam
        ? "Разрешить экзамен Советника по заданию «" + brief.title + "»."
        : "Подготовить задание «" + brief.title + "» для первого запуска.",
    });
  }

  function reviewRevocation(grant: Grant, title: string) {
    if (!expected || action || !active || grant.state === "closed") return;
    begin("owner.revoke");
    review({
      action: "owner.revoke",
      grant,
      input: { scope, expected, requestId: uuidV4Unsafe(), workOrderId: grant.workOrderId },
      summary: "Отозвать разрешение для цели «" + title + "»?",
    });
  }

  async function send(intent: Pending) {
    if (intent.action === "owner.revoke") {
      const reply = await revokeAllowance(environmentId, intent.input);
      return verifyRevocation(intent.input, reply, await ownerOverview(environmentId, scope));
    }
    if (intent.action === "owner.allowance") {
      const reply = await grantAllowance(environmentId, intent.input);
      const overview = await ownerOverview(environmentId, scope);
      return verifyAllowance(intent.input, reply, overview);
    }
    if (intent.action === "owner.stage") {
      const receipt = await stageGoal(environmentId, intent.input);
      const overview = await ownerOverview(environmentId, scope);
      const staged = verifyStagedInput(scope, receipt, overview);
      return { ...receipt, managed: staged.managed };
    }
    if (intent.action === "owner.fund") return fundOrganization(environmentId, intent.input);
    if (intent.action === "owner.profile") return setOwnerProfile(environmentId, intent.input);
    if (intent.action === "workOrder.create" && intent.input.deadlineMs !== undefined) {
      return createTimedGoal(environmentId, {
        ...intent.input,
        deadlineMs: intent.input.deadlineMs,
      });
    }
    if (intent.action === "budget.allocate") return call(intent.action, intent.input);
    return call(intent.action, intent.input);
  }

  async function submit(lookup = false) {
    if (sending.current || !pending || (!lookup && !canSubmit)) return;
    sending.current = true;
    busy(true);
    warn("");
    if (pending.action === "owner.allowance") onAllowance?.(pending.input);
    const { requestId } = pending.input;
    const outcome = await settlePromise(async () => {
      if (!lookup) return send(pending);
      const response = checked(
        await call("operation.get", {
          scope,
          readPoint: { mode: "live" },
          args: { requestId },
        }),
      );
      return response.data.receipt;
    });
    if (!mounted.current && pending.action === "owner.allowance") return;
    busy(false);
    sending.current = false;
    if (outcome._tag !== "Success") {
      reconcile(true);
      checkAgain();
      return;
    }
    const result = outcome.value;
    if (
      "status" in result &&
      (result.requestId !== requestId ||
        result.audit.operation !==
          (pending.action === "owner.profile" ? "branch.configure" : pending.action))
    ) {
      reconcile(true);
      checkAgain();
      warn("Квитанция относится к другому действию.");
      return;
    }
    if (pending.action === "owner.allowance") onAllowance?.(null);
    review(null);
    reconcile(false);
    if ("status" in result) {
      onReceipt(result);
      if (result.status !== "succeeded") {
        warn(
          receiptError(result.audit.operation, result.error) ??
            result.nextAction?.detail ??
            label(result.status) ??
            result.status,
        );
        return;
      }
      if (pending.action === "workOrder.create") {
        setTitle("");
        setDescription("");
        setCriterion("");
        setVerification("");
        setDeadline("");
        setTarget(result.resultRef?.id ?? "");
      }
    } else reload();
    choose(null);
    setTokens("");
    setMinutes("");
    resetEstimate();
    if (pending.action === "owner.profile" && pending.method) {
      checkMethod({
        method: pending.method,
        commitSeq: result.commitSeq,
        modelId: pending.input.args.modelId,
      });
      return;
    }
    notify(
      "Подтверждено на срезе " +
        result.commitSeq +
        ". " +
        ("closedCount" in result
          ? "Разрешение отозвано. Закрыто разрешений — " + result.closedCount + "."
          : "profileDigest" in result
            ? "Полномочия делегирования сохранены и сверены. Работа остаётся на паузе."
            : "managed" in result
              ? pending.action === "owner.stage" && pending.input.advisorExam
                ? "Задание, лимит и срок экзамена сверены. Исполнение остаётся на паузе."
                : "Файл goal.md сохранён и сверен. Исполнение остаётся на паузе."
              : pending.summary),
    );
  }

  function begin(next: Pending["action"] | null) {
    choose(next);
    checkMethod(null);
    warn("");
    notify("");
    setTokens("");
    setMinutes("");
    resetEstimate();
  }
  const editing = action !== null && action !== "owner.stage" && !pending;
  const pendingMethod = pending?.action === "owner.profile" ? pending.method : undefined;
  const manualProfile =
    pending?.action === "owner.profile" && !pendingMethod && !pending.input.args.automatic;
  const closing =
    pending?.action === "owner.revoke"
      ? currentGrant(active, pending.input.workOrderId)
      : undefined;
  const alreadyClosed = pending?.action === "owner.revoke" && closing?.state === "closed";
  const requiresReadback =
    pending?.action === "owner.revoke" ||
    pending?.action === "owner.allowance" ||
    pending?.action === "owner.fund" ||
    pending?.action === "owner.stage";
  const outdated =
    pending &&
    (!uncertain || requiresReadback) &&
    expected &&
    (expected.branchRevision !== pending.input.expected.branchRevision ||
      expected.policyRevision !== pending.input.expected.policyRevision ||
      expected.activationGeneration !== pending.input.expected.activationGeneration ||
      (active &&
        pending.action === "owner.profile" &&
        pending.input.args.automatic &&
        (!canAutomate ||
          member?.executionState !== "paused" ||
          member.id !== pending.input.args.entityId ||
          currentProfile?.modelId !== pending.input.args.modelId)) ||
      (active &&
        pending.action === "owner.profile" &&
        pendingMethod &&
        (member?.executionState !== "paused" ||
          currentProfile?.modelId !== pending.input.args.modelId ||
          !methods.some(
            (method) =>
              sameVersion(method, pendingMethod) && method.action === pendingMethod.action,
          ))));
  const recovery =
    uncertain && pending?.action === "owner.allowance"
      ? allowanceReadback(pending.input, active)
      : null;
  const savedAllowance = recovery === "matches" || recovery === "conflict";
  const canSubmit =
    !inFlight &&
    !!active &&
    !!expected &&
    !outdated &&
    (!recovery || recovery === "retry") &&
    (pending?.action !== "owner.revoke" ||
      (!!closing &&
        !alreadyClosed &&
        closing.descendants === pending.grant.descendants &&
        closing.state === pending.grant.state)) &&
    !(
      pending?.action === "owner.stage" &&
      pending.input.advisorExam &&
      (!active.advisorExamEligible?.includes(pending.input.workOrderId) ||
        pending.input.advisorExam.expiresAt * 1000 <= Date.now())
    ) &&
    !(uncertain && pending?.action === "owner.fund" && !active.canFund) &&
    !(
      uncertain &&
      pending?.action === "owner.stage" &&
      (!active.inputs ||
        active.inputs.some((item) => item.workOrderId === pending.input.workOrderId))
    );
  const branchState = page.currentBranch?.executionState;
  const control =
    branchState === "paused"
      ? "scope.resume"
      : branchState === "running" || branchState === "unavailable"
        ? "scope.pause"
        : null;
  const ownerActions = (
    <div className="so-toolbar">
      {operations.includes("workOrder.create") && (
        <Button onClick={() => begin("workOrder.create")}>Задать цель</Button>
      )}
      {active?.canFund && (
        <Button variant="outline" onClick={() => begin("owner.fund")}>
          Задать первый бюджет
        </Button>
      )}
      {sources.length > 0 && operations.includes("budget.allocate") && (
        <Button variant="outline" onClick={() => begin("budget.allocate")}>
          Распределить бюджет
        </Button>
      )}
      <Button variant="outline" onClick={() => begin("owner.profile")}>
        Профиль исполнения
      </Button>
      {operations.includes("structure.change") && (
        <Button variant="outline" onClick={() => reviewOperation("structure.change")}>
          Создать дом
        </Button>
      )}
      {control && operations.includes(control) && (
        <Button variant="outline" onClick={() => reviewOperation(control)}>
          {control === "scope.resume" ? "Возобновить работу" : "Приостановить работу"}
        </Button>
      )}
    </div>
  );
  if (waitingForAllowance) {
    return (
      <>
        {failure && (
          <Alert variant="error">
            <AlertDescription>{failure}</AlertDescription>
          </Alert>
        )}
        <AllowanceWaiting reload={checkAgain} />
      </>
    );
  }
  return (
    <section className="so-owner grid min-w-0 gap-4">
      <div>
        <h2>Цели и ресурсы</h2>
        <p className="text-muted-foreground">
          Ветвь {page.currentBranch?.name ?? scope.branchId} · срез {seq}
          {branchState === "unavailable"
            ? " · Состояние исполнения не подтверждено"
            : branchState && " · " + label(branchState)}
        </p>
      </div>
      {failure ? (
        <Alert variant="error">
          <AlertDescription>{failure}</AlertDescription>
        </Alert>
      ) : (
        !active && <p role="status">Сверяем обязательства и доступные средства…</p>
      )}
      {notice && <p role="status">{notice}</p>}
      {methodCheck && (
        <p role="status">
          Процедура «{methodCheck.method.title}» · {byId.get(methodCheck.method.memberId)?.title}.{" "}
          {methodStatus(methodCheck, active, byId.get(methodCheck.method.memberId)?.modelId)}
        </p>
      )}
      {active && expected && !action && ownerActions}
      {active?.projectReady && <p>Проект T3 подключён.</p>}
      {active?.projectReady === false &&
        expected &&
        !action &&
        (active.workspaceRoot ? (
          <ProjectSetup
            key={active.workspaceRoot}
            environmentId={environmentId}
            scope={scope}
            workspaceRoot={active.workspaceRoot}
            reload={reload}
          />
        ) : (
          <p>Рабочий проект T3 не подключён. Путь к папке установки недоступен.</p>
        ))}
      {active && !action && branchState === "paused" && (
        <p>
          {active.goals.some(
            (goal) => !active.inputs?.some((input) => input.workOrderId === goal.id),
          ) && "Подготовьте задание для каждой цели. "}
          Проверьте бюджет, проект T3 и допуск модели. Возобновление затронет всю ветвь. Для
          отдельного дома выберите его в «Обзоре».
        </p>
      )}
      {active && !expected && (
        <p>Пока нет подтверждённой версии ветви. Доступен только просмотр.</p>
      )}
      {active && page.more && (
        <div>
          <p>Исполнители и получатели бюджета показаны по первым {entities.length} записям.</p>
          <Button size="sm" variant="outline" onClick={loadMore}>
            Загрузить ещё
          </Button>
        </div>
      )}
      {pending && (
        <section
          className="so-confirm"
          ref={reviewRegion}
          tabIndex={-1}
          aria-label="Подтверждение изменения"
        >
          <h3>Проверьте изменение</h3>
          {pending.action === "owner.allowance" ? (
            <>
              <p>
                Разрешить локальное делегирование
                {allowanceTitle ? " для цели «" + allowanceTitle + "»" : ""}. {pending.summary}
              </p>
              <p>{allowanceLimits}</p>
            </>
          ) : (
            <p>{pending.summary}</p>
          )}
          {pending.action === "owner.revoke" && (
            <>
              <p>
                Лимит попыток — {pending.grant.units}. Дочерних разрешений к закрытию —{" "}
                {pending.grant.descendants}.
              </p>
              <p>
                Новые действия по этим разрешениям станут недоступны. Вернуть разрешение для этого
                поручения нельзя. Задание и история сохранятся.
              </p>
              <p>
                Отзыв не отменяет отправленные запросы. Зарезервированные средства останутся на
                счёте до сверки расходов.
              </p>
              {pending.grant.running && <p>Исполнение уже началось.</p>}
              {pending.grant.unsettled && <p>Есть неподтверждённые расходы или результаты.</p>}
              {alreadyClosed && (
                <p role="status">В текущей сводке разрешение закрыто. Повторный отзыв не нужен.</p>
              )}
            </>
          )}
          {pendingMethod && (
            <>
              <p>{pendingMethod.description}</p>
              <p>
                {pendingMethod.action === "revert"
                  ? "Вернётся исходная версия процедуры."
                  : "Процедура будет применена только к этому экземпляру."}{" "}
                Остальные матрёшки сохранят свои настройки. Работа останется на паузе. Перед
                запуском проверьте допуск к роли заново.
              </p>
            </>
          )}
          {(manualProfile || pending.action === "owner.fund") && <p>{trialNotice}</p>}
          {manualProfile && !exams.some((e) => e.status === "PASS" && e.role === member?.role) && (
            <p className="font-medium">
              Действующий допуск к этой роли не подтверждён. Вы назначаете профиль для пробы.
            </p>
          )}
          {pending.action === "owner.stage" && (
            <>
              <GoalBrief brief={pending.brief} />
              <p>
                В рабочем месте поручения будет закреплён файл goal.md с названием, описанием и
                критериями. Файлы проекта не копируются. После подготовки заменить файл нельзя.
                {!pending.input.advisorExam && " Запуск и выдача полномочий выполняются отдельно."}
              </p>
              {pending.input.advisorExam && (
                <div className="space-y-2">
                  <p>
                    Лимит запросов к локальной модели — {pending.input.advisorExam.units}.
                    Разрешение действует до{" "}
                    {deadlineLabel(pending.input.advisorExam.expiresAt * 1000)}.
                  </p>
                  <p>
                    {allowanceLimits} Делегировать задания нельзя. После подтверждения поручение
                    останется на паузе.
                  </p>
                </div>
              )}
            </>
          )}
          {pending.action === "workOrder.create" && (
            <dl>
              <dt>Результат</dt>
              <dd>{pending.input.args.description}</dd>
              <dt>Критерий приёмки</dt>
              <dd>{criterion}</dd>
              <dt>Как проверить</dt>
              <dd>{verification}</dd>
              <dt>Срок цели</dt>
              <dd>
                {pending.input.deadlineMs === undefined
                  ? "Не задан"
                  : deadlineLabel(pending.input.deadlineMs)}
              </dd>
              {pending.input.deadlineMs !== undefined && pending.input.deadlineMs <= Date.now() && (
                <dd role="status">
                  Указанный срок уже прошёл. Измените его или подтвердите просроченную цель.
                </dd>
              )}
            </dl>
          )}
          <details>
            <summary>Область и параметры</summary>
            <pre>{JSON.stringify(pending.input, null, 2)}</pre>
          </details>
          {uncertain && !savedAllowance && !alreadyClosed && (
            <p role="alert">
              Подтверждение изменения не получено. Запрос мог выполниться. До повтора сверьте
              результат с актуальными данными организации.
              {recovery === "retry" &&
                !outdated &&
                " В свежей сводке полномочий для этого поручения нет. Можно повторить тот же запрос."}
            </p>
          )}
          {savedAllowance && (
            <p role="status">
              {recovery === "matches"
                ? "В сводке подтверждены указанные лимиты. Закройте проверку и сверьте профиль поручения."
                : "Обнаружены другие действующие лимиты. Проверьте профиль поручения до запуска."}
            </p>
          )}
          {outdated && !savedAllowance && !alreadyClosed && (
            <p role="alert">
              {uncertain && !active
                ? "Состояние изменилось. Дождитесь свежей сводки или запустите сверку ещё раз."
                : "Состояние изменилось. Вернитесь назад и проверьте актуальные данные."}
            </p>
          )}
          <div className="so-toolbar">
            <Button disabled={!canSubmit} onClick={() => void submit()}>
              {inFlight ? "Передаём…" : uncertain ? "Повторить этот запрос" : "Подтвердить"}
            </Button>
            {uncertain && requiresReadback && (
              <Button variant="outline" disabled={inFlight} onClick={checkAgain}>
                {pending.action === "owner.allowance" || pending.action === "owner.revoke"
                  ? "Сверить полномочия"
                  : pending.action === "owner.stage"
                    ? "Сверить задание"
                    : "Сверить счета"}
              </Button>
            )}
            {uncertain && !requiresReadback && (
              <Button variant="outline" disabled={inFlight} onClick={() => void submit(true)}>
                Проверить квитанцию
              </Button>
            )}
            <Button
              variant="ghost"
              disabled={inFlight || (uncertain && (!requiresReadback || !active))}
              onClick={() => {
                if (
                  pending.action === "owner.stage" ||
                  pending.action === "owner.revoke" ||
                  (uncertain && pending.action === "owner.allowance")
                )
                  choose(null);
                if (pending.action === "owner.allowance") onAllowance?.(null);
                review(null);
                reconcile(false);
                warn("");
              }}
            >
              {savedAllowance || alreadyClosed ? "Закрыть проверку" : "Назад"}
            </Button>
          </div>
        </section>
      )}
      {active && editing && (
        <form
          className="grid max-w-2xl gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            prepare();
          }}
        >
          {action === "owner.allowance" && (
            <>
              <h3>Делегирование · {allowanceTitle}</h3>
              <p>{allowanceLimits}</p>
              <p>
                Лимит устанавливается один раз. В общее число входят попытки родительского и всех
                дочерних поручений.
              </p>
              <label>
                Всего попыток
                <Input
                  required
                  type="number"
                  step={1}
                  min={2}
                  max={1000}
                  value={units}
                  onChange={(event) => setUnits(event.target.value)}
                />
              </label>
              <label>
                Попыток на дочернее поручение
                <Input
                  required
                  type="number"
                  step={1}
                  min={1}
                  max={units ? Number(units) - 1 : 999}
                  value={childUnits}
                  onChange={(event) => setChildUnits(event.target.value)}
                />
              </label>
            </>
          )}
          {action === "workOrder.create" && (
            <>
              <label>
                Цель
                <Input
                  required
                  value={title}
                  maxLength={160}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              <label>
                Какой результат нужен
                <Textarea
                  required
                  rows={2}
                  maxLength={4096}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </label>
              <label>
                Критерий приёмки
                <Input
                  required
                  maxLength={1024}
                  value={criterion}
                  onChange={(e) => setCriterion(e.target.value)}
                />
              </label>
              <label>
                Как проверить результат
                <Input
                  required
                  maxLength={1024}
                  value={verification}
                  onChange={(e) => setVerification(e.target.value)}
                />
              </label>
              <label>
                Срок цели (необязательно)
                <Input
                  type="datetime-local"
                  aria-describedby="sobol-goal-zone"
                  value={deadline}
                  onChange={(e) => setDeadline(e.target.value)}
                />
              </label>
              <p id="sobol-goal-zone" className="text-sm text-muted-foreground">
                Часовой пояс устройства · {Intl.DateTimeFormat().resolvedOptions().timeZone}. Срок
                учитывается в прогнозе. Он не останавливает работу автоматически.
              </p>
            </>
          )}
          {(action === "owner.profile" || action === "workOrder.create") && (
            <OfficeChoice
              name="Ответственная матрёшка"
              value={member?.id ?? ""}
              onChange={setMember}
              options={[
                { value: "", label: "Выберите исполнителя" },
                ...members.map((e) => ({ value: e.id, label: destination(e) })),
              ]}
            />
          )}
          {action === "owner.profile" && (
            <>
              {member &&
                (isAutomatic ? (
                  <p>
                    Автоматический выбор включён. Для новых поручений сравниваются только профили с
                    действующим допуском. Чтобы снова закрепить профиль, выберите его ниже.
                  </p>
                ) : (
                  <p>
                    Текущая модель · {member.modelId ? profileName(member.modelId) : "Нет данных"}
                  </p>
                ))}
              {canAutomate && member?.executionState === "paused" && (
                <fieldset className="grid gap-2">
                  <legend>Выбор при запуске</legend>
                  <p>
                    Соболь сопоставит срок, стоимость работы и оставшийся ресурс. Если сведений не
                    хватает, автоматический запуск недоступен. Нужны результаты экзамена, измеренная
                    стоимость по тарифу и доступная квота. Обычное пополнение токенов не задаёт
                    тариф.
                  </p>
                  <Button
                    type="button"
                    variant="outline"
                    className="h-auto justify-self-start whitespace-normal"
                    disabled={!expected}
                    onClick={prepareAutomatic}
                  >
                    Включить автоматический выбор
                  </Button>
                </fieldset>
              )}
              {member?.executionState !== "paused" && (
                <p>
                  Смена возможна только на паузе. Приостановите нужную область через «Управление».
                </p>
              )}
              {methods.length > 0 && (
                <fieldset className="grid gap-3">
                  <legend>Проверенные процедуры</legend>
                  <p>Процедура меняется отдельно от модели и только для выбранной матрёшки.</p>
                  {!currentProfile && <p>Нужен доступ к текущей модели этого экземпляра.</p>}
                  {methods.map((method) => (
                    <div
                      className="grid min-w-0 gap-1 wrap-anywhere"
                      key={[method.action, method.digest, method.parent].join("/")}
                    >
                      <Button
                        type="button"
                        className="h-auto max-w-full justify-self-start whitespace-normal text-left"
                        variant="outline"
                        disabled={
                          !expected || !currentProfile || member?.executionState !== "paused"
                        }
                        onClick={() => prepareMethod(method)}
                      >
                        {methodAction(method)}
                      </Button>
                      <p>{method.description}</p>
                      <details>
                        <summary>Версии процедуры</summary>
                        <small>Проверенная версия · {method.digest}</small>
                        <small>Исходная версия · {method.parent}</small>
                      </details>
                    </div>
                  ))}
                </fieldset>
              )}
              {!profiles.length ? (
                <p>Нет доступных профилей. Проверьте конфигурацию среды и разрешённые модели T3.</p>
              ) : (
                <OfficeChoice
                  name="Среда, модель и уровень рассуждения"
                  value={profileId}
                  onChange={setProfile}
                  options={[
                    { value: "", label: "Выберите профиль" },
                    ...profiles.map((p) => ({
                      value: p.modelId,
                      label: [runtime(p.harness), p.model, p.effort, p.instanceId].join(" · "),
                    })),
                  ]}
                />
              )}
              {profile && member && (
                <div>
                  <h3>Практические экзамены профиля</h3>
                  <p>Наличие модели в списке не подтверждает допуск матрёшки к конкретной роли.</p>
                  <p>{trialNotice}</p>
                  {profile.qualification && (
                    <p>
                      Иммунная система ·{" "}
                      {profile.qualification.immunity === "ACTIVE"
                        ? "Включена"
                        : profile.qualification.immunity === "FLAG_ONLY"
                          ? "Только сигналы"
                          : "Выключена"}
                    </p>
                  )}
                  {exams.map((e, i) => (
                    <p key={i}>
                      {label(e.role)} · {label(e.status)}
                    </p>
                  ))}
                  {!exams.length && <p>Нет подтверждённых результатов.</p>}
                </div>
              )}
            </>
          )}
          {action === "budget.allocate" && (
            <>
              <OfficeChoice
                name="Источник"
                value={source?.id ?? ""}
                onChange={(id) => {
                  setSource(id);
                  setXts("");
                  setTarget("");
                }}
                options={[
                  { value: "", label: "Выберите счёт" },
                  ...sources.map((a) => ({
                    value: a.id,
                    label: ledgerName(a) + " · " + amount(remaining(a)),
                  })),
                ]}
              />
              <OfficeChoice
                name="Получатель"
                value={target?.id ?? ""}
                onChange={setTarget}
                options={[
                  { value: "", label: "Выберите дом, матрёшку или цель" },
                  ...targets.map((e) => ({ value: e.id, label: destination(e) })),
                ]}
              />
            </>
          )}
          {(action === "owner.fund" || action === "budget.allocate") && (
            <>
              <p>
                Лимит учитывает время и токены. Денежные средства не выделяются. Даже локальный
                адрес модели может вести к платному API. Проверьте тариф поставщика до запуска.
              </p>
              <label>
                Токены
                <Input
                  required
                  min={1}
                  type="number"
                  value={tokens}
                  onChange={(e) => setTokens(e.target.value)}
                />
              </label>
              <label>
                Время в минутах
                <Input
                  required
                  min={1}
                  type="number"
                  value={minutes}
                  onChange={(e) => setMinutes(e.target.value)}
                />
              </label>
              {action === "owner.fund" && (
                <label>
                  <input
                    type="checkbox"
                    checked={priced}
                    onChange={(e) => {
                      if (e.target.checked) setPriced(true);
                      else resetEstimate();
                    }}
                  />
                  Задать расчётный тариф XTS
                </label>
              )}
              {(action === "owner.fund" ? priced : source?.limit.money?.currency === "XTS") && (
                <>
                  <p>
                    Тестовые единицы XTS позволяют сравнить стоимость попыток. Это условная оценка.
                    Она не отражает счёт поставщика и не разрешает внешние вызовы.
                  </p>
                  <label>
                    Лимит XTS
                    <Input
                      type="number"
                      min={1}
                      required
                      value={xts}
                      onChange={(e) => setXts(e.target.value)}
                    />
                  </label>
                  {action === "owner.fund" ? (
                    <>
                      <label>
                        XTS за входной токен
                        <Input
                          type="number"
                          min={1}
                          required
                          value={inRate}
                          onChange={(e) => setInRate(e.target.value)}
                        />
                      </label>
                      <label>
                        XTS за выходной токен
                        <Input
                          type="number"
                          min={1}
                          required
                          value={outRate}
                          onChange={(e) => setOutRate(e.target.value)}
                        />
                      </label>
                      <p>
                        Тариф задаётся при открытии счёта и сохраняется при распределении бюджета.
                      </p>
                    </>
                  ) : (
                    <p>К выделенным единицам применяется тариф исходного счёта.</p>
                  )}
                </>
              )}
            </>
          )}
          <div className="so-toolbar">
            <Button
              type="submit"
              disabled={
                !expected ||
                (action === "owner.profile" && (!profile || member?.executionState !== "paused"))
              }
            >
              Проверить изменение
            </Button>
            <Button variant="ghost" onClick={() => begin(null)}>
              Отмена
            </Button>
          </div>
        </form>
      )}
      {formError && (
        <Alert variant="warning">
          <AlertTitle>Изменение не подтверждено</AlertTitle>
          <AlertDescription>{formError}</AlertDescription>
        </Alert>
      )}
      {active && (
        <>
          <div className="so-accounts">
            <h3>Бюджет и обязательства</h3>
            {active.accounts.length > 0 && (
              <p className="so-table-hint">
                Прокрутите таблицу вправо, чтобы увидеть резервы и доступный остаток.
              </p>
            )}
            {!active.accounts.length ? (
              <p>В этой ветви ещё нет выделенного бюджета.</p>
            ) : (
              <Table className="so-budget" aria-label="Бюджет и обязательства">
                <TableHeader>
                  <TableRow>
                    {["Кому выделено", "Лимит", "Потрачено", "В резерве", "Доступно"].map((v) => (
                      <TableHead key={v}>{v}</TableHead>
                    ))}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {active.accounts.map((a) => (
                    <TableRow key={a.id}>
                      <TableCell>{ledgerName(a)}</TableCell>
                      <TableCell>{amount(a.limit)}</TableCell>
                      <TableCell>{amount(a.spent)}</TableCell>
                      <TableCell>{amount(a.reserved)}</TableCell>
                      <TableCell>{amount(remaining(a))}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
          <div>
            <h3>Прогноз достижения целей</h3>
            {!active.goals.length && <p>Пока нет целей для прогноза.</p>}
            {active.goals.map((goal) => {
              const runs = active.trace.filter((r) => r.workOrderId === goal.id);
              const brief = active.briefs?.find((item) => item.workOrderId === goal.id);
              const inputs = active.inputs?.filter((item) => item.workOrderId === goal.id);
              const paused = pausedGoal(goal.id);
              const grant = currentGrant(active, goal.id);
              const allowance = active.allowances?.find((item) => item.workOrderId === goal.id);
              const canPrepare =
                paused &&
                !runs.length &&
                !action &&
                expected &&
                brief &&
                inputs &&
                !inputs.length &&
                goal.decision !== "complete";
              const signals = active.signals.filter((s) => s.workOrderId === goal.id);
              return (
                <article
                  key={goal.id}
                  className="grid min-w-0 grid-cols-1 gap-2 border-t border-border py-3 wrap-anywhere"
                >
                  <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
                    <Button
                      variant="link"
                      size="multiline"
                      className="min-w-0 max-w-full shrink justify-start text-left whitespace-normal wrap-anywhere"
                      onClick={() => inspect(goal.id)}
                    >
                      {brief?.title ?? accountName(goal.id)}
                    </Button>
                    <Badge
                      variant={
                        goal.decision === "escalate" || goal.decision === "unknown"
                          ? "warning"
                          : "secondary"
                      }
                    >
                      {forecast[goal.decision]}
                    </Badge>
                  </div>
                  {brief && (
                    <details>
                      <summary>Задание и критерии приёмки</summary>
                      <GoalBrief brief={brief} />
                    </details>
                  )}
                  {inputs?.length ? (
                    <div className="grid gap-1">
                      <p className="font-medium">Задание подготовлено</p>
                      {inputs.some((item) => !item.managed) && !runs.length && (
                        <p>
                          {planned?.has(goal.id)
                            ? "План сохранён. Шаги и проверки доступны в разделе «Поручения»."
                            : "Пробный запуск возможен без плана. Для независимой приёмки нужен план с проверкой каждого шага. Сверьте его в разделе «Поручения»."}
                        </p>
                      )}
                      {inputs.map((item) => (
                        <div key={item.path}>
                          {item.advisorExam && (
                            <p>
                              Экзамен Советника ·{" "}
                              {item.advisorExam.state === "active"
                                ? "разрешение действует"
                                : item.advisorExam.state === "expired"
                                  ? "срок истёк"
                                  : "разрешение закрыто"}{" "}
                              · лимит запросов — {item.advisorExam.units} · до{" "}
                              {deadlineLabel(item.advisorExam.expiresAt * 1000)}
                            </p>
                          )}
                          <details>
                            <summary>
                              {item.path} ·{" "}
                              {item.advisorExam
                                ? "Задание экзамена"
                                : item.managed
                                  ? "Делегированная работа по плану"
                                  : "Входные материалы"}
                            </summary>
                            <small>Контрольная сумма · {item.digest}</small>
                          </details>
                        </div>
                      ))}
                    </div>
                  ) : canPrepare && brief ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <Button variant="outline" size="sm" onClick={() => prepareBrief(brief)}>
                        Подготовить задание
                      </Button>
                      <span className="text-muted-foreground">
                        Закрепить условия перед первым запуском
                      </span>
                      {active.advisorExamEligible?.includes(goal.id) && (
                        <AdvisorExamForm onReview={(limit) => prepareBrief(brief, limit)} />
                      )}
                    </div>
                  ) : (
                    !runs.length &&
                    !action &&
                    goal.decision !== "complete" && (
                      <p className="text-muted-foreground">
                        {paused
                          ? "Подготовка задания недоступна на этом срезе."
                          : "Для подготовки задания приостановите поручение."}
                      </p>
                    )
                  )}
                  {!allowance &&
                    paused &&
                    !action &&
                    !runs.length &&
                    inputs?.some((file) => file.path === "goal.md" && !file.managed) &&
                    active.allowances &&
                    !active.accounts.some((account) => account.subjectId === goal.id) && (
                      <p>
                        Для делегирования выделите бюджет самому поручению через «Распределить
                        бюджет».
                      </p>
                    )}
                  {grant && (
                    <div className="grid justify-items-start gap-1">
                      {!inputs?.some((i) => i.advisorExam) && (
                        <p>
                          {grant.state === "closed"
                            ? "Разрешение закрыто"
                            : grant.state === "expired"
                              ? "Срок разрешения истёк"
                              : "Разрешение действует"}{" "}
                          · лимит попыток — {grant.units}
                        </p>
                      )}
                      {grant.running && <p>Идёт выполнение ранее начатой работы.</p>}
                      {grant.unsettled && <p>Требуется сверка расходов или результатов.</p>}
                      {!action && expected && grant.state !== "closed" && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            reviewRevocation(grant, brief?.title ?? accountName(goal.id))
                          }
                        >
                          Отозвать разрешение
                        </Button>
                      )}
                    </div>
                  )}
                  {allowance ? (
                    <details>
                      <summary>
                        Делегирование разрешено · всего попыток {allowance.units}, на каждое
                        дочернее поручение {allowance.childUnits}
                      </summary>
                      <p>{allowanceLimits}</p>
                      <small>Подтверждённый профиль · {allowance.profileDigest}</small>
                    </details>
                  ) : (
                    !action &&
                    paused &&
                    expected &&
                    canGrantAllowance(active, goal.id) && (
                      <div>
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() => {
                            setAllowanceId(goal.id);
                            setUnits("");
                            setChildUnits("");
                            begin("owner.allowance");
                          }}
                        >
                          Разрешить делегирование
                        </Button>
                      </div>
                    )
                  )}
                  <p>
                    Осталось шагов · {value(goal.remaining)} · Срок ·{" "}
                    {goal.deadlineMs === null ? "Нет данных" : deadlineLabel(goal.deadlineMs)}
                    {goal.deadlineMs !== null &&
                      goal.deadlineMs <= Date.now() &&
                      goal.remaining !== 0 && <strong> · Срок прошёл</strong>}
                  </p>

                  {goal.alternatives.map((route) => (
                    <p key={route.routeId}>
                      {goal.routeId === route.routeId && <strong>Рекомендация · </strong>}
                      {runtime(route.harness)} · {name(route.modelId)} · {route.effort} ·{" "}
                      {route.reason
                        ? (routeReason[route.reason] ?? route.reason)
                        : route.low && route.high
                          ? value(route.low.tokens) +
                            "–" +
                            value(route.high.tokens) +
                            " ток. · " +
                            value(route.low.wallTimeMs / 1000) +
                            "–" +
                            value(route.high.wallTimeMs / 1000) +
                            " с"
                          : "Нет данных для прогноза"}
                    </p>
                  ))}
                  <details>
                    <summary>Trace · исполнение и коррекции</summary>
                    {!runs.length && <p>Нет подтверждённых запусков.</p>}
                    {runs.map((run, i) => (
                      <div key={i} className="border-l border-border py-2 pl-3">
                        <p>
                          {label(run.status)} · {profileName(run.modelId)}
                        </p>
                        <Link
                          to="/$environmentId/$threadId"
                          params={{ environmentId, threadId: run.threadId }}
                          className="underline"
                        >
                          Открыть сессию T3
                        </Link>
                        <small>
                          Запуск {run.runId ?? "неизвестен"} · попытка{" "}
                          {run.attemptId ?? "неизвестна"}
                        </small>
                        <small>
                          Подтверждение {run.evidence.id} · {run.evidence.digest}
                        </small>
                      </div>
                    ))}
                    {signals.map((signal, i) => (
                      <p key={i}>
                        {signal.kind} · {signal.status} · {signal.detail}
                      </p>
                    ))}
                    {!signals.length && <p>Нет зарегистрированных сигналов коррекции.</p>}
                  </details>
                </article>
              );
            })}
          </div>
          <details>
            <summary>Shadow Pacer · потребление за последние часы</summary>
            {!active.windows.length ? (
              <p>Данные недоступны.</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    {["Период", "Запросы", "Ожидают сверки", "Вход, ток.", "Выход, ток."].map(
                      (v) => (
                        <TableHead key={v}>{v}</TableHead>
                      ),
                    )}
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {active.windows.map((w) => (
                    <TableRow key={w.hours}>
                      <TableCell>{w.hours} ч</TableCell>
                      <TableCell>{value(w.requests)}</TableCell>
                      <TableCell>{value(w.pending)}</TableCell>
                      <TableCell>{value(w.inputTokens)}</TableCell>
                      <TableCell>{value(w.outputTokens)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </details>
        </>
      )}
    </section>
  );
}

function AdvisorExamForm({ onReview }: { onReview: (exam: ExamLimit) => void }) {
  const [requests, setRequests] = useState("");
  const [expiry, setExpiry] = useState("");
  const [error, setError] = useState("");
  return (
    <details className="basis-full">
      <summary>Экзамен Советника</summary>
      <div className="mt-2 grid max-w-lg gap-3">
        <p>
          Выберите этот режим до подготовки задания. Советник сможет прочитать только задание и
          записать результат и одно исправление. Расход ограничен локальным бюджетом поручения.
        </p>
        <label>
          Лимит запросов к модели
          <Input
            type="number"
            min={1}
            max={1000}
            value={requests}
            onChange={(e) => setRequests(e.target.value)}
          />
        </label>
        <label>
          Окончание экзамена по местному времени
          <Input type="datetime-local" value={expiry} onChange={(e) => setExpiry(e.target.value)} />
        </label>
        {error && <p role="alert">{error}</p>}
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            try {
              onReview(examLimit(requests, expiry, Date.now()));
            } catch (e) {
              setError(e instanceof Error ? e.message : "Проверьте условия экзамена.");
            }
          }}
        >
          Проверить условия экзамена
        </Button>
      </div>
    </details>
  );
}
