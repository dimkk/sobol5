import { Link } from "@tanstack/react-router";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  sobolOperation,
  type SobolOperation,
  type SobolOutput,
} from "@t3tools/contracts/sobol-office";
import { usePrimaryEnvironmentId } from "../state/environments";
import type {EnvironmentId} from "@t3tools/contracts";
import {watchOffice} from "./watch";
import { officeClient, officeObserver, useOfficePermissions } from "./native";
import { Action, ReceiptView } from "./Action";
import { Facts, QueryPanel } from "./QueryPanel";
import {
  ancestry,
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
import { WorkOrders } from "./WorkOrders";
import { LiveAttention } from "./LiveAttention";
import { organizationLevel, visibleMembers } from "./organization";
import { loadPage, type Page } from "./read";
import "./office.css";

const Space = lazy(() => import("./Space"));
type Open = (organization: string | undefined, location: Location) => void;
type Props = { organization: string | undefined; location: Location; open: Open };
function Entrance({
  canOperate,
  call,
  open,
  organization,
}: {
  call: Call;
  open: Open;
  organization: string | undefined;
  canOperate: boolean;
}) {
  const [org, setOrg] = useState(organization ?? ""),
    [branch, setBranch] = useState("");
  const [policy, setPolicy] = useState(1),
    [created, setCreated] = useState<Receipt | null>(null);
  return (
    <main className="sobol-office">
      <header>
        <h1>Соболь Office</h1>
      </header>
      <div className="so-columns">
        <section>
          <h2>Открыть организацию</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (validId(org) && validId(branch)) open(org, { branch });
            }}
          >
            <label>
              Организация
              <input
                value={org}
                onChange={(e) => setOrg(e.target.value)}
                required
                maxLength={192}
              />
            </label>
            <label>
              Ветвь
              <input
                value={branch}
                onChange={(e) => setBranch(e.target.value)}
                required
                maxLength={192}
              />
            </label>
            <button disabled={!validId(org) || !validId(branch)}>Открыть</button>
          </form>
        </section>
        {canOperate && <section>
          <h2>Создать организацию</h2>
          <label>
            Ревизия политики
            <input
              type="number"
              min="0"
              value={policy}
              onChange={(e) => setPolicy(Number(e.target.value))}
            />
          </label>
          <Action
            op="organization.create"
            scope={null}
            expected={{ policyRevision: policy }}
            call={call}
            onReceipt={(r) => setCreated(r)}
          />
          {created?.status === "succeeded" && created.resultRef && (
            <button
              onClick={() => {
                const scope = created.resultRef!.scope;
                open(scope.organizationId, { branch: scope.branchId });
              }}
            >
              Открыть созданную организацию
            </button>
          )}
        </section>}
      </div>
    </main>
  );
}
type EventRow = Extract<SobolOutput<"events.read">, { data: unknown }>["data"]["events"][number];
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
    detail: Extract<SobolOutput<"entity.get">,{data:unknown}>["data"]|null;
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
        <dt>Идентификатор</dt>
        <dd>{entity.id}</dd>
        <dt>Роль</dt>
        <dd>{entity.role ?? entity.kind}</dd>
        <dt>Состояние</dt>
        <dd>{entity.executionState}</dd>
        <dt>Поручение</dt>
        <dd>{entity.activeWorkOrderId ?? "Нет"}</dd>
        <dt>Сессия T3</dt>
        <dd>{entity.nativeSessionId ?? "Нет привязки"}</dd>
      </dl>
      {result?.error && <p role="alert">{result.error}</p>}
      {result?.detail?.links.filter(l=>l.kind==="t3_session").map(l=><Link key={l.ref} to="/$environmentId/$threadId"
        params={{environmentId,threadId:l.ref}}>{l.label}</Link>)}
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
const tabs = ["Обзор", "Поручения", "История", "Ветви", "Управление", "Запросы"] as const;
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
    [branchLimit,setBranchLimit] = useState(200);
  const [tab, setTab] = useState<(typeof tabs)[number]>("Обзор"),
    [filter, search] = useState(""),
    [op, choose] = useState<SobolOperation>("scope.pause");
  const [query, chooseQuery] = useState<SobolOperation>("resources.get"),
    [manualCut, setCut] = useState("");
  const [lost, setLost] = useState(false),
    [receipt, setReceipt] = useState<Receipt | null>(null);
  const fallback = useCallback(() => setLost(true), []);
  const [eventPage, setEvents] = useState<{
      coordinate: string;
      seq: number;
      events: readonly EventRow[];
    } | null>(null),
    [eventError, setEventError] = useState("");
  const [speed, setSpeed] = useState(1),
    [playing, setPlaying] = useState(false),
    playList = useRef<number[]>([]);
  useEffect(() => watchOffice<Page>(
    (previous,active)=>loadPage(call,scope,location.cut,limit,previous,active,branchLimit),
    officeObserver(environmentId,scope),
    next=>{
      setShown(old=>old?.coordinate===coordinate && old.page===next ? old : {coordinate,page:next});
      setFailure("");
    },
    message=>{setShown(null);setReceipt(null);setFailure(message);},
  ),[call,environmentId,scope,location.cut,limit,branchLimit,version,coordinate]);
  const snapshot = page?.snapshot,
    seq = snapshot?.readPoint.commitSeq;
  const hasEvents = page?.capabilities.availableOperations.includes("events.read");
  useEffect(() => {
    let active = true;
    if (tab !== "История" || !hasEvents || seq === undefined) return;
    const readPoint = { mode: "at" as const, branchId: branch, commitSeq: seq };
    void call("events.read", {
      scope,
      readPoint,
      args: { afterCommitSeq: Math.max(0, seq - 200) },
      page: { limit: 200 },
    })
      .then((v) => {
        const output = checked(v);
        if (active) {
          setEvents({ coordinate, seq, events: output.data.events });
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
  useEffect(() => {
    if (!playing) return;
    const next = playList.current.find((s) => s > (cut ?? -1));
    if (next === undefined) {
      setPlaying(false);
      return;
    }
    const timer = setTimeout(() => open(organization, { ...location, cut: next }), 1000 / speed);
    return () => clearTimeout(timer);
  }, [cut, playing, speed, organization, open, location]);
  const view = lost ? "table" : (location.view ?? "space");
  const all = snapshot?.data.entities ?? [],
    byId = new Map(all.map((e) => [e.id, e]));
  const visibleSelection = location.selected ? byId.get(location.selected) : undefined;
  const selectedId=location.selected;
  const canReadEntity=available.includes("entity.get");
  const selectionKey = JSON.stringify([coordinate,seq,selectedId,page?.capabilities.serverEpoch,page?.capabilities.bindingEpoch,page?.capabilities.grantEpoch]);
  const [lookup,setLookup] = useState<{key:string,entity?:Entity,error?:string}|null>(null);
  useEffect(()=>{
    let active=true;
    if(!visibleSelection && selectedId && seq!==undefined && canReadEntity){
      const readPoint={mode:"at" as const,branchId:branch,commitSeq:seq};
      void call("entity.get",{scope,readPoint,args:{entityId:selectedId}}).then(out=>{
        const res=checked(out);
        if(res.data.entity.id!==selectedId || res.readPoint.branchId!==branch || res.readPoint.commitSeq!==seq) throw Error("Сущность относится к другому срезу");
        if(active) setLookup({key:selectionKey,entity:res.data.entity});
      }).catch((failure:unknown)=>{if(active) setLookup({key:selectionKey,error:String(failure)});});
    }
    return ()=>{active=false;};
  },[call,scope,branch,seq,selectedId,visibleSelection,canReadEntity,selectionKey]);
  const selection = lookup?.key===selectionKey ? lookup : null;
  const selected = visibleSelection ?? selection?.entity;
  const level = organizationLevel(all, scope.rootId),
    people = visibleMembers(all, scope.rootId, snapshot?.data.advisorId ?? null);
  const matches = (e:Entity) => (e.title+" "+e.id).toLowerCase().includes(filter.toLowerCase());
  const list=people.filter(matches), tableRows=all.filter(matches);
  const setSelected = (id: string) => open(organization, { ...location, selected: id });
  const expected = canOperate ? page?.liveExpected ?? null : null;
  function record(r: Receipt) {
    setReceipt(r);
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
      <header>
        <div>
          <h1>Соболь Office</h1>
          <p>
            {organization} / {branch}
          </p>
        </div>
        <button onClick={() => open(undefined, {})}>Сменить организацию</button>
      </header>
      <nav aria-label="Разделы Office" className="so-toolbar">
        {tabs.map((t) => (
          <button key={t} aria-pressed={t === tab} onClick={() => setTab(t)}>
            {t}
          </button>
        ))}
      </nav>
      <div className="so-status">
        <strong>{cut === undefined ? "Live" : "История"}</strong>
        <span data-testid="office-commit">{seq === undefined ? "—" : seq}</span>
        <span>
          {snapshot?.coverage.stateCoverage ?? "—"} / native{" "}
          {snapshot?.coverage.nativeCoverage ?? "—"}
        </span>
        <button onClick={() => refresh((v) => v + 1)}>Обновить</button>
      </div>
      {failure && <p role="alert">{failure}</p>}
      {!snapshot && !failure && <p role="status">Чтение состояния…</p>}
      {page && snapshot && (
        <>
          {snapshot.coverage.gaps.length > 0 && (
            <details>
              <summary>Пробелы в данных · {snapshot.coverage.gaps.length}</summary>
              <ul>
                {snapshot.coverage.gaps.map((g, i) => (
                  <li key={i}>
                    {g.layer} · {g.reason}
                  </li>
                ))}
              </ul>
            </details>
          )}
          {tab === "Обзор" && (
            <>
              <h2>
                {level === 1
                  ? "L1 · Организация"
                  : level === 2
                    ? "L2 · Модуль"
                    : "L3 · Рабочее место"}
              </h2>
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
                    <span> / {byId.get(location.root)?.title ?? location.root}</span>
                    <label>
                      Охват области
                      <select
                        aria-label="Охват области"
                        value={scope.extent}
                        onChange={(event) => {
                          const { extent, ...rest } = location;
                          open(organization, event.target.value === "self" ? { ...rest, extent: "self" } : rest);
                        }}
                      >
                        <option value="subtree">С подчинёнными сущностями</option>
                        <option value="self">Только выбранная сущность</option>
                      </select>
                    </label>
                  </>
                )}
                {selected && <span> / {selected.title}</span>}
              </nav>
              <details>
                <summary>Организационное дерево</summary>
                <ul>
                  {all
                    .filter((e) => e.kind === "matryoshka" || e.kind === "organization")
                    .map((e) => (
                      <li key={e.id}>
                        <button
                          onClick={() =>
                            open(organization, { ...location, root: e.id, selected: e.id })
                          }
                        >
                          {ancestry(all, e.id)
                            .map((p) => p.title)
                            .join(" / ")}
                        </button>{" "}
                        · {e.executionState}
                      </li>
                    ))}
                </ul>
              </details>
              <div className="so-toolbar">
                <label>
                  Найти
                  <input type="search" value={filter} onChange={(e) => search(e.target.value)} />
                </label>
                {(["space", "graph", "table"] as const).map((v, i) => (
                  <button
                    key={v}
                    aria-pressed={view === v}
                    onClick={() => {
                      setLost(false);
                      open(organization, { ...location, view: v });
                    }}
                  >
                    {["Пространство", "Граф", "Таблица"][i]}
                  </button>
                ))}
              </div>
              {lost && <p role="status">WebGL недоступен. Открыта таблица.</p>}
              <div className="so-work">
                <div>
                  {view === "space" ? (
                    <Suspense fallback={<p>Загрузка пространства…</p>}>
                      <Space
                        cameraKey={JSON.stringify([environmentId,scope.organizationId,branch,scope.rootId])}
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
                            paddingInlineStart: Math.min(12, ancestry(all, e.id).length - 1) * 12,
                          }}
                        >
                          {e.parentId && (
                            <small>{byId.get(e.parentId)?.title ?? e.parentId} → </small>
                          )}
                          <button onClick={() => setSelected(e.id)}>{e.title}</button>
                          <small>
                            {e.role ?? e.kind} · {e.executionState}
                          </small>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <table>
                      <thead>
                        <tr>
                          <th>Сущность</th>
                          <th>Роль</th>
                          <th>Состояние</th>
                        </tr>
                      </thead>
                      <tbody>
                        {tableRows.map((e) => (
                          <tr key={e.id} aria-selected={location.selected === e.id}>
                            <td>
                              <button onClick={() => setSelected(e.id)}>{e.title}</button>
                              <small>{e.id}</small>
                            </td>
                            <td>{e.role ?? e.kind}</td>
                            <td>{e.executionState}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                  {(view==="table"?tableRows:list).length === 0 && <p>В этой выборке нет сущностей.</p>}
                  {page.more && (
                    <button onClick={() => setLimit((n) => n + 200)}>Показать ещё</button>
                  )}
                </div>
                {selection?.error && <p role="alert">{selection.error}</p>}
                {selected && (
                  <div>
                    {(selected.kind === "matryoshka" || selected.kind==="organization" && selected.parentId!==null) && (
                      <button
                        onClick={() =>
                          open(organization, {
                            ...location,
                            root: selected.id,
                            selected: selected.id,
                          })
                        }
                      >
                        {selected.role === "worker" ? "Открыть рабочее место" : "Открыть поддерево"}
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
                  expected={expected} mayDecide={available.includes("decision.record")} onReceipt={record}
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
                    setPlaying(false);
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
              <HistoryTime key={coordinate} call={call} scope={scope} openCut={(cut) => {
                setPlaying(false);
                open(organization, { ...location, cut });
              }} />
              <div className="so-toolbar">
                <button
                  onClick={() => {
                    setPlaying(false);
                    const { cut, ...rest } = location;
                    open(organization, rest);
                  }}
                >
                  Вернуться в Live
                </button>
                <button
                  disabled={!playing && points.length < 2}
                  onClick={() => {
                    if (playing) {
                      setPlaying(false);
                      return;
                    }
                    playList.current = points;
                    open(organization, { ...location, cut: points[0]! });
                    setPlaying(true);
                  }}
                >
                  {playing ? "Остановить воспроизведение" : "Воспроизвести выборку"}
                </button>
                <label>
                  Скорость
                  <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
                    {[0.5, 1, 2, 4].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </label>
              </div>
              {eventError && <p role="alert">{eventError}</p>}
              <ol>
                {events.map((e) => (
                  <li key={e.id}>
                    <button
                      onClick={() => {
                        setPlaying(false);
                        open(organization, { ...location, cut: e.commitSeq });
                      }}
                    >
                      {e.commitSeq}
                    </button>{" "}
                    {e.type} · {e.subjectId}
                    {e.recordedAt && " · Зафиксировано " + e.recordedAt}
                    {e.sourceOccurredAt ? " · Время источника " + e.sourceOccurredAt : " · Время источника неизвестно"}
                  </li>
                ))}
              </ol>
              <Fork
                nativeFork={page.capabilities.nativeFork==="available"}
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
                        <small>{b.id}</small>
                      </td>
                      <td>{b.executionState}</td>
                      <td>
                        {b.parentBranchId ?? "—"}
                        {b.sourceCheckpoint && (
                          <small>
                            {b.sourceCheckpoint.id} · {b.sourceCheckpoint.digest}
                          </small>
                        )}
                        {b.sourceReadPoint && <small>Фиксация {b.sourceReadPoint.commitSeq}</small>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <Fork
                nativeFork={page.capabilities.nativeFork==="available"}
                call={call}
                scope={scope}
                snapshot={snapshot}
                expected={expected}
                ops={available}
                onReceipt={record}
                openBranch={(id) => open(organization, { branch: id })}
              />
              {page.moreBranches && <button onClick={()=>setBranchLimit(n=>n+200)}>Показать ещё ветви</button>}
              {cut === undefined && expected && page.currentBranch && (
                <BranchControls key={page.currentBranch.id} call={call} scope={scope} branch={page.currentBranch} capabilities={page.capabilities} expected={expected} onReceipt={record}/>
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
                  <label>
                    Операция
                    <select
                      aria-label="Операция"
                      value={operation}
                      onChange={(e) => choose(e.target.value as SobolOperation)}
                    >
                      {commands.map((c) => (
                        <option key={c}>{c}</option>
                      ))}
                    </select>
                  </label>
                  <Action
                    key={operation}
                    op={operation}
                    scope={scope}
                    expected={expected}
                    call={call}
                    defaults={
                      operation === "checkpoint.create"
                        ? {
                            fromReadPoint: {
                              mode: "at",
                              branchId: branch,
                              commitSeq: snapshot.readPoint.commitSeq,
                            },
                          }
                        : undefined
                    }
                    onReceipt={(r) => {
                      setReceipt(r);
                      refresh((v) => v + 1);
                    }}
                  />
                </>
              ) : (
                <p>
                  {cut === undefined
                    ? "Нет доступной команды или подтверждённых ревизий."
                    : "Управление доступно в Live. Для исторической точки укажите её срез в checkpoint.create."}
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
                    <option key={q}>{q}</option>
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
          {receipt && tab !== "Управление" && <ReceiptView receipt={receipt} />}
        </>
      )}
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
  if (!permissions.read) return <main className="sobol-office"><h1>Соболь Office</h1><p role="status">Для просмотра требуется доступ на чтение организации.</p></main>;
  if (!validId(organization) || !validId(location.branch))
    return <Entrance call={call} organization={organization} open={open} canOperate={permissions.operate} />;
  return (
    <Board
      key={[env, organization, location.branch, location.root ?? ""].join("\0")}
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
