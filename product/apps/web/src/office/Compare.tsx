import { useState } from "react";
import type { SobolOperation, SobolOutput } from "@t3tools/contracts/sobol-office";
import { Action } from "./Action";
import { Facts } from "./QueryPanel";
import {
  checked,
  type Call,
  type Scope,
  type Snapshot,
  type Receipt,
  type Expected,
} from "./model";
import type { Branch } from "./read";
type Comparison = Extract<SobolOutput<"compare">, { data: unknown }>;
type Work = Extract<SobolOutput<"workOrders.list">, { data: unknown }>["data"]["items"][number];
type Source = { scope: Scope; readPoint: { mode: "at"; branchId: string; commitSeq: number } };
export function Compare({
  call,
  scope,
  snapshot,
  branches,
  expected,
  available,
  onReceipt,
}: {
  call: Call;
  scope: Scope;
  snapshot: Snapshot;
  branches: readonly Branch[];
  expected: Expected | null;
  available: readonly SobolOperation[];
  onReceipt: (r: Receipt) => void;
}) {
  const others = branches.filter((b) => b.id !== scope.branchId);
  const [selected, choose] = useState(""),
    other = others.find((b) => b.id === selected) ?? others[0];
  const [result, show] = useState<{
      out: Comparison;
      source: Source;
      orders: readonly Work[];
    } | null>(null),
    [error, fail] = useState(""),
    [busy, setBusy] = useState(false);
  const [orderId, selectOrder] = useState(""),
    [artifactId, selectArtifact] = useState("");
  const order = result?.orders.find((o) => o.id === orderId),
    artifact = order?.resultRefs.find((r) => r.id === artifactId);
  async function compare() {
    if (!other || busy) return;
    setBusy(true);
    show(null);
    fail("");
    selectOrder("");
    selectArtifact("");
    try {
      const otherScope = {
        ...scope,
        organizationId: other.organizationId,
        branchId: other.id,
        rootId: null,
        extent: "subtree" as const,
      };
      const otherHead = checked(
        await call("organization.get", {
          scope: otherScope,
          args: {},
          readPoint: { mode: "live" },
          page: { limit: 1 },
        }),
      );
      const left = {
        scope,
        readPoint: {
          mode: "at" as const,
          branchId: scope.branchId,
          commitSeq: snapshot.readPoint.commitSeq,
        },
      };
      const right = {
        scope: otherScope,
        readPoint: {
          mode: "at" as const,
          branchId: other.id,
          commitSeq: otherHead.readPoint.commitSeq,
        },
      };
      const comparison = checked(
        await call("compare", {
          scope,
          readPoint: left.readPoint,
          args: {
            left,
            right,
            dimensions: ["structure", "state", "results", "cost", "performance"],
          },
          page: { limit: 50 },
        }),
      );
      const work = available.includes("workOrders.list")
        ? checked(
            await call("workOrders.list", {
              scope: otherScope,
              readPoint: right.readPoint,
              args: {},
              page: { limit: 200 },
            }),
          ).data.items
        : [];
      show({
        out: comparison,
        source: right,
        orders: work.filter((o) => o.acceptanceState === "accepted" && o.resultRefs.length > 0),
      });
    } catch (e) {
      fail(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section>
      <h2>Сравнить и перенести результат</h2>
      {!other ? (
        <p>Второй доступной ветви нет.</p>
      ) : (
        <>
          <label>
            Источник результата
            <select
              disabled={busy}
              value={other.id}
              onChange={(e) => {
                choose(e.target.value);
                show(null);
              }}
            >
              {others.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <p>
            Назначение · {scope.branchId} / {scope.rootId ?? scope.organizationId}
          </p>
          <button disabled={busy} onClick={compare}>
            Сравнить ветви
          </button>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      {result && (
        <>
          <h3>
            Две фиксированные точки · {result.out.readPoint.commitSeq} /{" "}
            {result.source.readPoint.commitSeq}
          </h3>
          <Facts value={result.out.data} />
          {result.out.page.hasMore && (
            <p>Показана первая страница. Остальные страницы доступны в разделе запросов.</p>
          )}
          {available.includes("result.transfer") && expected && (
            <section>
              <h3>Перенос принятого результата</h3>
              <label>
                Принятое поручение
                <select
                  value={orderId}
                  onChange={(e) => {
                    selectOrder(e.target.value);
                    selectArtifact("");
                  }}
                >
                  <option value="">Выберите поручение</option>
                  {result.orders.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.title}
                    </option>
                  ))}
                </select>
              </label>
              {order && (
                <label>
                  Артефакт
                  <select value={artifactId} onChange={(e) => selectArtifact(e.target.value)}>
                    <option value="">Выберите артефакт</option>
                    {order.resultRefs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.id} · {r.digest}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {artifact && order?.criteriaRef && (
                <Action
                  op="result.transfer"
                  key={artifact.digest}
                  scope={scope}
                  expected={expected}
                  call={call}
                  locked={{
                    source: result.source,
                    artifactRef: { id: artifact.id, digest: artifact.digest },
                    criteriaRef: {
                      id: order.criteriaRef.id,
                      digest: order.criteriaRef.digest,
                      revision: order.criteriaRef.revision,
                    },
                  }}
                  onReceipt={onReceipt}
                />
              )}
            </section>
          )}
        </>
      )}
    </section>
  );
}
