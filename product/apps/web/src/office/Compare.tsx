import { accepts, acceptedFiles, acceptedOrders } from "./transferRead";
import { useEffect, useRef, useState } from "react";
import type { SobolOperation, SobolOutput } from "@t3tools/contracts/sobol-office";
import { Action } from "./Action";
import { shortRef, distinctTitles } from "./fields";
import { label } from "./OwnerLabels";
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
const difference = {
  added: "Только в источнике",
  removed: "Только в назначении",
  changed: "Есть изменения",
  same_key_different_origin: "Разное происхождение",
  unchanged: "Совпадает",
};
const dimensions: Record<string, string> = {
  structure: "Состав",
  state: "Состояние",
  results: "Результаты",
  cost: "Расходы",
  performance: "Эффективность",
};
type Route = { from: string; to: string };
type Data = Comparison["data"];
type Metrics = Data["commonAncestorMetrics"];
type Entity = Snapshot["data"]["entities"][number];
type Caption = { name: string; status: Entity["executionState"] };
type Reading = Pick<
  Data,
  | "commonAncestorReadPoint"
  | "commonAncestorMetrics"
  | "leftIncrementalMetrics"
  | "rightIncrementalMetrics"
  | "leftContext"
  | "rightContext"
  | "comparability"
>;
const coverage = {
  complete: "Полные данные",
  partial: "Частичные данные",
  unavailable: "Данных нет",
};
const comparable = {
  equivalent: "Сравнивать можно",
  qualified: "Сравнение с оговорками",
  not_comparable: "Условия несопоставимы",
  unknown: "Для вывода недостаточно данных",
};
const criteria = {
  workload: "Состав работы",
  criteria: "Критерии приёмки",
  model: "Модель",
  runtime: "Среда исполнения",
  strategy: "Стратегия",
  provenance: "Происхождение",
};
const relation = { equal: "Совпадает", different: "Различается", unknown: "Нет данных" };
const number = new Intl.NumberFormat("ru-RU");
const value = (n: number | null, unit = "") =>
  n === null ? "Нет данных" : number.format(n) + unit;
const money = (amount: Metrics["spent"]) =>
  amount === null ? "Нет данных" : value(amount.minorUnits, " мин. ед. " + amount.currency);

function Measurements({
  metrics: m,
  context,
}: {
  metrics: Metrics;
  context?: Data["leftContext"];
}) {
  return (
    <>
      <small>
        {coverage[m.coverage]}
        {m.coverage !== "unavailable" &&
          " · по срез " + m.measuredThroughCommitSeq + " включительно"}
      </small>
      <dl className="grid grid-cols-[auto_1fr] gap-x-2">
        <dt>Потрачено</dt>
        <dd>{money(m.spent)}</dd>
        <dt>В резерве</dt>
        <dd>{money(m.reserved)}</dd>
        <dt>Токены</dt>
        <dd>{value(m.tokens)}</dd>
        <dt>Время</dt>
        <dd>{value(m.elapsedMs, " мс")}</dd>
      </dl>
      {context && <small>Условия работы · {coverage[context.coverage]}</small>}
    </>
  );
}

export function ComparisonDetails({ data }: { data: Reading }) {
  const { comparability } = data;
  return (
    <details>
      <summary>Сопоставимость ресурсов и контекста</summary>
      <p>
        {data.commonAncestorReadPoint
          ? "Приращение показывает, что изменилось после общего среза " +
            data.commonAncestorReadPoint.commitSeq +
            "."
          : "Определить приращение нельзя. Нет сведений об общем срезе."}
      </p>
      <div className="grid gap-4 lg:grid-cols-3">
        <div>
          <h3>Общий предок</h3>
          <Measurements metrics={data.commonAncestorMetrics} />
        </div>
        <div>
          <h3>Назначение · приращение</h3>
          <Measurements metrics={data.leftIncrementalMetrics} context={data.leftContext} />
        </div>
        <div>
          <h3>Источник · приращение</h3>
          <Measurements metrics={data.rightIncrementalMetrics} context={data.rightContext} />
        </div>
      </div>
      <h3>Ограничения сравнения</h3>
      <p>{comparable[comparability.status]}</p>
      <ul>
        {comparability.reasons.map((reason, i) => (
          <li key={i}>
            {criteria[reason.dimension]} · {relation[reason.relation]}
          </li>
        ))}
      </ul>
      <details>
        <summary>Исходные показатели и реквизиты сравнения</summary>
        <Facts
          value={{
            commonAncestorReadPoint: data.commonAncestorReadPoint,
            commonAncestorMetrics: data.commonAncestorMetrics,
            leftIncrementalMetrics: data.leftIncrementalMetrics,
            leftContext: data.leftContext,
            rightIncrementalMetrics: data.rightIncrementalMetrics,
            rightContext: data.rightContext,
            comparability,
          }}
        />
      </details>
    </details>
  );
}

export function comparisonNames(items: readonly Entity[]): Map<string, Caption> {
  const titles = distinctTitles(items);
  const byId = new Map(items.map((e) => [e.id, e]));
  return new Map(
    items.map((item) => {
      const parent = byId.get(item.parentId ?? "");
      let name = titles.get(item.id) ?? item.title;
      if (item.kind === "criteria" || item.kind === "acceptance" || item.kind === "decision")
        name =
          label(item.kind) +
          " · " +
          (parent?.kind === "order" ? titles.get(parent.id) : shortRef(item.id));
      if ((item.kind === "budget" || item.kind === "workspace") && item.title === item.kind)
        name = label(item.kind) + " · " + (parent ? titles.get(parent.id) : shortRef(item.id));
      return [item.id, { name, status: item.executionState }];
    }),
  );
}

function entityName(items: Map<string, Caption>, id: string | null) {
  if (id === null) return "—";
  const item = items.get(id);
  return item ? item.name + " · " + label(item.status) : "Объект " + shortRef(id);
}

export function changeLabels(
  row: Data["items"][number],
  left: Map<string, Caption>,
  right: Map<string, Caption>,
) {
  const before = row.leftId ? left.get(row.leftId) : undefined;
  const after = row.rightId ? right.get(row.rightId) : undefined;
  const sameStatus =
    row.change === "changed" &&
    before &&
    after &&
    before.status === after.status &&
    before.status !== "unavailable" &&
    before.status !== "unknown" &&
    row.dimensions.includes("state");
  const names = row.dimensions
    .filter((d) => d !== "state" || !sameStatus)
    .map((d) => dimensions[d] ?? d)
    .join(" · ");
  return sameStatus
    ? [names, "Статус выполнения совпадает. Отличаются внутреннее состояние или условия запуска."]
        .filter(Boolean)
        .join(". ")
    : names;
}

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
  const target = branches.find((b) => b.id === scope.branchId);
  const branchName = (b: Branch) =>
    branches.some((candidate) => candidate.id !== b.id && candidate.name === b.name)
      ? b.name + " · " + shortRef(b.id)
      : b.name;
  const destination = scope.rootId
    ? snapshot.data.entities.find((e) => e.id === scope.rootId)?.title
    : undefined;
  const [selected, choose] = useState(""),
    other = others.find((b) => b.id === selected) ?? others[0];
  const [result, show] = useState<{
      out: Comparison;
      source: Source;
      orders: readonly Work[];
      route: Route;
      orderNames: Map<string, string>;
      left: Map<string, Caption>;
      right: Map<string, Caption>;
    } | null>(null),
    [error, fail] = useState(""),
    [busy, setBusy] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (result) heading.current?.focus();
  }, [result]);
  const [orderId, selectOrder] = useState(""),
    [artifactId, selectArtifact] = useState("");
  const order = result?.orders.find((o) => o.id === orderId),
    source = result?.source;
  const [picked, setPicked] = useState<{
    order: Work;
    files: Awaited<ReturnType<typeof acceptedFiles>>;
    error?: string;
  } | null>(null);
  const files = picked?.order === order ? picked?.files : undefined;
  const artifact = files?.find((f) => f.ref.id === artifactId)?.ref;
  useEffect(() => {
    let active = true;
    setPicked(null);
    if (source && order)
      void acceptedFiles(call, source, order, () => active)
        .then((files) => {
          if (!active) return;
          setPicked({ order, files });
          if (files.length === 1) selectArtifact(files[0]!.ref.id);
        })
        .catch((e: unknown) => {
          if (active)
            setPicked({ order, files: [], error: e instanceof Error ? e.message : String(e) });
        });
    return () => {
      active = false;
    };
  }, [call, order, source]);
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
          page: { limit: 200 },
        }),
      );
      if (otherHead.readPoint.branchId !== otherScope.branchId)
        throw Error("Сводка относится к другой ветви. Выберите источник заново.");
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
      const orders = available.includes("workOrders.list") ? await acceptedOrders(call, right) : [];
      const sameCut = (actual: Comparison["readPoint"], expected: Source["readPoint"]) =>
        actual.commitSeq === expected.commitSeq && actual.branchId === expected.branchId;
      if (
        !sameCut(comparison.readPoint, left.readPoint) ||
        !sameCut(comparison.data.leftReadPoint, left.readPoint) ||
        !sameCut(comparison.data.rightReadPoint, right.readPoint)
      )
        throw Error("Сменился срез сравнения. Сравните ветви заново.");
      const orderNames = distinctTitles(orders);
      show({
        out: comparison,
        source: right,
        orders,
        route: { from: branchName(other), to: target ? branchName(target) : "Текущая ветвь" },
        orderNames,
        // Names come from the same authorized cuts as the comparison. Unlisted
        // entities retain their short reference instead of a guessed name.
        left: comparisonNames(snapshot.data.entities),
        right: comparisonNames(otherHead.data.entities),
      });
    } catch (e) {
      fail(e instanceof Error ? e.message : String(e));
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
              aria-label="Источник результата"
              disabled={busy}
              value={other.id}
              onChange={(e) => {
                choose(e.target.value);
                show(null);
              }}
            >
              {others.map((b) => (
                <option key={b.id} value={b.id}>
                  {branchName(b)}
                </option>
              ))}
            </select>
          </label>
          <p>
            Назначение · {target?.name ?? "Текущая ветвь"} ({shortRef(scope.branchId)})
            {scope.rootId && " / " + (destination ?? shortRef(scope.rootId))}
          </p>
          <details>
            <summary>Реквизиты назначения</summary>
            <small>
              {scope.branchId} / {scope.rootId ?? scope.organizationId}
            </small>
          </details>
          <button disabled={busy} onClick={compare}>
            Сравнить ветви
          </button>
        </>
      )}
      {error && <p role="alert">{error}</p>}
      {result && (
        <>
          <h3 ref={heading} tabIndex={-1}>
            Две фиксированные точки · {result.out.readPoint.commitSeq} /{" "}
            {result.source.readPoint.commitSeq}
          </h3>
          <p>Общий предок · {result.out.data.commonAncestorReadPoint?.commitSeq ?? "недоступен"}</p>
          <div className="overflow-x-auto">
            <table>
              <thead>
                <tr>
                  <th>Назначение · {result.route.to}</th>
                  <th>Источник · {result.route.from}</th>
                  <th>Изменение</th>
                  <th>Происхождение</th>
                </tr>
              </thead>
              <tbody>
                {result.out.data.items.map((row) => (
                  <tr key={JSON.stringify([row.originId, row.leftId, row.rightId])}>
                    <td>{entityName(result.left, row.leftId)}</td>
                    <td>{entityName(result.right, row.rightId)}</td>
                    <td>
                      {difference[row.change]}
                      <small>{changeLabels(row, result.left, result.right)}</small>
                    </td>
                    <td>
                      <details>
                        <summary>Ссылки {shortRef(row.originId)}</summary>
                        <dl className="wrap-anywhere">
                          <dt>Происхождение</dt>
                          <dd>{row.originId}</dd>
                          <dt>Назначение</dt>
                          <dd>{row.leftId ?? "—"}</dd>
                          <dt>Источник</dt>
                          <dd>{row.rightId ?? "—"}</dd>
                          <dt>Коды сравнения</dt>
                          <dd>
                            {row.change} · {row.dimensions.join(" · ")}
                          </dd>
                        </dl>
                      </details>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ComparisonDetails data={result.out.data} />
          {result.out.page.hasMore && (
            <p>Показана первая страница. Остальные страницы доступны в разделе запросов.</p>
          )}
          {available.includes("result.transfer") &&
            expected &&
            available.includes("artifact.get") &&
            available.includes("acceptance.get") && (
              <section>
                <h3>Перенос принятого результата</h3>
                <p>
                  Из «{result.route.from}» (срез {result.source.readPoint.commitSeq}) в «
                  {result.route.to}» (срез {result.out.readPoint.commitSeq}).
                </p>
                <label>
                  Принятое поручение
                  <select
                    aria-label="Принятое поручение"
                    value={orderId}
                    onChange={(e) => {
                      selectOrder(e.target.value);
                      selectArtifact("");
                    }}
                  >
                    <option value="">Выберите поручение</option>
                    {result.orders.map((o) => (
                      <option key={o.id} value={o.id}>
                        {result.orderNames.get(o.id)}
                      </option>
                    ))}
                  </select>
                </label>
                {order && !files && <p role="status">Проверяем версии и решения…</p>}
                {order && files?.length === 0 && (
                  <p role="status">
                    {picked?.error ?? "В этом срезе нет доступных принятых версий."}
                  </p>
                )}
                {order && files && files.length > 0 && (
                  <label>
                    Артефакт
                    <select
                      aria-label="Артефакт"
                      value={artifactId}
                      onChange={(e) => selectArtifact(e.target.value)}
                    >
                      <option value="">Выберите артефакт</option>
                      {files.map(({ ref: r, name }) => (
                        <option key={r.id} value={r.id}>
                          {name} · {r.digest.slice(7, 19)}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {artifact && order?.criteriaRef && available.includes("acceptance.get") && (
                  <AcceptedTransfer
                    key={[
                      result.source.scope.branchId,
                      result.source.readPoint.commitSeq,
                      order.id,
                      artifact.id,
                      artifact.digest,
                    ].join("/")}
                    route={result.route}
                    orderName={result.orderNames.get(order.id) ?? order.title}
                    call={call}
                    scope={scope}
                    source={result.source}
                    order={order}
                    artifact={artifact}
                    expected={expected}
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

export function AcceptedTransfer({
  call,
  scope,
  source,
  route,
  order,
  orderName = order.title,
  artifact,
  expected,
  onReceipt,
}: {
  call: Call;
  scope: Scope;
  source: Source;
  route?: Route;
  orderName?: string;
  order: Work;
  artifact: Work["resultRefs"][number];
  expected: Expected;
  onReceipt: (receipt: Receipt) => void;
}) {
  const [id, setId] = useState(""),
    [digest, setDigest] = useState(""),
    [error, fail] = useState(""),
    [busy, setBusy] = useState(false);
  const [approved, approve] = useState<{ id: string; digest: string; reviewer: string } | null>(
    null,
  );
  const criteria = order.criteriaRef;
  const [candidates, setCandidates] = useState<{ id: string; digest: string; cut: number }[]>([]);
  const [fileName, setFileName] = useState("");
  const [discovery, setDiscovery] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let active = true;
    setLoading(true);
    async function discover() {
      const metadata = checked(
        await call("artifact.get", {
          scope: source.scope,
          readPoint: source.readPoint,
          args: { artifactRef: artifact },
        }),
      );
      const item = metadata.data.artifact;
      if (
        metadata.readPoint.branchId !== source.scope.branchId ||
        metadata.readPoint.commitSeq !== source.readPoint.commitSeq ||
        item.id !== artifact.id ||
        item.digest !== artifact.digest ||
        item.producerWorkOrderId !== order.id ||
        item.availability !== "available"
      )
        throw Error("Объект источника не соответствует выбранному поручению.");
      if (active) setFileName(item.name);
      const ids = new Set(item.acceptanceIds),
        found = new Map<string, { digest: string; cut: number }>(),
        seen = new Set<string>();
      let cursor: string | null = null;
      while (active && found.size < ids.size) {
        const result: Extract<SobolOutput<"events.read">, { data: unknown }> = checked(
          await call("events.read", {
            scope: source.scope,
            readPoint: source.readPoint,
            args: { types: ["acceptance.recorded"] },
            page: { limit: 50, cursor },
          }),
        );
        if (
          result.readPoint.commitSeq !== source.readPoint.commitSeq ||
          result.readPoint.branchId !== source.scope.branchId
        )
          throw Error("Сменился срез источника.");
        for (const event of result.data.events)
          for (const ref of event.changedRefs) {
            if (
              ref.kind === "acceptance" &&
              ref.digest &&
              ids.has(ref.id) &&
              ref.scope.branchId === source.scope.branchId &&
              ref.commitSeq <= source.readPoint.commitSeq
            )
              found.set(ref.id, { digest: ref.digest, cut: ref.commitSeq });
          }
        if (!result.page.hasMore) break;
        cursor = result.page.nextCursor;
        if (!cursor || seen.has(cursor)) throw Error("Не удалось продолжить журнал приёмки.");
        seen.add(cursor);
      }
      if (active) {
        const references = [...found].map(([id, entry]) => ({ id, ...entry }));
        setCandidates(references);
        setDiscovery("");
        if (references.length === 1) {
          setId(references[0]!.id);
          setDigest(references[0]!.digest);
        }
      }
    }
    void discover()
      .catch((e: unknown) => {
        if (active) setDiscovery(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [call, source, order.id, artifact]);
  async function verify() {
    if (!criteria || busy || loading) return;
    setBusy(true);
    approve(null);
    fail("");
    try {
      const recorded = candidates.find((c) => c.id === id);
      if (recorded && recorded.digest !== digest)
        throw Error("Отпечаток отличается от записи в журнале. Выберите решение повторно.");
      const read = checked(
        await call("acceptance.get", {
          scope: source.scope,
          readPoint: source.readPoint,
          args: { acceptanceId: id },
        }),
      );
      const d = read.data.decision;
      if (
        !d ||
        d.id !== id ||
        read.readPoint.commitSeq !== source.readPoint.commitSeq ||
        read.readPoint.branchId !== source.scope.branchId ||
        !accepts(d, order, artifact)
      ) {
        throw Error(
          "Решение не подтверждает независимую приёмку выбранной версии результата и критериев.",
        );
      }
      approve({ id, digest, reviewer: d.reviewerIdentityRef });
    } catch (e) {
      fail(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void verify();
        }}
      >
        <fieldset disabled={busy || loading}>
          <legend>Квитанция независимой приёмки</legend>
          {loading && <p role="status">Ищем решение по принятой версии…</p>}
          {candidates.length > 0 && (
            <label>
              Решение из журнала источника
              <select
                aria-label="Решение из журнала источника"
                value={candidates.some((c) => c.id === id && c.digest === digest) ? id : ""}
                onChange={(e) => {
                  const found = candidates.find((c) => c.id === e.target.value);
                  setId(found?.id ?? "");
                  setDigest(found?.digest ?? "");
                  approve(null);
                }}
              >
                <option value="">Выберите решение</option>
                {candidates.map((c) => (
                  <option key={c.id} value={c.id}>
                    Решение на срезе {c.cut} · {shortRef(c.id)}
                  </option>
                ))}
              </select>
            </label>
          )}
          {discovery && <p role="status">{discovery}</p>}
          <details open={!loading && candidates.length === 0}>
            <summary>Реквизиты решения</summary>
            <label>
              Идентификатор решения
              <input
                required
                value={id}
                onChange={(e) => {
                  setId(e.target.value);
                  approve(null);
                }}
              />
            </label>
            <label>
              Отпечаток решения
              <input
                required
                pattern="sha256:[a-f0-9]{64}"
                value={digest}
                onChange={(e) => {
                  setDigest(e.target.value);
                  approve(null);
                }}
              />
            </label>
          </details>
          <button disabled={!id.trim() || !/^sha256:[a-f0-9]{64}$/.test(digest)}>
            Проверить решение
          </button>
        </fieldset>
      </form>
      {error && <p role="alert">{error}</p>}
      {approved && criteria && (
        <>
          <p>Независимая приёмка подтверждена · {shortRef(approved.id)}</p>
          {!candidates.some((c) => c.id === approved.id && c.digest === approved.digest) && (
            <p>
              Отпечаток введён вручную. Сервер сверит его при переносе. При несовпадении результат
              не будет перенесён.
            </p>
          )}
          <p>
            «{orderName}» · {fileName || "Результат"} · версия {artifact.digest.slice(7, 19)}
          </p>
          <details>
            <summary>Реквизиты приёмки</summary>
            <p className="wrap-anywhere">Независимый приёмщик · {approved.reviewer}</p>
            <p className="wrap-anywhere">
              Решение {approved.id} · {approved.digest}
            </p>
          </details>
          <Action
            op="result.transfer"
            transfer={{
              from: route?.from ?? shortRef(source.scope.branchId),
              to: route?.to ?? shortRef(scope.branchId),
              title: orderName,
              file: fileName || "Результат",
            }}
            receiptInParent
            defaults={{ targetParentId: scope.rootId }}
            call={call}
            scope={scope}
            expected={expected}
            locked={{
              source,
              artifactRef: { id: artifact.id, digest: artifact.digest },
              acceptanceRef: { id: approved.id, digest: approved.digest },
              criteriaRef: {
                id: criteria.id,
                digest: criteria.digest,
                revision: criteria.revision,
              },
            }}
            onReceipt={(receipt) => {
              if (receipt.status === "succeeded") approve(null);
              onReceipt(receipt);
            }}
          />
        </>
      )}
    </section>
  );
}
