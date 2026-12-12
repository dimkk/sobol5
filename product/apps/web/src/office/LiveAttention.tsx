import { useEffect, useState } from "react";
import {Action} from "./Action";
import { checked, type Call, type Scope,type Expected,type Receipt } from "./model";
import type { SobolOutput } from "@t3tools/contracts/sobol-office";
type Result = Extract<SobolOutput<"attention.list">, { data: unknown }>;
export function LiveAttention({
  call,
  scope,
  select,
  observedThrough,
  expected,
  mayDecide,
  onReceipt,
}: {
  call: Call;
  scope: Scope;
  observedThrough: number;
  expected:Expected|null;
  mayDecide:boolean;
  onReceipt:(r:Receipt)=>void;
  select: (id: string) => void;
}) {
  const [answer, show] = useState<Result | null>(null),
    [error, fail] = useState("");
  const [request,setRequest]=useState("");
  const [resolution,choose]=useState<"approved"|"rejected"|"deferred">("approved");
  const [later,setLater]=useState("");
  const time=later?new Date(later).valueOf():NaN;
  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const next = checked(
          await call("attention.list", {
            scope,
            readPoint: { mode: "live" },
            args: {},
            page: { limit: 50 },
          }),
        );
        if (active) {
          show(next);
          fail("");
        }
      } catch (e) {
        if (active) {
          show(null);
          fail(String(e));
        }
      }
    }
    void refresh();
    return () => {
      active = false;
    };
  }, [call, scope, observedThrough]);
  return (
    <section aria-label="Внимание владельца">
      <h2>Внимание · Live {answer?.readPoint.commitSeq}</h2>
      {error && <p role="alert">{error}</p>}
      {answer &&
        (!answer.data.items.length ? (
          <p>Открытых сигналов нет</p>
        ) : (
          <ul>
            {answer.data.items.map((a) => (
              <li key={a.id}>
                <button onClick={() => select(a.subjectId)}>{a.title}</button> · {a.severity}
                <p>{a.reason}</p>
                {a.suggestedOperation==="decision.record"&&mayDecide&&expected&&<>
                  <button onClick={()=>{setRequest(a.id);choose("approved");setLater("");}}>Ответить на запрос</button>
                  {request===a.id&&<section><label>Решение<select value={resolution} onChange={e=>choose(e.target.value as typeof resolution)}>
                    <option value="approved">Одобрить</option><option value="rejected">Отклонить</option><option value="deferred">Отложить</option></select></label>
                    {resolution==="deferred"&&<label>Отложить до<input type="datetime-local" required value={later} onChange={e=>setLater(e.target.value)}/></label>}
                    {(resolution!=="deferred"||Number.isFinite(time))&&<Action receiptInParent key={[a.id,resolution,later].join("/")} op="decision.record" call={call}
                      scope={scope} expected={expected} locked={{decisionRequestId:a.id,decision:resolution,deferUntil:resolution==="deferred"?new Date(time).toISOString():null}}
                      defaults={{evidenceRefs:a.evidenceRefs.map(r=>({id:r.id,digest:r.digest}))}} onReceipt={r=>{onReceipt(r);if(r.status==="succeeded")setRequest("");}}/>}
                  </section>}
                </>}
              </li>
            ))}
          </ul>
        ))}
    </section>
  );
}
