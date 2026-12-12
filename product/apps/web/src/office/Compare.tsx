import { accepts, acceptedFiles, acceptedOrders } from "./transferRead";
import { useEffect,useRef,useState } from "react";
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
  const target=branches.find(b=>b.id===scope.branchId);
  const destination=scope.rootId?snapshot.data.entities.find(e=>e.id===scope.rootId)?.title:undefined;
  const [selected, choose] = useState(""),
    other = others.find((b) => b.id === selected) ?? others[0];
  const [result, show] = useState<{
      out: Comparison;
      source: Source;
      orders: readonly Work[];
    } | null>(null),
    [error, fail] = useState(""),
    [busy, setBusy] = useState(false);
  const heading=useRef<HTMLHeadingElement>(null);
  useEffect(()=>{ if(result)heading.current?.focus(); },[result]);
  const [orderId, selectOrder] = useState(""),
    [artifactId, selectArtifact] = useState("");
  const order = result?.orders.find((o) => o.id === orderId),
    source = result?.source;
  const [picked,setPicked]=useState<{order:Work;files:Awaited<ReturnType<typeof acceptedFiles>>;error?:string}|null>(null);
  const files=picked?.order===order ? picked?.files : undefined;
  const artifact=files?.find(f=>f.ref.id===artifactId)?.ref;
  useEffect(()=>{
    let active=true;
    setPicked(null);
    if(source && order)void acceptedFiles(call,source,order,()=>active).then(files=>{
      if(!active)return;
      setPicked({order,files});
      if(files.length===1)selectArtifact(files[0]!.ref.id);
    }).catch((e:unknown)=>{if(active)setPicked({order,files:[],error:e instanceof Error?e.message:String(e)});});
    return ()=>{active=false;};
  },[call,order,source]);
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
      const orders=available.includes("workOrders.list") ? await acceptedOrders(call,right) : [];
      show({out:comparison, source:right, orders});
    } catch (e) {
      fail(e instanceof Error?e.message:String(e));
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
                  {b.name}
                </option>
              ))}
            </select>
          </label>
          <p>Назначение · {target?.name ?? scope.branchId}{scope.rootId && " / "+(destination ?? scope.rootId)}</p>
          <details>
            <summary>Реквизиты назначения</summary>
            <small>{scope.branchId} / {scope.rootId ?? scope.organizationId}</small>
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
          <div className="overflow-x-auto"><table>
            <thead>
              <tr>
                <th>Происхождение</th>
                <th>Назначение</th>
                <th>Источник</th>
                <th>Изменение</th>
              </tr>
            </thead>
            <tbody>
              {result.out.data.items.map((row) => (
                <tr key={JSON.stringify([row.originId, row.leftId, row.rightId])}>
                  <td>{row.originId}</td>
                  <td>{row.leftId ?? "—"}</td>
                  <td>{row.rightId ?? "—"}</td>
                  <td>
                    {row.change}
                    <small>{row.dimensions.join(" · ")}</small>
                  </td>
                </tr>
              ))}
            </tbody>
          </table></div>
          <details>
            <summary>Сопоставимость ресурсов и контекста</summary>
            <h3>Общий предок</h3>
            <Facts value={result.out.data.commonAncestorMetrics} />
            <h3>Назначение · приращение</h3>
            <Facts value={result.out.data.leftIncrementalMetrics} />
            <Facts value={result.out.data.leftContext} />
            <h3>Источник · приращение</h3>
            <Facts value={result.out.data.rightIncrementalMetrics} />
            <Facts value={result.out.data.rightContext} />
            <h3>Ограничения сравнения</h3>
            <Facts value={result.out.data.comparability} />
          </details>
          {result.out.page.hasMore && (
            <p>Показана первая страница. Остальные страницы доступны в разделе запросов.</p>
          )}
          {available.includes("result.transfer") && expected && available.includes("artifact.get") && available.includes("acceptance.get") && (
            <section>
              <h3>Перенос принятого результата</h3>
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
                      {o.title}
                    </option>
                  ))}
                </select>
              </label>
              {order && !files && <p role="status">Проверяем версии и решения…</p>}
              {order && files?.length===0 && <p role="status">{picked?.error ?? "В этом срезе нет доступных принятых версий."}</p>}
              {order && files && files.length>0 && (
                <label>
                  Артефакт
                  <select aria-label="Артефакт" value={artifactId} onChange={(e) => selectArtifact(e.target.value)}>
                    <option value="">Выберите артефакт</option>
                    {files.map(({ref:r,name}) => (
                      <option key={r.id} value={r.id}>
                        {name} · {r.digest.slice(7,19)}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {artifact && order?.criteriaRef && available.includes("acceptance.get") && (
                <AcceptedTransfer
                  key={[result.source.readPoint.commitSeq, order.id, artifact.digest].join("/")}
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
  order,
  artifact,
  expected,
  onReceipt,
}: {
  call: Call;
  scope: Scope;
  source: Source;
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
  const [candidates,setCandidates]=useState<{id:string;digest:string}[]>([]);
  const [discovery,setDiscovery]=useState("");
  useEffect(()=>{
    let active=true;
    async function discover(){
      const item=checked(await call("artifact.get",{scope:source.scope,readPoint:source.readPoint,args:{artifactRef:artifact}})).data.artifact;
      if(item.digest!==artifact.digest||item.producerWorkOrderId!==order.id)throw Error("Объект источника не соответствует выбранному поручению.");
      const ids=new Set(item.acceptanceIds),found=new Map<string,string>(),seen=new Set<string>();
      let cursor:string|null=null;
      while(active && found.size<ids.size){
        const result:Extract<SobolOutput<"events.read">,{data:unknown}>=checked(await call("events.read",
          {scope:source.scope,readPoint:source.readPoint,args:{types:["acceptance.recorded"]},page:{limit:50,cursor}}));
        if(result.readPoint.commitSeq!==source.readPoint.commitSeq || result.readPoint.branchId!==source.scope.branchId) throw Error("Сменился срез источника.");
        for(const event of result.data.events) for(const ref of event.changedRefs){
          if(ref.kind==="acceptance" && ref.digest && ids.has(ref.id) && ref.scope.branchId===source.scope.branchId && ref.commitSeq<=source.readPoint.commitSeq)
            found.set(ref.id,ref.digest);
        }
        if(!result.page.hasMore)break;
        cursor=result.page.nextCursor;
        if(!cursor||seen.has(cursor))throw Error("Не удалось продолжить журнал приёмки.");
        seen.add(cursor);
      }
      if(active){
        const references=[...found].map(([id,digest])=>({id,digest}));
        setCandidates(references);setDiscovery("");
        if(references.length===1){setId(references[0]!.id);setDigest(references[0]!.digest);}
      }
    }
    void discover().catch((e:unknown)=>{if(active)setDiscovery(e instanceof Error?e.message:String(e));});
    return ()=>{active=false;};
  },[call,source,order.id,artifact]);
  async function verify() {
    if (!criteria || busy) return;
    setBusy(true);
    approve(null);
    fail("");
    try {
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
        read.readPoint.commitSeq!==source.readPoint.commitSeq ||
        read.readPoint.branchId!==source.scope.branchId ||
        !accepts(d,order,artifact)
      ) {
        throw Error(
          "Решение не подтверждает независимую приёмку выбранной версии результата и критериев.",
        );
      }
      approve({ id, digest, reviewer: d.reviewerIdentityRef });
    } catch (e) {
      fail(e instanceof Error?e.message:String(e));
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
        <fieldset disabled={busy}>
          <legend>Квитанция независимой приёмки</legend>
          {candidates.length>0 && <label>Решение из журнала источника<select aria-label="Решение из журнала источника" value={candidates.some(c=>c.id===id&&c.digest===digest)?id:""}
            onChange={e=>{const found=candidates.find(c=>c.id===e.target.value);setId(found?.id??"");setDigest(found?.digest??"");approve(null);}}>
              <option value="">Выберите решение</option>{candidates.map(c=><option key={c.id} value={c.id}>{c.id}</option>)}</select></label>}
          {discovery && <p role="status">{discovery}</p>}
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
          <button>Проверить решение</button>
        </fieldset>
      </form>
      {error && <p role="alert">{error}</p>}
      {approved && criteria && (
        <>
          <p>Независимый приёмщик · {approved.reviewer}</p>
          <Action
            op="result.transfer"
            receiptInParent
            defaults={{targetParentId:scope.rootId}}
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
            onReceipt={(receipt)=>{
              if(receipt.status==="succeeded") approve(null);
              onReceipt(receipt);
            }}
          />
        </>
      )}
    </section>
  );
}
