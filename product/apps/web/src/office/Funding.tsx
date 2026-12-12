import { useEffect, useMemo, useState } from "react";
import type { SobolOutput } from "@t3tools/contracts/sobol-office";
import { Action } from "./Action";
import { readBranches } from "./read";
import { checked, type Call, type Expected, type Receipt, type Scope, validId } from "./model";

type Ledger = Extract<SobolOutput<"resources.get">, { data: unknown }>["data"];
type Source = { scope: Scope; expected: Expected; ledger: Ledger | null };

async function inspectSource(call: Call, scope: Scope, active: () => boolean): Promise<Source> {
  const capabilities = checked(
    await call("capabilities.get", { scope, readPoint: { mode: "live" }, args: {} }),
  );
  const available = capabilities.data.availableOperations;
  if (!available.includes("budget.allocate") || !available.includes("branches.list")) {
    throw Error("Нет доступа к выделению бюджета из выбранного источника");
  }
  const { branchId, commitSeq, branchRevision } = capabilities.readPoint;
  if (branchId !== scope.branchId) throw Error("Получен срез другой ветви");
  const readPoint = { mode: "at" as const, branchId, commitSeq };
  const { current: branch } = await readBranches(call, scope, readPoint, 1, active);
  if (!branch) throw Error("Управляющий сервер не вернул исходную ветвь");
  const ledger = available.includes("resources.get")
    ? checked(
        await call("resources.get", {
          scope,
          readPoint,
          args: { groupBy: "organization" },
          page: { limit: 200 },
        }),
      ).data
    : null;
  return {
    scope,
    expected: {
      branchRevision,
      policyRevision: branch.policyRevision,
      activationGeneration: branch.activationGeneration,
    },
    ledger,
  };
}

export function Funding({
  call,
  target,
  targetExpected,
  parentBranchId,
  onReceipt,
}: {
  call: Call;
  target: Scope;
  targetExpected: Expected;
  parentBranchId: string | null;
  onReceipt: (r: Receipt) => void;
}) {
  const [branch, setBranch] = useState(parentBranchId ?? "");
  const [root, setRoot] = useState("");
  const [source, setSource] = useState<Source | null>(null);
  const [error, setError] = useState("");
  const [attempt, refresh] = useState(0);
  const scope = useMemo<Scope | null>(
    () =>
      validId(branch) && (!root || validId(root))
        ? {
            organizationId: target.organizationId,
            branchId: branch,
            rootId: root || null,
            extent: "subtree",
          }
        : null,
    [branch, root, target.organizationId],
  );
  useEffect(() => {
    let active = true;
    setSource(null);
    setError("");
    if (scope)
      void inspectSource(call, scope, () => active)
        .then((value) => {
          if (active) setSource(value);
        })
        .catch((e: unknown) => {
          if (active) setError(String(e));
        });
    return () => {
      active = false;
    };
  }, [call, scope, attempt]);
  return (
    <section>
      <label>
        Исходная ветвь
        <input value={branch} onChange={(e) => setBranch(e.target.value)} />
      </label>
      <label>
        Корень источника (пусто для всей ветви)
        <input value={root} onChange={(e) => setRoot(e.target.value)} />
      </label>
      <p>
        Получатель · {target.branchId} / {target.rootId ?? target.organizationId} · ревизия{" "}
        {targetExpected.branchRevision}
      </p>
      {error && <p role="alert">{error}</p>}
      {scope && <button onClick={() => refresh((n) => n + 1)}>Обновить источник</button>}
      {scope && source && source.scope === scope && (
        <>
          <p>
            Источник · {scope.branchId} / {scope.rootId ?? scope.organizationId} · ревизия{" "}
            {source.expected.branchRevision}
          </p>
          {source.ledger && (
            <dl>
              <dt>Расход</dt>
              <dd>
                {source.ledger.total.spent
                  ? source.ledger.total.spent.minorUnits +
                    " мин. ед. " +
                    source.ledger.total.spent.currency
                  : "Нет измерения"}
              </dd>
              <dt>Зафиксированные токены</dt>
              <dd>{source.ledger.total.tokens ?? "Нет измерения"}</dd>
            </dl>
          )}
          <Action
            receiptInParent
            key={[
              scope.branchId,
              scope.rootId,
              source.expected.branchRevision,
              target.branchId,
              target.rootId,
              targetExpected.branchRevision,
            ].join("/")}
            op="budget.allocate"
            call={call}
            scope={scope}
            expected={source.expected}
            locked={{ sourceScope: scope, targetScope: target, targetExpected }}
            onReceipt={(r) => {
              onReceipt(r);
              if (r.status === "succeeded") refresh((n) => n + 1);
            }}
          />
        </>
      )}
    </section>
  );
}
