import { useEffect, useState } from "react";
import type { SobolOperation, SobolOutput } from "@t3tools/contracts/sobol-office";
import { Action } from "./Action";
import {
  checked,
  type Call,
  type Expected,
  type Receipt,
  type Scope,
  type Snapshot,
} from "./model";
type Point = Extract<SobolOutput<"checkpoints.list">, { data: unknown }>["data"]["items"][number];
const closureLabels: Record<string, string> = {
  domain: "Данные организации",
  runtime: "Среда исполнения",
  context: "Контекст",
  workspace: "Рабочие файлы",
  assets: "Материалы",
  externalEffects: "Внешние действия",
};
const coverageLabels: Record<string, string> = {
  complete: "Полностью",
  partial: "Частично",
  unavailable: "Нет данных",
  reconciled: "Сверены",
  unresolved: "Требуют сверки",
};
const continuations = { portable: "Переносимое продолжение", native: "Нативное продолжение T3" };

export function Fork({
  scope,
  snapshot,
  historical,
  expected,
  ops,
  nativeFork,
  call,
  openBranch,
  onReceipt,
}: {
  scope: Scope;
  snapshot: Snapshot;
  historical: boolean;
  expected: Expected | null;
  ops: readonly SobolOperation[];
  nativeFork: boolean;
  call: Call;
  openBranch: (id: string) => void;
  onReceipt: (r: Receipt) => void;
}) {
  const [phase, move] = useState<"choose" | "create" | "fork">("choose"),
    [points, setPoints] = useState<readonly Point[]>([]),
    [id, setId] = useState(""),
    [cursor, setCursor] = useState<string | null>(null),
    [nextCursor, setNextCursor] = useState<string | null>(null);
  const [error, setError] = useState(""),
    [epoch, refresh] = useState(0),
    [created, setCreated] = useState<Receipt | null>(null);
  const canList = ops.includes("checkpoints.list"),
    seq = snapshot.readPoint.commitSeq;
  useEffect(() => {
    if (!canList) return;
    let active = true;
    // The checkpoint may be created now for a historical source. Discover it at the live head.
    void call("checkpoints.list", {
      scope,
      readPoint: { mode: "live" },
      args: {},
      page: { limit: 200, cursor },
    })
      .then((out) => {
        const data = checked(out);
        if (active) {
          setPoints(data.data.items);
          setNextCursor(data.page.nextCursor);
          setError("");
        }
      })
      .catch((e) => {
        if (active) {
          setPoints([]);
          setNextCursor(null);
          setError(String(e));
        }
      });
    return () => {
      active = false;
    };
  }, [scope, seq, call, canList, epoch, cursor]);
  const point = points.find((p) => p.id === id),
    selectedCut = { mode: "at" as const, branchId: scope.branchId, commitSeq: seq };
  const [continuation, setContinuation] = useState<"native" | "portable">("portable");
  const modes = point?.continuations.filter((c) => c !== "native" || nativeFork) ?? [];
  const mode = modes.includes(continuation) ? continuation : modes[0];
  // Only recommend a retained point in this exact scope. The server alone
  // decides whether a new point or a continuation can be authorized.
  const suggested =
    historical && canList && expected && ops.includes("branch.fork")
      ? points
          .filter(
            (p) =>
              p.scope.organizationId === scope.organizationId &&
              p.scope.branchId === scope.branchId &&
              p.scope.rootId === scope.rootId &&
              p.scope.extent === scope.extent &&
              p.readPoint.branchId === scope.branchId &&
              (p.readPoint.commitSeq !== seq ||
                p.readPoint.branchRevision === snapshot.readPoint.branchRevision) &&
              p.completeness === "complete" &&
              !p.blockingReasons.length &&
              p.continuations.includes("portable"),
          )
          .sort(
            (a, b) => Math.abs(a.readPoint.commitSeq - seq) - Math.abs(b.readPoint.commitSeq - seq),
          )[0]
      : undefined;
  function selectPoint(nextId: string) {
    setId(nextId);
    move("choose");
    setCreated(null);
  }
  function completed(r: Receipt) {
    if (r.status === "succeeded") {
      if (r.resultRef?.kind === "checkpoint") {
        setCursor(null);
        setId(r.resultRef.id);
        move("choose");
      }
      if (r.resultRef?.kind === "branch") {
        setCreated(r);
        move("choose");
      }
      refresh((n) => n + 1);
    }
    onReceipt(r);
  }
  return (
    <section>
      <h2>Контрольная точка и новая ветвь</h2>
      <p>Источник · фиксация {seq}</p>
      <details>
        <summary>Реквизиты источника</summary>
        <small>
          {scope.branchId} / {scope.rootId ?? scope.organizationId}
        </small>
      </details>
      {error && <p role="alert">{error}</p>}
      {expected && ops.includes("checkpoint.create") && (
        <button aria-pressed={phase === "create"} onClick={() => move("create")}>
          Создать точку выбранного среза
        </button>
      )}
      {phase === "create" && expected && ops.includes("checkpoint.create") && (
        <>
          <label>
            Формат контрольной точки
            <select
              value={continuation === "native" && !nativeFork ? "portable" : continuation}
              onChange={(e) => setContinuation(e.target.value as typeof continuation)}
            >
              <option value="portable">{continuations.portable}</option>
              <option disabled={!nativeFork} value="native">
                {continuations.native}
              </option>
            </select>
          </label>
          {historical && (
            <p>
              Для контрольной точки с рабочей средой нужны сведения о сохранённых файлах и о том,
              что на момент среза {seq} не было активных операций. Просмотр истории доступен и без
              них.
            </p>
          )}
          <p>После сохранения найдите точку по номеру среза и времени создания.</p>
          <Action
            receiptInParent
            key={["cp", seq, continuation].join("/")}
            op="checkpoint.create"
            defaults={{ label: "Срез " + seq }}
            call={call}
            scope={scope}
            expected={expected}
            locked={{
              fromReadPoint: selectedCut,
              closureRequired: true,
              continuation: continuation === "native" && !nativeFork ? "portable" : continuation,
            }}
            onReceipt={completed}
          />
        </>
      )}
      {canList && (
        <>
          {suggested && suggested.id !== id && phase !== "fork" && (
            <div className="so-toolbar">
              <span>
                {suggested.readPoint.commitSeq === seq
                  ? "Для этого среза уже есть сохранённая точка."
                  : "Ближайшая из показанных точек этой области относится к другой версии. Если выбрать её, ветвь начнётся с той версии."}
              </span>
              <button
                onClick={() => {
                  setContinuation("portable");
                  selectPoint(suggested.id);
                }}
              >
                Выбрать точку среза {suggested.readPoint.commitSeq}
              </button>
            </div>
          )}
          <label>
            Сохранённая точка
            <select value={id} onChange={(e) => selectPoint(e.target.value)}>
              <option value="">Выберите точку</option>
              {points.map((p) => (
                <option key={p.id} value={p.id}>
                  Срез {p.readPoint.commitSeq} ·{" "}
                  {p.createdAt ? new Date(p.createdAt).toLocaleString("ru-RU") : p.id}
                </option>
              ))}
            </select>
          </label>
          {cursor && (
            <button
              onClick={() => {
                setCursor(null);
                setId("");
                move("choose");
              }}
            >
              К первым точкам
            </button>
          )}
          {nextCursor && (
            <button
              onClick={() => {
                setCursor(nextCursor);
                setId("");
                move("choose");
              }}
            >
              Следующие контрольные точки
            </button>
          )}
        </>
      )}
      {point && (
        <section>
          <p>
            Состояние на срезе {point.readPoint.commitSeq} ·{" "}
            {coverageLabels[point.completeness] ?? point.completeness}
          </p>
          {historical && point.readPoint.commitSeq !== seq && (
            <p>
              Вы просматриваете срез {seq}. Для новой ветви выбран другой срез —{" "}
              {point.readPoint.commitSeq}.
            </p>
          )}
          <details>
            <summary>Состав и контрольная сумма</summary>
            <dl>
              <dt>Идентификатор</dt>
              <dd>{point.id}</dd>
              <dt>Байтовый отпечаток</dt>
              <dd>{point.digest}</dd>
              {Object.entries(point.closure).map(([k, v]) => (
                <div key={k}>
                  <dt>{closureLabels[k] ?? k}</dt>
                  <dd>{coverageLabels[v] ?? v}</dd>
                </div>
              ))}
            </dl>
          </details>
          <ul>
            {point.blockingReasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
          {modes.length ? (
            <label>
              Режим продолжения
              <select
                value={mode ?? ""}
                onChange={(e) => setContinuation(e.target.value as typeof continuation)}
              >
                {modes.map((c) => (
                  <option key={c} value={c}>
                    {continuations[c]}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <p>Для этой точки нет доступного режима продолжения.</p>
          )}
          {expected && ops.includes("branch.fork") && mode && (
            <button onClick={() => move("fork")}>Создать приостановленную ветвь</button>
          )}
          {phase === "fork" && expected && ops.includes("branch.fork") && mode && (
            <Action
              receiptInParent
              key={[point.digest, mode].join("/")}
              op="branch.fork"
              forkCut={point.readPoint.commitSeq}
              scope={scope}
              expected={expected}
              call={call}
              locked={{
                checkpointRef: { id: point.id, digest: point.digest },
                continuation: mode,
                initialState: "paused",
              }}
              onReceipt={completed}
            />
          )}
        </section>
      )}
      {created?.resultRef?.kind === "branch" && (
        <button onClick={() => openBranch(created.resultRef!.id)}>Посмотреть новую ветвь</button>
      )}
    </section>
  );
}
