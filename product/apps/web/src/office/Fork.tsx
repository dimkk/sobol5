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
export function Fork({
  scope,
  snapshot,
  expected,
  ops,
  call,
  openBranch,
  onReceipt,
}: {
  scope: Scope;
  snapshot: Snapshot;
  expected: Expected | null;
  ops: readonly SobolOperation[];
  call: Call;
  openBranch: (id: string) => void;
  onReceipt: (r: Receipt) => void;
}) {
  const [phase, move] = useState<"choose" | "create" | "fork">("choose"),
    [points, setPoints] = useState<readonly Point[]>([]),
    [id, setId] = useState("");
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
      page: { limit: 200 },
    })
      .then((out) => {
        const data = checked(out);
        if (active) {
          setPoints(data.data.items);
          setError("");
        }
      })
      .catch((e) => {
        if (active) {
          setPoints([]);
          setError(String(e));
        }
      });
    return () => {
      active = false;
    };
  }, [scope, seq, call, canList, epoch]);
  const point = points.find((p) => p.id === id),
    selectedCut = { mode: "at" as const, branchId: scope.branchId, commitSeq: seq };
  const [continuation, setContinuation] = useState<"native" | "portable">("portable");
  function completed(r: Receipt) {
    if (r.status === "succeeded") {
      if (r.resultRef?.kind === "checkpoint") {
        setId(r.resultRef.id);
        move("choose");
      }
      if (r.resultRef?.kind === "branch") setCreated(r);
      refresh((n) => n + 1);
    }
    onReceipt(r);
  }
  return (
    <section>
      <h2>Контрольная точка и новая ветвь</h2>
      <p>
        Источник · {scope.branchId} / {scope.rootId ?? scope.organizationId} / фиксация {seq}
      </p>
      {error && <p role="alert">{error}</p>}
      {expected && ops.includes("checkpoint.create") && (
        <button aria-pressed={phase === "create"} onClick={() => move("create")}>
          Создать точку выбранного среза
        </button>
      )}
      {phase === "create" && expected && (
        <Action
          key={"cp/" + seq}
          op="checkpoint.create"
          call={call}
          scope={scope}
          expected={expected}
          locked={{ fromReadPoint: selectedCut, closureRequired: true }}
          onReceipt={completed}
        />
      )}
      {canList && (
        <>
          <label>
            Сохранённая точка
            <select
              value={id}
              onChange={(e) => {
                setId(e.target.value);
                move("choose");
                setCreated(null);
              }}
            >
              <option value="">Выберите точку</option>
              {points.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.id} · {p.readPoint.commitSeq}
                </option>
              ))}
            </select>
          </label>
        </>
      )}
      {point && (
        <section>
          <dl>
            <dt>Байтовый отпечаток</dt>
            <dd>{point.digest}</dd>
            <dt>Полнота</dt>
            <dd>{point.completeness}</dd>
            {Object.entries(point.closure).map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          <ul>
            {point.blockingReasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
          <label>
            Режим продолжения
            <select
              value={
                point.continuations.includes(continuation)
                  ? continuation
                  : (point.continuations[0] ?? "")
              }
              onChange={(e) => setContinuation(e.target.value as typeof continuation)}
            >
              {point.continuations.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
          {expected && ops.includes("branch.fork") && point.continuations.length > 0 && (
            <button onClick={() => move("fork")}>Создать приостановленную ветвь</button>
          )}
          {phase === "fork" && expected && (
            <Action
              key={point.digest}
              op="branch.fork"
              scope={scope}
              expected={expected}
              call={call}
              locked={{
                checkpointRef: { id: point.id, digest: point.digest },
                continuation: point.continuations.includes(continuation)
                  ? continuation
                  : point.continuations[0]!,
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
