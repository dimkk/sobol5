import { useEffect, useState } from "react";
import { checked, type Call, type Scope } from "./model";
import type { SobolOutput } from "@t3tools/contracts/sobol-office";
type Result = Extract<SobolOutput<"attention.list">, { data: unknown }>;
export function LiveAttention({
  call,
  scope,
  select,
}: {
  call: Call;
  scope: Scope;
  select: (id: string) => void;
}) {
  const [answer, show] = useState<Result | null>(null),
    [error, fail] = useState("");
  useEffect(() => {
    let active = true,
      timer: ReturnType<typeof setTimeout> | undefined;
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
      if (active) timer = setTimeout(() => void refresh(), 1000);
    }
    void refresh();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [call, scope]);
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
              </li>
            ))}
          </ul>
        ))}
    </section>
  );
}
