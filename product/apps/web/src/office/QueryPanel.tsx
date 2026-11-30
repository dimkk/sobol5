import { useMemo, useState } from "react";
import { parseSobolInput, type SobolOperation } from "@t3tools/contracts/sobol-office";
import { Fields, argsSchema, initial, type Value } from "./fields";
import type { Call, Scope, Snapshot } from "./model";
export function Facts({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <span aria-label="Нет данных">—</span>;
  if (Array.isArray(value))
    return value.length ? (
      <ol>
        {value.map((v, i) => (
          <li key={i}>
            <Facts value={v} />
          </li>
        ))}
      </ol>
    ) : (
      <span>Нет записей</span>
    );
  if (typeof value === "object")
    return (
      <dl>
        {Object.entries(value).map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>
              <Facts value={v} />
            </dd>
          </div>
        ))}
      </dl>
    );
  return <span>{String(value)}</span>;
}
export function QueryPanel({
  op,
  call,
  scope,
  snapshot,
}: {
  op: SobolOperation;
  call: Call;
  scope: Scope;
  snapshot: Snapshot;
}) {
  const { schema, defs, paged } = useMemo(() => argsSchema(op), [op]),
    [args, setArgs] = useState(() => initial(schema, defs));
  const [answer, setAnswer] = useState<unknown>(null),
    [cursor, setCursor] = useState<string | null>(null);
  const [pending, setPending] = useState(false),
    [error, setError] = useState("");
  const [fixed, setFixed] = useState<{ seq: number; args: Value } | null>(null);
  async function run(next = false) {
    if (pending) return;
    setPending(true);
    setError("");
    const seq = next && fixed ? fixed.seq : snapshot.readPoint.commitSeq,
      queryArgs = next && fixed ? fixed.args : args;
    try {
      const tool = op;
      const req = {
        scope,
        readPoint: { mode: "at", branchId: scope.branchId, commitSeq: seq },
        args: queryArgs,
        ...(paged ? { page: { limit: 50, cursor: next ? cursor : null } } : {}),
      };
      const response = await call(tool, parseSobolInput(tool, req));
      if ("error" in response && response.error)
        throw Error(response.error.code + " · " + response.error.detail);
      if (!("data" in response)) throw Error("Ответ без данных");
      if (response.readPoint.branchId !== scope.branchId || response.readPoint.commitSeq !== seq)
        throw Error("Сменился срез");
      setAnswer(response.data);
      setFixed({ seq, args: queryArgs });
      setCursor("page" in response ? response.page.nextCursor : null);
    } catch (e) {
      setAnswer(null);
      setCursor(null);
      setError(String(e));
    } finally {
      setPending(false);
    }
  }
  return (
    <section>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run();
        }}
      >
        <Fields name="args" schema={schema} defs={defs} value={args} change={setArgs} />
        <button disabled={pending}>Прочитать</button>
      </form>
      {error && <p role="alert">{error}</p>}
      {answer !== null && (
        <section>
          <h3>
            {op} · {fixed?.seq}
          </h3>
          <Facts value={answer} />
        </section>
      )}
      {cursor && (
        <button disabled={pending} onClick={() => void run(true)}>
          Следующая страница
        </button>
      )}
    </section>
  );
}
