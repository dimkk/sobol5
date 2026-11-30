import {uuidV4Unsafe} from "effect/crypto/SecureRandom";
import { useMemo, useRef, useState } from "react";
import {
  parseSobolInput,
  type SobolOperation,
  type SobolInput,
} from "@t3tools/contracts/sobol-office";
import { Fields, argsSchema, initial, type Value } from "./fields";
import { checked, type Call, type Scope, type Expected, type Receipt } from "./model";
export function ReceiptView({ receipt: r }: { receipt: Receipt }) {
  return (
    <section role="status" aria-label="Квитанция" className="so-receipt">
      <h3>Квитанция · {r.status}</h3>
      <dl>
        <dt>Операция</dt>
        <dd>{r.operationId}</dd>
        <dt>Запрос</dt>
        <dd>{r.requestId}</dd>
        <dt>Фиксация</dt>
        <dd>{r.commitSeq}</dd>
        {r.phase && (
          <>
            <dt>Фаза</dt>
            <dd>{r.phase}</dd>
          </>
        )}
        <dt>Канал</dt>
        <dd>{r.audit.channel}</dd>
        <dt>Отпечаток</dt>
        <dd>{r.intentDigest}</dd>
        {r.resultRef && (
          <>
            <dt>Результат</dt>
            <dd>{r.resultRef.id}</dd>
          </>
        )}
      </dl>
      {r.error && (
        <p>
          {r.error.code} · {r.error.detail}
        </p>
      )}
      {r.nextAction && <p>{r.nextAction.detail}</p>}
    </section>
  );
}
export function Action({
  op,
  scope,
  expected,
  call,
  defaults,
  locked,
  preparedArgsOnly = false,
  onReceipt,
}: {
  op: SobolOperation;
  scope: Scope | null;
  expected: Expected | { policyRevision: number };
  call: Call;
  defaults?: Record<string, Value> | undefined;
  locked?: Record<string, Value> | undefined;
  preparedArgsOnly?: boolean;
  onReceipt: (r: Receipt) => void;
}) {
  const { schema, defs } = useMemo(() => argsSchema(op), [op]);
  const [value, setValue] = useState<Value>(() => ({
    ...(initial(schema, defs) as Record<string, Value>),
    ...defaults,
  }));
  const [pending, setPending] = useState<Extract<
    SobolInput<SobolOperation>,
    { requestId: string }
  > | null>(null);
  const [working, setWorking] = useState(false),
    [error, setError] = useState(""),
    [receipt, setReceipt] = useState<Receipt | null>(null);
  const sending = useRef(false);
  const editSchema = useMemo(
    () => ({
      ...schema,
      properties: Object.fromEntries(
        Object.entries(schema.properties ?? {}).filter(([k]) => !Object.hasOwn(locked ?? {}, k)),
      ),
      required: schema.required?.filter((k) => !Object.hasOwn(locked ?? {}, k)) ?? [],
    }),
    [schema, locked],
  );
  function prepare() {
    setError("");
    setReceipt(null);
    try {
      const parsed = parseSobolInput(op, {
        ...(scope && { scope }),
        args: { ...(value as Record<string, Value>), ...locked },
        expected,
        requestId: uuidV4Unsafe(),
      });
      if (!("requestId" in parsed)) throw Error("Требуется операция записи");
      setPending(parsed);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }
  async function submit() {
    if (!pending || sending.current) return;
    sending.current = true;
    setWorking(true);
    setError("");
    try {
      const result = await call(op, pending);
      if (!("status" in result)) throw Error("Ответ без квитанции");
      setReceipt(result);
      setPending(null);
      onReceipt(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      sending.current = false;
      setWorking(false);
    }
  }
  async function reconcile() {
    const requestId = pending?.requestId ?? receipt?.requestId;
    if (!scope || !requestId || sending.current) return;
    sending.current = true;
    setWorking(true);
    try {
      const out = checked(
        await call("operation.get", { scope, readPoint: { mode: "live" }, args: { requestId } }),
      );
      if (out.data.receipt.requestId !== requestId || out.data.receipt.audit.operation !== op)
        throw Error("Квитанция относится к другому запросу");
      setPending(null);
      setReceipt(out.data.receipt);
      setError("");
      onReceipt(out.data.receipt);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      sending.current = false;
      setWorking(false);
    }
  }
  return (
    <section>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          prepare();
        }}
      >
        <fieldset disabled={!!pending}>
          {locked && (
            <dl>
              {Object.entries(locked).map(([name, v]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{typeof v === "object" ? JSON.stringify(v) : String(v)}</dd>
                </div>
              ))}
            </dl>
          )}
          {!preparedArgsOnly && (
            <Fields name="args" schema={editSchema} defs={defs} value={value} change={setValue} />
          )}
          <button type="submit">Проверить команду</button>
        </fieldset>
      </form>
      {pending && (
        <section className="so-confirm">
          <h3>{op}</h3>
          <p>
            {scope
              ? [
                  scope.organizationId,
                  scope.branchId,
                  scope.rootId ?? "Вся организация",
                  scope.extent,
                ].join(" / ")
              : "Новая организация"}
          </p>
          <p>Ожидаемое состояние · {JSON.stringify(pending.expected)}</p>
          <code>{pending.requestId}</code>
          <details>
            <summary>Параметры</summary>
            <pre>{JSON.stringify(pending.args, null, 2)}</pre>
          </details>
          <button disabled={working} onClick={submit}>
            {working ? "Передача…" : error ? "Повторить этот запрос" : "Подтвердить"}
          </button>
          <button disabled={working || !!error} onClick={() => setPending(null)}>
            Назад
          </button>
        </section>
      )}
      {scope &&
        ((pending && error) ||
          receipt?.status === "accepted" ||
          receipt?.status === "running" ||
          receipt?.status === "unknown") && (
          <button disabled={working} onClick={reconcile}>
            Проверить квитанцию
          </button>
        )}
      {error && <p role="alert">{error}</p>}
      {receipt && <ReceiptView receipt={receipt} />}
    </section>
  );
}
