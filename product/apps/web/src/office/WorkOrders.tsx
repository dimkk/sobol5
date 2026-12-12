import { useEffect, useState } from "react";
import type { SobolOperation, SobolOutput } from "@t3tools/contracts/sobol-office";
import type { EnvironmentId } from "@t3tools/contracts";
import { LiveGoalBrief } from "./GoalBrief";
import { Button } from "../components/ui/button";
import { label } from "./OwnerLabels";
import { indexOffice } from "./organization";
import { Action } from "./Action";
import {
  checked,
  type Call,
  type Expected,
  type Receipt,
  type Scope,
  type Snapshot,
} from "./model";
type Work = Extract<SobolOutput<"workOrders.list">, { data: unknown }>["data"]["items"][number];
type Plan = Extract<SobolOutput<"plan.get">, { data: unknown }>["data"];
export function WorkOrders({
  call,
  ownerEnvironment,
  scope,
  snapshot,
  available,
  expected,
  selected,
  onReceipt,
}: {
  call: Call;
  ownerEnvironment?: EnvironmentId | undefined;
  scope: Scope;
  snapshot: Snapshot;
  available: readonly SobolOperation[];
  expected: Expected | null;
  selected: string | undefined;
  onReceipt: (r: Receipt) => void;
}) {
  const { byId } = indexOffice(snapshot.data.entities);
  const head = snapshot.readPoint.commitSeq,
    branch = scope.branchId;
  const [orders, setOrders] = useState<readonly Work[]>([]),
    [error, setError] = useState(""),
    [id, select] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null),
    [planError, setPlanError] = useState(""),
    [mode, setMode] = useState<SobolOperation | null>(null);
  type Cursor = { token: string; cut: number };
  const [nextCursor, setNextCursor] = useState<Cursor | null>(null),
    [cursor, page] = useState<Cursor | null>(null);
  const listCut = cursor?.cut ?? head;
  const livePage = listCut === head;
  function showPage(next: Cursor | null) {
    setMode(null);
    setOrders([]);
    setPlan(null);
    setNextCursor(null);
    page(next);
  }
  const canList = available.includes("workOrders.list");
  useEffect(() => {
    if (!canList) return;
    let active = true;
    void call("workOrders.list", {
      scope,
      readPoint: { mode: "at", branchId: branch, commitSeq: listCut },
      args: {},
      page: { limit: 50, cursor: cursor?.token ?? null },
    })
      .then((v) => {
        const data = checked(v);
        if (data.readPoint.branchId !== branch || data.readPoint.commitSeq !== listCut)
          throw Error("Список относится к другому срезу. Обновите поручения.");
        if (active) {
          setOrders(data.data.items);
          setNextCursor(
            data.page.nextCursor
              ? { token: data.page.nextCursor, cut: data.readPoint.commitSeq }
              : null,
          );
          setError("");
        }
      })
      .catch((e) => {
        if (active) {
          setOrders([]);
          setNextCursor(null);
          setError(String(e));
        }
      });
    return () => {
      active = false;
    };
  }, [call, scope, branch, listCut, cursor, canList]);
  const current =
    orders.find((o) => o.id === id) ??
    orders.find((o) => o.id === selected) ??
    orders.find((o) => o.assigneeId === selected) ??
    orders[0];
  const orderId = current?.id,
    canPlan = available.includes("plan.get");
  useEffect(() => {
    if (!orderId || !canPlan) return;
    let active = true;
    void call("plan.get", {
      scope,
      readPoint: { mode: "at", branchId: branch, commitSeq: listCut },
      args: { workOrderId: orderId },
    })
      .then((v) => {
        const data = checked(v);
        if (
          data.readPoint.branchId !== branch ||
          data.readPoint.commitSeq !== listCut ||
          data.data.workOrderId !== orderId
        )
          throw Error("Не удалось сверить план с поручением на выбранном срезе.");
        if (active) {
          setPlan(data.data);
          setPlanError("");
        }
      })
      .catch((e) => {
        if (active) {
          setPlan(null);
          setPlanError(String(e));
        }
      });
    return () => {
      active = false;
    };
  }, [call, scope, branch, listCut, orderId, canPlan]);
  const currentPlan = plan?.workOrderId === orderId ? plan : null;
  const choices: readonly [SobolOperation, string][] = [
    ["workOrder.create", "Создать поручение"],
    ["workOrder.assign", "Назначить исполнителя"],
    ["workOrder.delegate", "Делегировать"],
    ["plan.set", "Изменить план"],
    ["workOrder.update", "Изменить критерии"],
    ["acceptance.request", "Запросить приёмку"],
  ];
  return (
    <section>
      <h2>Поручения и планы</h2>
      {error && <p role="alert">{error}</p>}
      {canList && (
        <>
          <div className="overflow-x-auto">
            <table>
              <thead>
                <tr>
                  <th>Поручение</th>
                  <th>Исполнитель</th>
                  <th>Статус</th>
                  <th>Приёмка</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.id} aria-selected={current?.id === o.id}>
                    <td>
                      <Button
                        variant="link"
                        size="multiline"
                        className="min-w-28 max-w-[min(60cqi,24rem)] justify-start text-left whitespace-normal wrap-anywhere"
                        onClick={() => {
                          select(o.id);
                          setMode(null);
                        }}
                      >
                        {o.title}
                      </Button>
                    </td>
                    <td>
                      {o.assigneeId
                        ? (byId.get(o.assigneeId)?.title ?? o.assigneeId)
                        : "Не назначен"}
                    </td>
                    <td>{label(o.status)}</td>
                    <td>{label(o.acceptanceState)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="so-toolbar">
            {cursor && (
              <button onClick={() => showPage(null)}>
                {livePage ? "Сначала" : "К текущему списку"}
              </button>
            )}
            {nextCursor && (
              <button onClick={() => showPage(nextCursor)}>Следующие поручения</button>
            )}
            {!livePage && (
              <p role="status">
                Список открыт на срезе {listCut}. Текущий срез — {head}. Чтобы изменить поручение,
                откройте текущий список.
              </p>
            )}
          </div>
        </>
      )}
      {current && (
        <section>
          <h3>{current.title}</h3>
          {ownerEnvironment &&
            expected &&
            livePage &&
            !scope.rootId &&
            scope.extent === "subtree" && (
              <LiveGoalBrief
                key={listCut}
                scope={scope}
                environmentId={ownerEnvironment}
                commitSeq={listCut}
                workOrderId={current.id}
              />
            )}
          <dl>
            <dt>Версия критериев</dt>
            <dd>
              {current.criteriaRef
                ? current.criteriaRef.id +
                  " · " +
                  current.criteriaRef.revision +
                  " · " +
                  current.criteriaRef.digest
                : "—"}
            </dd>
            <dt>Результаты</dt>
            <dd>
              {current.resultRefs.map((r) => (
                <p key={r.digest}>
                  {r.id} · {r.digest}
                </p>
              ))}
            </dd>
          </dl>
          {currentPlan && (
            <>
              <h3>План · {currentPlan.planVersion ?? "—"}</h3>
              <ol>
                {currentPlan.steps.map((s) => (
                  <li key={s.id}>
                    <strong>{s.text}</strong> · {s.verify}
                  </li>
                ))}
              </ol>
            </>
          )}
          {planError && <p role="alert">{planError}</p>}
        </section>
      )}
      {expected && livePage && (
        <div className="so-toolbar">
          {choices
            .filter(
              ([op]) =>
                available.includes(op) &&
                (op === "workOrder.create" || !!current) &&
                (op !== "plan.set" || !!currentPlan) &&
                (op !== "workOrder.delegate" || !!current?.criteriaRef) &&
                (op !== "acceptance.request" ||
                  (!!current?.criteriaRef && current.resultRefs.length > 0)),
            )
            .map(([o, label]) => (
              <Button
                size="sm"
                variant={mode === o ? "secondary" : "outline"}
                key={o}
                aria-pressed={mode === o}
                onClick={() => setMode(o)}
              >
                {label}
              </Button>
            ))}
        </div>
      )}
      {expected && livePage && mode && available.includes(mode) && (
        <Action
          key={[mode, orderId].join("/")}
          op={mode}
          scope={scope}
          expected={expected}
          call={call}
          defaults={
            mode === "workOrder.create"
              ? {
                  assigneeId: selected ?? null,
                  criteria: {
                    kind: "draft",
                    draft: {
                      items: [
                        {
                          id: "criterion-1",
                          description: "",
                          verification: { kind: "test", instruction: "" },
                          required: true,
                        },
                      ],
                    },
                  },
                }
              : mode === "plan.set" && currentPlan
                ? {
                    steps: currentPlan.steps.length
                      ? currentPlan.steps.map((step) => ({ ...step }))
                      : [{ id: "step-1", text: "", verify: "" }],
                  }
                : undefined
          }
          locked={
            orderId && mode === "workOrder.delegate" && current?.criteriaRef
              ? { parentWorkOrderId: orderId, criteriaRef: current.criteriaRef }
              : orderId && mode === "plan.set"
                ? { workOrderId: orderId, basedOnPlanVersion: currentPlan?.planVersion ?? null }
                : orderId && (mode === "workOrder.assign" || mode === "workOrder.update")
                  ? { workOrderId: orderId }
                  : orderId && mode === "acceptance.request"
                    ? {
                        producerWorkOrderId: orderId,
                        ...(current?.criteriaRef ? { criteriaRef: current.criteriaRef } : {}),
                        ...(current?.resultRefs.length === 1
                          ? { artifactRef: current.resultRefs[0]! }
                          : {}),
                      }
                    : undefined
          }
          receiptInParent
          onReceipt={(receipt) => {
            if (receipt.status === "succeeded") setMode(null);
            onReceipt(receipt);
          }}
        />
      )}
    </section>
  );
}
