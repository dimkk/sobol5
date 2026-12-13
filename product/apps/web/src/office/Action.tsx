import { uuidV4Unsafe } from "effect/crypto/SecureRandom";
import { useMemo, useRef, useState } from "react";
import {
  parseSobolInput,
  type SobolOperation,
  type SobolInput,
  type OwnerDirectory,
} from "@t3tools/contracts/sobol-office";
import { Button } from "../components/ui/button";
import { operationLabels, label, consequences, receiptError } from "./OwnerLabels";
import { Fields, argsSchema, initial, pretty, shortRef, type Value } from "./fields";
import { OrganizationFields, type OrganizationDraft, usesPreset } from "./OrganizationFields";
import { HouseFields } from "./HouseFields";
import { checked, type Entity, type Call, type Scope, type Expected, type Receipt } from "./model";
function PublicationCheck({ receipt, call }: { receipt: Receipt; call: Call }) {
  const [busy, setBusy] = useState(false);
  const [verified, setVerified] = useState<{ bytes: number; producer: string } | null>(null);
  const [failure, setFailure] = useState("");
  const ref = receipt.resultRef;
  if (
    receipt.audit.operation !== "result.transfer" ||
    receipt.status !== "succeeded" ||
    ref?.kind !== "publication" ||
    !ref.digest ||
    ref.commitSeq !== receipt.commitSeq
  )
    return null;
  const { scope, id, digest, commitSeq, branchRevision } = ref;
  async function readTarget() {
    if (busy || !digest) return;
    setBusy(true);
    setFailure("");
    setVerified(null);
    try {
      const result = checked(
        await call("artifact.get", {
          scope,
          readPoint: { mode: "at", branchId: scope.branchId, commitSeq },
          args: { artifactRef: { id, digest } },
        }),
      );
      const item = result.data.artifact;
      if (
        result.readPoint.branchId !== scope.branchId ||
        result.readPoint.commitSeq !== commitSeq ||
        result.readPoint.branchRevision !== branchRevision ||
        item.id !== id ||
        item.digest !== digest ||
        item.availability !== "available" ||
        !item.producerWorkOrderId ||
        item.acceptanceIds.length !== 0
      ) {
        setFailure(
          "Сведения в ветви назначения расходятся с квитанцией. Проверьте срез и версию результата.",
        );
        return;
      }
      setVerified({ bytes: item.sizeBytes, producer: item.producerWorkOrderId });
    } catch {
      setFailure(
        "Не удалось прочитать версию в ветви назначения. Проверьте право чтения и повторите проверку.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="mt-3 space-y-2 wrap-anywhere">
      <Button type="button" variant="outline" disabled={busy} onClick={() => void readTarget()}>
        {busy ? "Сверяем версию…" : "Проверить результат в ветви назначения"}
      </Button>
      {failure && <p role="alert">{failure}</p>}
      {verified && (
        <>
          <p>
            Версия подтверждена на срезе {commitSeq}. Размер в байтах —{" "}
            {verified.bytes.toLocaleString("ru-RU")}.
          </p>
          <p>
            Решение о приёмке осталось в исходной ветви. Здесь результат требует отдельной проверки.
          </p>
          <details>
            <summary>Происхождение и версия результата</summary>
            <p>Исходное поручение · {verified.producer}</p>
            <p>Ветвь назначения · {scope.branchId}</p>
            <p>Отпечаток результата · {digest}</p>
          </details>
        </>
      )}
    </div>
  );
}
export function ReceiptView({ receipt: r, call }: { receipt: Receipt; call?: Call }) {
  return (
    <section role="status" aria-label="Квитанция" className="so-receipt">
      <h3 aria-label={"Квитанция · " + r.status} aria-description={label(r.status)}>
        Квитанция · {label(r.status)}
      </h3>
      {r.audit.operation && <p>{operationLabels[r.audit.operation]}</p>}
      <details open>
        <summary>Реквизиты операции · срез {r.commitSeq}</summary>
        <dl>
          <dt>Статус</dt>
          <dd>{label(r.status)}</dd>
          <dt>Операция</dt>
          <dd>{r.operationId}</dd>
          <dt>Запрос</dt>
          <dd>{r.requestId}</dd>
          <dt>Фиксация</dt>
          <dd>{r.commitSeq}</dd>
          {r.phase && (
            <>
              <dt>Фаза</dt>
              <dd>{label(r.phase)}</dd>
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
      </details>
      {r.audit.operation === "checkpoint.create" && r.error?.code === "CHECKPOINT_INCOMPLETE" ? (
        <>
          <p>
            Контрольная точка не создана. Для продолжения работы не хватает проверенных данных о
            состоянии этого среза. Текущие файлы и сессии не заменяют исторические.
          </p>
          <p>
            Проверьте список «Сохранённая точка» в разделе «Ветви». Если нужна текущая версия,
            откройте Live и проверьте номер среза перед созданием новой точки.
          </p>
          <details>
            <summary>Причина отказа · {r.error.code}</summary>
            <p>{r.error.detail}</p>
          </details>
        </>
      ) : (
        r.error && (
          <p>
            {r.error.code} · {receiptError(r.audit.operation, r.error)}
          </p>
        )
      )}
      {call && <PublicationCheck key={r.requestId} receipt={r} call={call} />}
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
  transfer,
  forkCut,
  locked,
  houseMembers,
  setup,
  receiptInParent = false,
  preparedArgsOnly = false,
  onReceipt,
}: {
  op: SobolOperation;
  scope: Scope | null;
  expected: Expected | { policyRevision: number };
  call: Call;
  defaults?: Record<string, Value> | undefined;
  forkCut?: number;
  transfer?: { from: string; to: string; title: string; file: string };
  locked?: Record<string, Value> | undefined;
  houseMembers?: readonly Entity[] | undefined;
  setup?: OwnerDirectory;
  preparedArgsOnly?: boolean;
  receiptInParent?: boolean;
  onReceipt: (r: Receipt) => void;
}) {
  const { schema, defs } = useMemo(() => argsSchema(op), [op]);
  const [value, setValue] = useState<Value>(() => ({
    ...(houseMembers ? {} : (initial(schema, defs) as Record<string, Value>)),
    ...(setup?.advisorDefinitionRef
      ? { advisorDefinitionRef: { ...setup.advisorDefinitionRef } }
      : {}),
    ...defaults,
  }));
  const [policy, setPolicy] = useState(String(expected.policyRevision));
  const [pending, setPending] = useState<Extract<
    SobolInput<SobolOperation>,
    { requestId: string }
  > | null>(null);
  const [working, setWorking] = useState(false),
    [error, setError] = useState(""),
    [receipt, setReceipt] = useState<Receipt | null>(null);
  const sending = useRef(false);
  const [submittedTitle, setSubmittedTitle] = useState("");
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
      if (houseMembers) {
        const { name, parentId, guardianId } = value as Record<string, Value>;
        if (
          op !== "structure.change" ||
          typeof name !== "string" ||
          !name.trim() ||
          !houseMembers.some(
            (e) => e.id === parentId && (e.kind === "organization" || e.kind === "matryoshka"),
          ) ||
          !houseMembers.some((e) => e.id === guardianId && e.kind === "matryoshka")
        )
          throw Error("Укажите название дома, родителя и хранителя в текущей области.");
      }
      if (setup && op === "organization.create" && !(value as OrganizationDraft).name.trim())
        throw Error("Укажите название организации.");
      const parsed = parseSobolInput(op, {
        ...(scope && { scope }),
        args: { ...(value as Record<string, Value>), ...locked },
        expected:
          setup && op === "organization.create" ? { policyRevision: Number(policy) } : expected,
        requestId: uuidV4Unsafe(),
      });
      if (!("requestId" in parsed)) throw Error("Требуется операция записи");
      const args = parsed.args as Record<string, unknown>;
      const title = args.name ?? args.title ?? args.label ?? args.reason;
      setSubmittedTitle(typeof title === "string" ? title : "");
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
      {!pending && !(op === "organization.create" && receipt?.status === "succeeded") && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            prepare();
          }}
        >
          <fieldset disabled={!!pending}>
            {locked && (
              <details>
                <summary>Зафиксированные параметры</summary>
                <dl>
                  {Object.entries(locked).map(([name, v]) => (
                    <div key={name}>
                      <dt>{pretty(name)}</dt>
                      <dd>{typeof v === "object" ? JSON.stringify(v) : String(v)}</dd>
                    </div>
                  ))}
                </dl>
              </details>
            )}
            {setup && op === "organization.create" ? (
              <OrganizationFields
                setup={setup}
                draft={value as OrganizationDraft}
                change={setValue}
                policy={policy}
                setPolicy={setPolicy}
              />
            ) : houseMembers ? (
              <HouseFields entities={houseMembers} value={value} change={setValue} />
            ) : (
              !preparedArgsOnly && (
                <Fields
                  name="args"
                  schema={editSchema}
                  defs={defs}
                  value={value}
                  change={setValue}
                />
              )
            )}
            <Button type="submit">Проверить команду</Button>
          </fieldset>
        </form>
      )}
      {pending && (
        <section className="so-confirm">
          <h3 aria-label={op}>
            {operationLabels[op]}
            {submittedTitle && " · «" + submittedTitle + "»"}
          </h3>
          {consequences[op] && <p>{consequences[op]}</p>}
          {op === "branch.fork" && forkCut !== undefined && (
            <p>Исходный срез — {forkCut}. Новая ветвь начнёт работу на паузе.</p>
          )}
          {op === "plan.set" && "steps" in pending.args && (
            <ol className="list-decimal space-y-2 pl-5 wrap-anywhere">
              {pending.args.steps.map((step) => (
                <li key={step.id}>
                  <p>{step.text}</p>
                  <p className="text-muted-foreground">Проверка — {step.verify}</p>
                </li>
              ))}
            </ol>
          )}
          {setup && "advisorDefinitionRef" in pending.args && (
            <p>
              {usesPreset(pending.args.advisorDefinitionRef, setup)
                ? "Советник из этой установки."
                : "Советник из указанного вами определения."}{" "}
              {pending.expected.policyRevision === setup.policyRevision
                ? "Текущая политика."
                : "Указанная вами ревизия политики — " + pending.expected.policyRevision + "."}
            </p>
          )}
          {transfer &&
            pending.args &&
            "artifactRef" in pending.args &&
            "acceptanceRef" in pending.args &&
            "targetParentId" in pending.args &&
            "source" in pending.args && (
              <>
                <p>
                  Поручение «{transfer.title}» · {transfer.file} · версия{" "}
                  {pending.args.artifactRef.digest.slice(7, 19)}
                </p>
                <p>
                  Из «{transfer.from}» (срез {pending.args.source.readPoint.commitSeq}) в «
                  {transfer.to}».
                </p>
                <p>
                  Решение о приёмке {shortRef(pending.args.acceptanceRef.id)} ·{" "}
                  {pending.args.targetParentId
                    ? "Получатель " + shortRef(pending.args.targetParentId)
                    : "Вся организация"}
                </p>
              </>
            )}
          <p>
            {scope
              ? [
                  scope.rootId ? "Объект " + shortRef(scope.rootId) : "Вся организация",
                  scope.extent === "subtree" ? "с дочерними домами" : "только выбранный объект",
                  "ветвь " + shortRef(scope.branchId),
                ].join(" · ")
              : "Создание организации"}
          </p>
          <p className="text-sm text-muted-foreground">
            {"branchRevision" in pending.expected &&
              "Версия ветви " + pending.expected.branchRevision + " · "}
            Ревизия политики {pending.expected.policyRevision}
          </p>
          <details>
            <summary>Реквизиты команды</summary>
            <p className="wrap-anywhere">
              {scope
                ? [
                    scope.organizationId,
                    scope.branchId,
                    scope.rootId ?? "Вся организация",
                    scope.extent,
                  ].join(" / ")
                : "Новая организация"}
            </p>
            <p className="text-xs wrap-anywhere text-muted-foreground">
              Ожидаемое состояние · {JSON.stringify(pending.expected)}
            </p>
          </details>
          <details>
            <summary>Параметры</summary>
            <small>Код операции · {op}</small>
            <code>{pending.requestId}</code>
            <pre>{JSON.stringify(pending.args, null, 2)}</pre>
          </details>
          <Button disabled={working} onClick={submit}>
            {working ? "Передача…" : error ? "Повторить этот запрос" : "Подтвердить"}
          </Button>
          <Button variant="ghost" disabled={working || !!error} onClick={() => setPending(null)}>
            Назад
          </Button>
        </section>
      )}
      {scope &&
        ((pending && error) ||
          receipt?.status === "accepted" ||
          receipt?.status === "running" ||
          receipt?.status === "unknown") && (
          <Button variant="outline" disabled={working} onClick={reconcile}>
            Проверить квитанцию
          </Button>
        )}
      {error && <p role="alert">{error}</p>}
      {receipt && op === "organization.create" && receipt.status === "succeeded" && (
        <p className="my-3 font-medium">Организация «{submittedTitle}» создана на паузе.</p>
      )}
      {receipt && !receiptInParent && (
        <ReceiptView key={receipt.requestId} receipt={receipt} call={call} />
      )}
    </section>
  );
}
