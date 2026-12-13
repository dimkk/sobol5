import { Link } from "@tanstack/react-router";
import { lazy, Suspense, useCallback, useEffect, useMemo, useState } from "react";
import {
  sobolOperation,
  type SobolOperation,
  type SobolOutput,
} from "@t3tools/contracts/sobol-office";
import { usePrimaryEnvironmentId } from "../state/environments";
import type { EnvironmentId } from "@t3tools/contracts";
import { watchOffice } from "./watch";
import { officeClient, officeObserver, useOfficePermissions } from "./native";
import { Action, ReceiptView } from "./Action";
import { Facts, QueryPanel } from "./QueryPanel";
import {
  checked,
  validId,
  type Call,
  type Entity,
  type Location,
  type Scope,
  type Receipt,
} from "./model";
import { Fork } from "./Fork";
import { Compare } from "./Compare";
import { BranchControls } from "./BranchControls";
import { HistoryTime } from "./HistoryTime";
import { EntityTable } from "./EntityTable";
import { WorkOrders } from "./WorkOrders";
import { LiveAttention } from "./LiveAttention";
import { indexOffice, organizationLevel, visibleMembers } from "./organization";
import { loadPage, readHistoryEvents, type Page } from "./read";
import { historySpeeds, useHistoryPlayback } from "./useHistoryPlayback";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Badge } from "../components/ui/badge";
import { Alert, AlertDescription } from "../components/ui/alert";
import { WorkspacePageContainer } from "../components/WorkspacePageContainer";
import {
  WorkspaceBreadcrumb,
  WorkspaceBreadcrumbItem,
  WorkspaceBreadcrumbText,
  WorkspaceBreadcrumbSeparator,
} from "../components/WorkspaceBreadcrumb";
import { ArrowRightIcon, RefreshCwIcon } from "lucide-react";
import { Entrance } from "./Directory";
import { ScopeParents } from "./ScopeParents";
import { OfficeChoice } from "./OfficeChoice";
import { operationLabels, label, officeReadError } from "./OwnerLabels";
import { AllowanceWaiting, OwnerWorkspace } from "./OwnerWorkspace";
import type { AllowanceIntent } from "./ownerActions";
import "./office.css";

const Space = lazy(() => import("./Space"));
type Open = (organization: string | undefined, location: Location) => void;
type Props = { organization: string | undefined; location: Location; open: Open };
type EventRow = Extract<SobolOutput<"events.read">, { data: unknown }>["data"]["events"][number];
const eventLabel: Record<EventRow["type"], string> = {
  "entity.changed": "Обновлены данные организации",
  "workOrder.changed": "Изменено поручение",
  "plan.changed": "Изменён план",
  "dependency.changed": "Изменены зависимости",
  "scope.paused": "Работа приостановлена",
  "scope.resumed": "Работа возобновлена",
  "checkpoint.created": "Сохранена контрольная точка",
  "branch.created": "Создана ветвь",
  "branch.configured": "Изменены настройки ветви",
  "budget.changed": "Изменён бюджет",
  "artifact.published": "Опубликован результат",
  "acceptance.requested": "Запрошена приёмка",
  "acceptance.recorded": "Записано решение по приёмке",
  "operation.changed": "Обновлена операция",
  "native.observed": "Получены сведения из среды исполнения",
  "coverage.changed": "Обновлены сведения о полноте данных",
};
function Detail({
  environmentId,
  entity,
  scope,
  seq,
  call,
  ops,
}: {
  environmentId: EnvironmentId;
  entity: Entity;
  scope: Scope;
  seq: number;
  call: Call;
  ops: readonly string[];
}) {
  const [result, show] = useState<{
    detail: Extract<SobolOutput<"entity.get">, { data: unknown }>["data"] | null;
    events: readonly EventRow[];
    error: string;
  } | null>(null);
  useEffect(() => {
    let active = true;
    const readPoint = { mode: "at" as const, branchId: scope.branchId, commitSeq: seq };
    async function read() {
      const detail = ops.includes("entity.get")
        ? checked(await call("entity.get", { scope, readPoint, args: { entityId: entity.id } }))
            .data
        : null;
      const events = ops.includes("events.read")
        ? checked(
            await call("events.read", {
              scope,
              readPoint,
              args: { subjectId: entity.id },
              page: { limit: 50 },
            }),
          ).data.events
        : [];
      if (active) show({ detail, events, error: "" });
    }
    void read().catch((e) => {
      if (active) show({ detail: null, events: [], error: String(e) });
    });
    return () => {
      active = false;
    };
  }, [entity.id, scope, seq, call, ops]);
  return (
    <aside aria-label="Инспектор">
      <h2>{entity.title}</h2>
      <dl>
        <dt>Текущее состояние</dt>
        <dd>{label(entity.executionState)}</dd>
        <dt>Роль</dt>
        <dd>{label(entity.role ?? entity.kind)}</dd>

        <dt>Модель</dt>
        <dd>{entity.modelId ?? "Нет данных"}</dd>
        <dt>Поручение</dt>
        <dd>
          {result?.detail?.workOrder?.title ??
            entity.activeWorkOrderId ??
            "Нет подтверждённого поручения"}
        </dd>
        <dt>Сессия T3</dt>
        <dd>{entity.nativeSessionId ?? "Нет привязки"}</dd>
      </dl>
      <details>
        <summary>Идентификатор и код состояния</summary>
        <dl>
          <dt>Идентификатор</dt>
          <dd>{entity.id}</dd>
          <dt>Состояние</dt>
          <dd>{entity.executionState}</dd>
        </dl>
      </details>
      {result === null && <p role="status">Загружаем подробности…</p>}
      {result?.error && <p role="alert">{result.error}</p>}
      {result?.detail?.links
        .filter((l) => l.kind === "t3_session")
        .map((l) => (
          <Link
            key={l.ref}
            to="/$environmentId/$threadId"
            params={{ environmentId, threadId: l.ref }}
            className="inline-flex items-center gap-1 font-medium underline"
          >
            Открыть сессию T3 <ArrowRightIcon className="size-3" />
          </Link>
        ))}
      {result?.detail != null && (
        <details>
          <summary>Поручение, ресурсы и доказательства</summary>
          <Facts value={result.detail} />
        </details>
      )}
      <h3>Lot Map</h3>
      {result?.events.length ? (
        <ol>
          {result.events.map((e) => (
            <li key={e.id}>
              {e.type} · {e.commitSeq}
              {e.recordedAt && " · " + e.recordedAt}
            </li>
          ))}
        </ol>
      ) : (
        <p>Нет подтверждённой активности в выборке</p>
      )}
    </aside>
  );
}
const tabs = [
  "Обзор",
  "Цели и ресурсы",
  "Поручения",
  "История",
  "Ветви",
  "Управление",
  "Запросы",
] as const;
function Board({
  environmentId,
  canOperate,
  call,
  organization,
  branch,
  location,
  open,
}: {
  call: Call;
  organization: string;
  branch: string;
  environmentId: EnvironmentId;
  canOperate: boolean;
  location: Location;
  open: Open;
}) {
  const scope = useMemo<Scope>(
    () => ({
      organizationId: organization,
      branchId: branch,
      rootId: location.root ?? null,
      extent: location.root && location.extent === "self" ? "self" : "subtree",
    }),
    [organization, branch, location.root, location.extent],
  );
  const coordinate = JSON.stringify([scope, location.cut ?? "live"]);
  const [shown, setShown] = useState<{ coordinate: string; page: Page } | null>(null);
  const page = shown?.coordinate === coordinate ? shown.page : null;
  const [failure, setFailure] = useState(""),
    [version, refresh] = useState(0),
    [limit, setLimit] = useState(200),
    [branchLimit, setBranchLimit] = useState(200);
  const [creatingHouse, setCreatingHouse] = useState(false);
  const [tab, setTab] = useState<(typeof tabs)[number]>("Обзор"),
    [filter, search] = useState(""),
    [state, setState] = useState(""),
    [house, setHouse] = useState(""),
    [role, setRole] = useState(""),
    [op, choose] = useState<SobolOperation>("scope.pause");
  const [query, chooseQuery] = useState<SobolOperation>("resources.get"),
    [manualCut, setCut] = useState("");
  const [lost, setLost] = useState(false),
    [receipt, setReceipt] = useState<{
      value: Receipt;
      coordinate: string;
      tab: (typeof tabs)[number];
    } | null>(null);
  const [ownerVerification, setOwnerVerification] = useState(false);
  const onVerification = useCallback((waiting: boolean) => {
    setOwnerVerification(waiting);
    if (waiting) setReceipt(null);
  }, []);
  // Board is already scoped to environment, organization, branch, root and operator.
  // Carry only the submitted intent over a stream interruption, never its old projection.
  const [submitted, remember] = useState<{ authority: string; input: AllowanceIntent } | null>(
    null,
  );
  const authority = JSON.stringify([
    coordinate,
    page?.capabilities.serverEpoch,
    page?.capabilities.bindingEpoch,
    page?.capabilities.grantEpoch,
    page?.capabilities.policyRevision,
    page?.liveExpected?.policyRevision,
    page?.liveExpected?.activationGeneration,
  ]);
  const retainsAuthority =
    !!page?.liveExpected &&
    canOperate &&
    page.capabilities.availableOperations.includes("organization.create") &&
    submitted?.authority === authority;
  useEffect(() => {
    if (submitted && (location.cut !== undefined || (page && !retainsAuthority))) remember(null);
  }, [submitted, location.cut, page, retainsAuthority]);
  const verifying =
    tab === "Цели и ресурсы" &&
    (ownerVerification ||
      (submitted !== null && location.cut === undefined && (!page || retainsAuthority)));
  const fallback = useCallback(() => setLost(true), []);
  const [eventPage, setEvents] = useState<{
      coordinate: string;
      seq: number;
      events: readonly EventRow[];
    } | null>(null),
    [eventError, setEventError] = useState("");
  useEffect(
    () =>
      watchOffice<Page>(
        (previous, active) =>
          loadPage(call, scope, location.cut, limit, previous, active, branchLimit),
        officeObserver(environmentId, scope),
        (next) => {
          setShown((old) =>
            old?.coordinate === coordinate && old.page === next ? old : { coordinate, page: next },
          );
          setFailure("");
        },
        (message) => {
          setShown(null);
          setReceipt(null);
          setFailure(message);
        },
      ),
    [call, environmentId, scope, location.cut, limit, branchLimit, version, coordinate],
  );
  const snapshot = page?.snapshot,
    seq = snapshot?.readPoint.commitSeq;
  const hasEvents = page?.capabilities.availableOperations.includes("events.read");
  useEffect(() => {
    let active = true;
    if (tab !== "История" || !hasEvents || seq === undefined) return;
    void readHistoryEvents(call, scope, seq, () => active)
      .then((events) => {
        if (active) {
          setEvents({ coordinate, seq, events });
          setEventError("");
        }
      })
      .catch((e) => {
        if (active) {
          setEvents(null);
          setEventError(String(e));
        }
      });
    return () => {
      active = false;
    };
  }, [call, branch, scope, seq, tab, hasEvents, coordinate]);
  const events =
    eventPage?.coordinate === coordinate && eventPage.seq === seq ? eventPage.events : [];
  const cut = location.cut;
  const available = page?.capabilities.availableOperations ?? [];
  const points = [...new Set(events.map((e) => e.commitSeq))].sort((a, b) => a - b);
  const playback = useHistoryPlayback(
    cut,
    seq,
    Boolean(failure) || hasEvents === false,
    (position) => open(organization, { ...location, cut: position }),
  );
  const view = lost ? "table" : (location.view ?? "space");
  const all = snapshot?.data.entities ?? [],
    { byId, path, matches } = indexOffice(all);
  const visibleSelection = location.selected ? byId.get(location.selected) : undefined;
  const selectedId = location.selected;
  const canReadEntity = available.includes("entity.get");
  const selectionKey = JSON.stringify([
    coordinate,
    seq,
    selectedId,
    page?.capabilities.serverEpoch,
    page?.capabilities.bindingEpoch,
    page?.capabilities.grantEpoch,
  ]);
  const [lookup, setLookup] = useState<{ key: string; entity?: Entity; error?: string } | null>(
    null,
  );
  useEffect(() => {
    let active = true;
    if (!visibleSelection && selectedId && seq !== undefined && canReadEntity) {
      const readPoint = { mode: "at" as const, branchId: branch, commitSeq: seq };
      void call("entity.get", { scope, readPoint, args: { entityId: selectedId } })
        .then((out) => {
          const res = checked(out);
          if (
            res.data.entity.id !== selectedId ||
            res.readPoint.branchId !== branch ||
            res.readPoint.commitSeq !== seq
          )
            throw Error("Сущность относится к другому срезу");
          if (active) setLookup({ key: selectionKey, entity: res.data.entity });
        })
        .catch((failure: unknown) => {
          if (active) setLookup({ key: selectionKey, error: String(failure) });
        });
    }
    return () => {
      active = false;
    };
  }, [call, scope, branch, seq, selectedId, visibleSelection, canReadEntity, selectionKey]);
  const selection = lookup?.key === selectionKey ? lookup : null;
  const selected = visibleSelection ?? selection?.entity;
  const level = organizationLevel(all, scope.rootId),
    people = visibleMembers(all, scope.rootId, snapshot?.data.advisorId ?? null);
  const filtered = Boolean(house || state || role || filter.trim());
  const tableRows = filtered
    ? all.filter((e) => matches(e, { text: filter, state, role, house }))
    : all;
  const list = filtered
    ? tableRows.filter((e) => e.kind === "organization" || e.kind === "matryoshka")
    : people;
  const homes = all.filter((e) => e.kind === "organization");
  const ownerView = canOperate && available.includes("organization.create");
  const activeTab = tab === "Цели и ресурсы" && !ownerView ? "Обзор" : tab;
  const homeName = all.find((e) => e.kind === "organization" && e.parentId === null)?.title;
  function returnLive() {
    playback.stop();
    const { cut, ...rest } = location;
    open(organization, rest);
  }
  const setSelected = (id: string) => open(organization, { ...location, selected: id });
  const expected = canOperate ? (page?.liveExpected ?? null) : null;
  function record(r: Receipt) {
    setReceipt({ value: r, coordinate, tab });
    refresh((v) => v + 1);
  }
  const commands = available.filter(
    (a) => a !== "organization.create" && sobolOperation(a)?.kind === "mutation",
  );
  const queries = available.filter((a) => sobolOperation(a)?.kind === "query");
  const operation = commands.includes(op) ? op : commands[0],
    read = queries.includes(query) ? query : queries[0];
  return (
    <main className="sobol-office">
      <WorkspacePageContainer width="expanded" className="gap-3">
        <header>
          <WorkspaceBreadcrumb ariaLabel="Раздел и ветвь">
            <WorkspaceBreadcrumbItem>
              <h1>Соболь Office</h1>
            </WorkspaceBreadcrumbItem>
            <WorkspaceBreadcrumbSeparator />
            <WorkspaceBreadcrumbItem current>
              <WorkspaceBreadcrumbText title={organization + " / " + branch}>
                {page?.currentBranch?.name ?? homeName ?? branch}
              </WorkspaceBreadcrumbText>
            </WorkspaceBreadcrumbItem>
          </WorkspaceBreadcrumb>
          <Button size="sm" variant="outline" onClick={() => open(undefined, {})}>
            Сменить организацию
          </Button>
        </header>
        <nav
          aria-label="Разделы Office"
          className="flex min-w-0 flex-wrap gap-1 border-b border-border pb-2"
        >
          {tabs
            .filter((t) => t !== "Цели и ресурсы" || ownerView)
            .map((t) => (
              <Button
                size="sm"
                variant={t === activeTab ? "secondary" : "ghost-muted"}
                key={t}
                aria-pressed={t === activeTab}
                onClick={() => {
                  if (t !== tab) {
                    setReceipt(null);
                    if (tab === "История") playback.stop();
                  }
                  setTab(t);
                }}
              >
                {t}
              </Button>
            ))}
        </nav>
        <div className="so-status">
          <Badge variant={failure ? "error" : !verifying && cut === undefined ? "info" : "warning"}>
            {failure
              ? "Нет связи"
              : verifying
                ? "Сверка"
                : cut === undefined
                  ? "Live"
                  : playback.playing
                    ? "Воспроизведение"
                    : "История"}
          </Badge>
          <span>
            Срез <span data-testid="office-commit">{seq === undefined ? "—" : seq}</span>
          </span>
          <span>
            {verifying
              ? "Требуется проверка данных"
              : expected && cut === undefined
                ? "Управление доступно"
                : "Только просмотр"}
          </span>
          {cut !== undefined && tab !== "История" && (
            <Button variant="outline" size="sm" onClick={returnLive}>
              Вернуться в Live
            </Button>
          )}
          <span className="ml-auto">
            <Button variant="ghost" size="sm" onClick={() => refresh((v) => v + 1)}>
              <RefreshCwIcon /> Обновить
            </Button>
          </span>
        </div>
        {/* Keep the playback controls mounted during each authorized cut read. */}
        {tab === "История" && (
          <div className="so-toolbar" role="group" aria-label="Управление воспроизведением">
            <button
              onClick={() => {
                playback.stop();
                const { cut, ...rest } = location;
                open(organization, rest);
              }}
            >
              Вернуться в Live
            </button>
            <button
              disabled={!playback.playing && points.length < 2}
              onClick={() => {
                if (playback.playing) {
                  playback.stop();
                  return;
                }
                playback.start(points);
              }}
            >
              {playback.playing ? "Остановить воспроизведение" : "Воспроизвести выборку"}
            </button>
            <label>
              Скорость
              <select
                value={playback.speed}
                onChange={(e) => playback.setSpeed(Number(e.target.value))}
              >
                {historySpeeds.map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
          </div>
        )}
        {failure && (
          <Alert variant="error">
            <AlertDescription>{officeReadError(failure)}</AlertDescription>
          </Alert>
        )}
        {!snapshot && !failure && <p role="status">Чтение состояния…</p>}
        {!page && verifying && submitted && cut === undefined && (
          <AllowanceWaiting reload={() => refresh((v) => v + 1)} />
        )}
        {page && snapshot && (
          <>
            {snapshot.coverage.gaps.length > 0 && (
              <details>
                <summary>Пробелы в данных · {snapshot.coverage.gaps.length}</summary>
                <p>
                  Состояние · {snapshot.coverage.stateCoverage} / native{" "}
                  {snapshot.coverage.nativeCoverage}
                </p>
                <ul>
                  {snapshot.coverage.gaps.map((g, i) => (
                    <li key={i}>
                      {g.layer} · {g.reason}
                    </li>
                  ))}
                </ul>
              </details>
            )}
            {tab === "Цели и ресурсы" &&
              ownerView &&
              (cut !== undefined || scope.rootId !== null ? (
                <section>
                  <h2>Текущие цели организации</h2>
                  <p>Прогноз и изменение лимитов доступны для всей организации в Live.</p>
                  <Button
                    onClick={() => {
                      playback.stop();
                      open(organization, { branch });
                    }}
                  >
                    Перейти к организации в Live
                  </Button>
                </section>
              ) : (
                <OwnerWorkspace
                  key={authority}
                  restoreAllowance={retainsAuthority && submitted ? submitted.input : null}
                  onAllowance={(input) => {
                    if (input) setReceipt(null);
                    remember(input ? { authority, input } : null);
                  }}
                  environmentId={environmentId}
                  scope={scope}
                  page={page}
                  call={call}
                  selected={location.selected}
                  expected={expected}
                  onReceipt={record}
                  onVerification={onVerification}
                  reload={() => {
                    setReceipt(null);
                    refresh((v) => v + 1);
                  }}
                  loadMore={() => setLimit((limit) => limit + 200)}
                  reviewOperation={(op) => {
                    setReceipt(null);
                    setCreatingHouse(op === "structure.change");
                    choose(op);
                    setTab("Управление");
                  }}
                  inspect={(id) => {
                    setReceipt(null);
                    setSelected(id);
                    setTab("Обзор");
                  }}
                />
              ))}
            {activeTab === "Обзор" && (
              <>
                <h2>
                  {level === 1
                    ? "L1 · Организация"
                    : level === 2
                      ? "L2 · Модуль"
                      : "L3 · Рабочее место"}
                </h2>
                <div
                  className="flex flex-wrap gap-3 text-sm text-muted-foreground"
                  aria-label="Сводка по области"
                >
                  <span>Активно · {snapshot.data.summary.active}</span>
                  <span>Требуют проверки · {snapshot.data.summary.blocked}</span>
                  <span>Неактивно · {snapshot.data.summary.inactive}</span>
                  <span>Нет данных · {snapshot.data.summary.unavailable}</span>
                </div>
                <nav className="so-toolbar" aria-label="Область">
                  <button
                    onClick={() => {
                      const { root, selected, ...rest } = location;
                      open(organization, rest);
                    }}
                  >
                    Организация
                  </button>
                  {location.root && (
                    <>
                      {ownerView && available.includes("entity.get") && (
                        <ScopeParents
                          key={JSON.stringify([authority, snapshot.readPoint.branchRevision])}
                          call={call}
                          scope={scope}
                          seq={snapshot.readPoint.commitSeq}
                          onSelect={(id) => {
                            const { extent, ...rest } = location;
                            open(organization, { ...rest, root: id, selected: id });
                          }}
                        />
                      )}
                      <span> / {byId.get(location.root)?.title ?? location.root}</span>
                      <label>
                        Охват области
                        <select
                          aria-label="Охват области"
                          value={scope.extent}
                          onChange={(event) => {
                            const { extent, ...rest } = location;
                            open(
                              organization,
                              event.target.value === "self" ? { ...rest, extent: "self" } : rest,
                            );
                          }}
                        >
                          <option value="subtree">С подчинёнными сущностями</option>
                          <option value="self">Только выбранная сущность</option>
                        </select>
                      </label>
                    </>
                  )}
                  {selected && selected.id !== location.root && <span> / {selected.title}</span>}
                </nav>
                <details>
                  <summary>Организационное дерево</summary>
                  <ul>
                    {tableRows
                      .filter((e) => e.kind === "matryoshka" || e.kind === "organization")
                      .map((e) => (
                        <li key={e.id}>
                          <button
                            onClick={() =>
                              open(organization, { ...location, root: e.id, selected: e.id })
                            }
                          >
                            {path(e)
                              .map((p) => p.title)
                              .join(" / ")}
                          </button>{" "}
                          · {label(e.executionState)}
                        </li>
                      ))}
                  </ul>
                </details>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-[2fr_1fr_1fr_1fr]">
                  <label>
                    <span className="text-xs text-muted-foreground">Найти</span>
                    <Input
                      type="search"
                      value={filter}
                      placeholder="Имя, поручение, модель или сессия"
                      onChange={(e) => search(e.target.value)}
                    />
                  </label>
                  <OfficeChoice
                    name="Дом"
                    value={house}
                    onChange={setHouse}
                    options={[
                      { value: "", label: "Все дома" },
                      ...homes.map((e) => ({
                        value: e.id,
                        label: path(e)
                          .map((x) => x.title)
                          .join(" / "),
                      })),
                    ]}
                  />
                  <OfficeChoice
                    name="Роль"
                    value={role}
                    onChange={setRole}
                    options={[
                      { value: "", label: "Все роли" },
                      ...["advisor", "guardian", "worker"].map((value) => ({
                        value,
                        label: label(value) ?? value,
                      })),
                    ]}
                  />
                  <OfficeChoice
                    name="Состояние"
                    value={state}
                    onChange={setState}
                    options={[
                      { value: "", label: "Все состояния" },
                      ...Array.from(new Set(all.map((e) => e.executionState)), (value) => ({
                        value,
                        label: label(value) ?? value,
                      })),
                    ]}
                  />
                </div>
                <div className="so-toolbar">
                  {(["space", "graph", "table"] as const).map((v, i) => (
                    <Button
                      size="sm"
                      variant={view === v ? "secondary" : "ghost"}
                      key={v}
                      aria-pressed={view === v}
                      onClick={() => {
                        setLost(false);
                        open(organization, { ...location, view: v });
                      }}
                    >
                      {["Пространство", "Граф", "Таблица"][i]}
                    </Button>
                  ))}
                  {filtered && (
                    <Button
                      variant="ghost-muted"
                      size="sm"
                      onClick={() => {
                        search("");
                        setHouse("");
                        setRole("");
                        setState("");
                      }}
                    >
                      Сбросить фильтры
                    </Button>
                  )}
                  {page.more && (
                    <small>
                      В выборке первые {all.length} записей. Для поиска по остальным загрузите
                      продолжение.
                    </small>
                  )}
                </div>
                {lost && <p role="status">WebGL недоступен. Открыта таблица.</p>}
                <div className="so-work">
                  <div>
                    {view === "space" ? (
                      <Suspense fallback={<p>Загрузка пространства…</p>}>
                        <Space
                          cameraKey={JSON.stringify([
                            environmentId,
                            scope.organizationId,
                            branch,
                            scope.rootId,
                          ])}
                          entities={list}
                          selected={location.selected}
                          select={setSelected}
                          fallback={fallback}
                        />
                      </Suspense>
                    ) : view === "graph" ? (
                      <ul className="so-graph" aria-label="Организационные связи">
                        {list.map((e) => (
                          <li
                            key={e.id}
                            style={{
                              paddingInlineStart: Math.min(12, path(e).length - 1) * 12,
                            }}
                          >
                            {e.parentId && (
                              <small>{byId.get(e.parentId)?.title ?? e.parentId} → </small>
                            )}
                            <button onClick={() => setSelected(e.id)}>{e.title}</button>
                            <small
                              className="so-state"
                              aria-label={label(e.role ?? e.kind) + " · " + label(e.executionState)}
                            >
                              {e.role ?? e.kind} · {e.executionState}
                            </small>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <EntityTable
                        tableRows={tableRows}
                        level={level}
                        selected={location.selected}
                        setSelected={setSelected}
                      />
                    )}
                    {(view === "table" ? tableRows : list).length === 0 && (
                      <p>В этой выборке нет сущностей.</p>
                    )}
                    {page.more && (
                      <button onClick={() => setLimit((n) => n + 200)}>Показать ещё</button>
                    )}
                  </div>
                  {selection?.error && <p role="alert">{selection.error}</p>}
                  {selected && (
                    <div>
                      {(selected.kind === "matryoshka" ||
                        (selected.kind === "organization" && selected.parentId !== null)) && (
                        <button
                          onClick={() =>
                            open(organization, {
                              ...location,
                              root: selected.id,
                              selected: selected.id,
                            })
                          }
                        >
                          {selected.role === "worker"
                            ? "Открыть рабочее место"
                            : "Открыть поддерево"}
                        </button>
                      )}
                      <Detail
                        environmentId={environmentId}
                        key={[selected.id, seq, page.capabilities.grantEpoch].join("/")}
                        call={call}
                        entity={selected}
                        scope={scope}
                        seq={snapshot.readPoint.commitSeq}
                        ops={available}
                      />
                    </div>
                  )}
                </div>
                {available.includes("attention.list") && (
                  <LiveAttention
                    expected={cut === undefined ? expected : null}
                    mayDecide={available.includes("decision.record")}
                    onReceipt={record}
                    observedThrough={page.observedThrough}
                    key={page.capabilities.grantEpoch}
                    scope={scope}
                    call={call}
                    select={(id) => {
                      const { cut, ...live } = location;
                      open(organization, { ...live, selected: id });
                    }}
                  />
                )}
                {level === 3 && (
                  <WorkOrders
                    key={[scope.rootId, page.capabilities.grantEpoch].join("/")}
                    scope={scope}
                    snapshot={snapshot}
                    available={available}
                    expected={cut === undefined ? expected : null}
                    selected={scope.rootId ?? undefined}
                    call={call}
                    onReceipt={record}
                  />
                )}
              </>
            )}
            {tab === "Поручения" && (
              <WorkOrders
                key={[cut ?? "live", page.capabilities.grantEpoch].join("/")}
                ownerEnvironment={
                  ownerView && cut === undefined && !scope.rootId ? environmentId : undefined
                }
                scope={scope}
                snapshot={snapshot}
                available={available}
                expected={cut === undefined ? expected : null}
                selected={location.selected}
                call={call}
                onReceipt={record}
              />
            )}

            {tab === "История" && (
              <section>
                <h2>История и воспроизведение</h2>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const n = Number(manualCut);
                    if (Number.isSafeInteger(n) && n >= 0) {
                      playback.stop();
                      open(organization, { ...location, cut: n });
                    }
                  }}
                >
                  <label>
                    Номер фиксации
                    <input
                      type="number"
                      required
                      min="0"
                      value={manualCut}
                      onChange={(e) => setCut(e.target.value)}
                    />
                  </label>
                  <button>Открыть срез</button>
                </form>
                <HistoryTime
                  key={coordinate}
                  call={call}
                  scope={scope}
                  openCut={(cut) => {
                    playback.stop();
                    open(organization, { ...location, cut });
                  }}
                />
                {eventError && <p role="alert">{eventError}</p>}
                <ol className="min-w-0 grid-cols-1 wrap-anywhere" aria-label="События выборки">
                  {events.map((e) => (
                    <li key={e.id}>
                      <button
                        onClick={() => {
                          playback.stop();
                          open(organization, { ...location, cut: e.commitSeq });
                        }}
                      >
                        {e.commitSeq}
                      </button>{" "}
                      {eventLabel[e.type]}
                      {e.subjectId &&
                        byId.get(e.subjectId)?.title &&
                        " · " + byId.get(e.subjectId)?.title}
                      {e.recordedAt && " · Зафиксировано " + e.recordedAt}
                      {e.sourceOccurredAt
                        ? " · Время источника " + e.sourceOccurredAt
                        : " · Время источника неизвестно"}
                      <details>
                        <summary>Реквизиты события</summary>
                        <small>
                          {e.type}
                          {e.subjectId && " · " + e.subjectId}
                        </small>
                      </details>
                    </li>
                  ))}
                </ol>
                <Fork
                  historical={cut !== undefined}
                  nativeFork={page.capabilities.nativeFork === "available"}
                  call={call}
                  scope={scope}
                  snapshot={snapshot}
                  expected={expected}
                  ops={available}
                  onReceipt={record}
                  openBranch={(id) => open(organization, { branch: id })}
                />
              </section>
            )}
            {tab === "Ветви" && (
              <section>
                <h2>Ветви организации</h2>
                <div className="overflow-x-auto">
                  <table>
                    <thead>
                      <tr>
                        <th>Ветвь</th>
                        <th>Состояние</th>
                        <th>Источник</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.branches.map((b) => (
                        <tr key={b.id}>
                          <td>
                            <button onClick={() => open(organization, { branch: b.id })}>
                              {b.name}
                            </button>
                            <small className="so-identifier" title={b.id}>
                              {b.id}
                            </small>
                          </td>
                          <td>{label(b.executionState)}</td>
                          <td>
                            {b.parentBranchId ?? "—"}
                            {b.sourceCheckpoint && (
                              <small>
                                {b.sourceCheckpoint.id} · {b.sourceCheckpoint.digest}
                              </small>
                            )}
                            {b.sourceReadPoint && (
                              <small>Фиксация {b.sourceReadPoint.commitSeq}</small>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <Fork
                  historical={cut !== undefined}
                  nativeFork={page.capabilities.nativeFork === "available"}
                  call={call}
                  scope={scope}
                  snapshot={snapshot}
                  expected={expected}
                  ops={available}
                  onReceipt={record}
                  openBranch={(id) => open(organization, { branch: id })}
                />
                {page.moreBranches && (
                  <button onClick={() => setBranchLimit((n) => n + 200)}>Показать ещё ветви</button>
                )}
                {cut === undefined && expected && page.currentBranch && (
                  <BranchControls
                    key={page.currentBranch.id}
                    call={call}
                    scope={scope}
                    branch={page.currentBranch}
                    capabilities={page.capabilities}
                    expected={expected}
                    onReceipt={record}
                  />
                )}
                {available.includes("compare") && (
                  <Compare
                    call={call}
                    scope={scope}
                    snapshot={snapshot}
                    branches={page.branches}
                    expected={cut === undefined ? expected : null}
                    available={available}
                    onReceipt={record}
                  />
                )}
              </section>
            )}
            {tab === "Управление" && (
              <section>
                <h2>Управление</h2>
                {operation && expected && cut === undefined ? (
                  <>
                    {!(operation === "structure.change" && creatingHouse) && (
                      <label>
                        Операция
                        <select
                          aria-label="Операция"
                          value={operation}
                          onChange={(e) => {
                            setCreatingHouse(false);
                            choose(e.target.value as SobolOperation);
                          }}
                        >
                          {commands.map((c) => (
                            <option key={c} value={c}>
                              {operationLabels[c]}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {operation === "structure.change" && creatingHouse && (
                      <div className="so-toolbar">
                        <Button size="sm" variant="ghost" onClick={() => setCreatingHouse(false)}>
                          Все изменения состава
                        </Button>
                        {page.more && (
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => setLimit((limit) => limit + 200)}
                          >
                            Загрузить ещё участников
                          </Button>
                        )}
                      </div>
                    )}
                    <Action
                      key={[operation, creatingHouse].join("/")}
                      houseMembers={
                        operation === "structure.change" && creatingHouse ? all : undefined
                      }
                      op={operation}
                      scope={scope}
                      expected={expected}
                      call={call}
                      defaults={
                        operation === "structure.change" && creatingHouse
                          ? {
                              action: "create_module",
                              name: "",
                              parentId:
                                all.find((e) => e.kind === "organization" && e.parentId === null)
                                  ?.id ?? "",
                              guardianId: "",
                            }
                          : operation === "checkpoint.create"
                            ? {
                                fromReadPoint: {
                                  mode: "at",
                                  branchId: branch,
                                  commitSeq: snapshot.readPoint.commitSeq,
                                },
                              }
                            : undefined
                      }
                      onReceipt={record}
                    />
                  </>
                ) : (
                  <p>
                    {cut === undefined
                      ? "Нет доступной команды или подтверждённых ревизий."
                      : "Управление доступно в Live. Чтобы сохранить эту версию, откройте «Историю» и выберите «Создать точку выбранного среза»."}
                  </p>
                )}
              </section>
            )}
            {tab === "Запросы" && read && (
              <section>
                <h2>Запросы к срезу</h2>
                <label>
                  Запрос
                  <select
                    value={read}
                    onChange={(e) => chooseQuery(e.target.value as SobolOperation)}
                  >
                    {queries.map((q) => (
                      <option key={q} value={q}>
                        {operationLabels[q]}
                      </option>
                    ))}
                  </select>
                </label>
                <QueryPanel
                  key={[
                    read,
                    page.capabilities.bindingEpoch,
                    page.capabilities.grantEpoch,
                    location.cut ?? "live",
                  ].join("/")}
                  op={read}
                  call={call}
                  scope={scope}
                  snapshot={snapshot}
                />
              </section>
            )}
            {receipt &&
              canOperate &&
              receipt.coordinate === coordinate &&
              receipt.tab === tab &&
              tab !== "Управление" &&
              (cut === undefined ||
                receipt.value.audit.operation === "checkpoint.create" ||
                receipt.value.audit.operation === "branch.fork") && (
                <ReceiptView key={receipt.value.requestId} receipt={receipt.value} call={call} />
              )}
          </>
        )}
      </WorkspacePageContainer>
    </main>
  );
}
export default function OfficePage({ organization, location, open }: Props) {
  const env = usePrimaryEnvironmentId(),
    call = useMemo(() => (env ? officeClient(env) : null), [env]);
  const permissions = useOfficePermissions(env);
  if (!env || !call)
    return (
      <main className="sobol-office">
        <h1>Соболь Office</h1>
        <p role="status">Ожидание подключения T3…</p>
      </main>
    );
  if (!permissions.read)
    return (
      <main className="sobol-office">
        <h1>Соболь Office</h1>
        <p role="status">Для просмотра требуется доступ на чтение организации.</p>
      </main>
    );
  if (!validId(organization) || !validId(location.branch))
    return (
      <Entrance
        key={[env, permissions.operate].join("/")}
        environmentId={env}
        call={call}
        organization={organization}
        open={open}
        canOperate={permissions.operate}
      />
    );
  return (
    <Board
      key={[
        env,
        organization,
        location.branch,
        location.root ?? "",
        location.extent ?? "subtree",
        permissions.operate,
      ].join("\0")}
      organization={organization}
      canOperate={permissions.operate}
      environmentId={env}
      branch={location.branch}
      location={location}
      open={open}
      call={call}
    />
  );
}
