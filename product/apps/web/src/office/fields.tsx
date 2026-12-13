import { useId } from "react";
import { Textarea } from "../components/ui/textarea";
import { sobolOperation, sobolTools, type SobolOperation } from "@t3tools/contracts/sobol-office";
export type Value = string | number | boolean | null | Value[] | { [name: string]: Value };
type Schema = {
  $ref?: string;
  type?: string;
  properties?: Record<string, Schema>;
  required?: readonly string[];
  enum?: readonly Value[];
  const?: Value;
  default?: Value;
  items?: Schema;
  anyOf?: readonly Schema[];
  oneOf?: readonly Schema[];
  minItems?: number;
  maxItems?: number;
  minLength?: number;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
};
type Defs = Record<string, Schema>;
export function argsSchema(op: SobolOperation) {
  const name = sobolOperation(op)?.mcpName,
    tool = sobolTools.find((t) => t.name === name);
  if (!tool) throw Error("Операция отсутствует в каталоге");
  const schema = tool.inputSchema as unknown as Schema & { $defs?: Defs };
  return {
    schema: schema.properties!.args!,
    defs: schema.$defs ?? {},
    paged: !!schema.properties?.page,
  };
}
const resolve = (s: Schema, defs: Defs): Schema => (s.$ref ? defs[s.$ref.split("/").pop()!]! : s);
const variants = (s: Schema) =>
  [s.oneOf, s.anyOf].find((group) =>
    group?.every((v) => v.type || v.$ref || v.const !== undefined || v.enum),
  ) ?? [];
export function initial(schema: Schema, defs: Defs): Value {
  const s = resolve(schema, defs);
  if (s.const !== undefined) return s.const;
  if (s.default !== undefined) return s.default;
  if (s.enum) return s.enum[0]!;
  if (variants(s).length)
    return initial(variants(s).find((v) => v.type === "null") ?? variants(s)[0]!, defs);
  if (s.type === "object")
    return Object.fromEntries((s.required ?? []).map((k) => [k, initial(s.properties![k]!, defs)]));
  if (s.type === "array")
    return Array.from({ length: s.minItems ?? 0 }, () => initial(s.items!, defs));
  if (s.type === "integer" || s.type === "number") return s.minimum ?? 0;
  if (s.type === "boolean") return false;
  if (s.type === "null") return null;
  return "";
}
const labels: Record<string, string> = {
  args: "Параметры",
  name: "Название",
  title: "Заголовок",
  label: "Метка контрольной точки",
  description: "Описание",
  reason: "Причина",
  initialState: "Начальное состояние",
  advisorDefinitionRef: "Определение советника",
  id: "Идентификатор",
  digest: "SHA-256",
  revision: "Ревизия",
  kind: "Тип",
  ref: "Ссылка",
  workOrderId: "Поручение",
  producerWorkOrderId: "Поручение автора",
  assigneeId: "Исполнитель",
  parentWorkOrderId: "Родительское поручение",
  priority: "Приоритет",
  criteria: "Критерии приёмки",
  draft: "Проект критериев",
  items: "Критерии",
  verification: "Проверка",
  instruction: "Инструкция",
  required: "Обязательно",
  newParentId: "Новый родитель",
  closureRequired: "Требуется полная копия",
  continuation: "Продолжение",
  checkpointRef: "Контрольная точка",
  fromReadPoint: "Исторический срез",
  targetBranchId: "Целевая ветвь",
  modelId: "Модель",
  steps: "Шаги плана",
  text: "Действие",
  verify: "Проверка",
  scope: "Область",
  rootId: "Корень",
  extent: "Охват",
  branchId: "Ветвь",
  organizationId: "Организация",
  commitSeq: "Номер фиксации",
  mode: "Режим",
  rationale: "Обоснование",
  evidenceRefs: "Подтверждения",
  strategyRef: "Версия инструкции или навыка",
  sourceBudgetId: "Бюджет источника",
  sourceBudgetRevision: "Ревизия бюджета",
  amount: "Выделить",
  money: "Деньги",
  tokens: "Токены",
  wallTimeMs: "Время, мс",
  currency: "Валюта",
  minorUnits: "Сумма в минимальных единицах",
  bounds: "Пределы делегирования",
  evidenceRef: "Подтверждение",
  criteriaRef: "Версия критериев",
  artifactRef: "Версия результата",
  acceptanceRef: "Решение о приёмке",
  source: "Источник результата",
  targetParentId: "Куда поместить результат",
  groupBy: "Группировать по",
};
export const shortRef = (id: string) => (id.length > 12 ? "…" + id.slice(-10) : id);
export function distinctTitles(rows: readonly { id: string; title: string }[]) {
  const counts = new Map<string, number>();
  for (const { title } of rows) counts.set(title, (counts.get(title) ?? 0) + 1);
  return new Map(
    rows.map(({ id, title }) => [
      id,
      counts.get(title) === 1 ? title : title + " · " + shortRef(id),
    ]),
  );
}
const grouping: Record<string, string> = {
  organization: "Организации",
  module: "Дому",
  matryoshka: "Матрёшке",
  workOrder: "Поручению",
};
export const pretty = (s: string) => labels[s] ?? s;
function matches(s: Schema, v: Value, defs: Defs): boolean {
  const r = resolve(s, defs);
  if (r.const !== undefined) return Object.is(v, r.const);
  if (r.enum) return r.enum.includes(v);
  if (r.type === "null") return v === null;
  if (r.type === "array") return Array.isArray(v);
  if (r.type === "object") {
    if (v === null || typeof v !== "object" || Array.isArray(v)) return false;
    return (r.required ?? []).every(
      (k) =>
        Object.hasOwn(v, k) &&
        (r.properties?.[k]?.const === undefined || r.properties[k]!.const === v[k]),
    );
  }
  return typeof v === (r.type === "integer" ? "number" : r.type);
}
export function Fields({
  name,
  schema,
  defs,
  value,
  change,
}: {
  name: string;
  schema: Schema;
  defs: Defs;
  value: Value;
  change: (v: Value) => void;
}) {
  const id = useId(),
    s = resolve(schema, defs),
    options = variants(s);
  if (options.length) {
    const index = Math.max(
      0,
      options.findIndex((v) => matches(v, value, defs)),
    );
    return (
      <fieldset>
        <legend>{pretty(name)}</legend>
        <label htmlFor={id}>Вариант</label>
        <select
          id={id}
          value={index}
          onChange={(e) => change(initial(options[Number(e.target.value)]!, defs))}
        >
          {options.map((v, i) => {
            const t = resolve(v, defs);
            return (
              <option key={i} value={i}>
                {String(
                  Object.values(t.properties ?? {}).find((p) => p.const !== undefined)?.const ??
                    (name === "targetParentId"
                      ? t.type === "null"
                        ? "Вся организация"
                        : "Указать получателя"
                      : (v.$ref?.split("/").pop() ?? (t.type === "null" ? "Не задано" : t.type))),
                )}
              </option>
            );
          })}
        </select>
        {resolve(options[index]!, defs).type !== "null" && (
          <Fields name={name} schema={options[index]!} defs={defs} value={value} change={change} />
        )}
      </fieldset>
    );
  }
  if (s.type === "object") {
    const obj = value && typeof value === "object" && !Array.isArray(value) ? value : {};
    return (
      <fieldset>
        <legend>{pretty(name)}</legend>
        {Object.entries(s.properties ?? {}).map(([k, p]) => {
          const present = Object.hasOwn(obj, k);
          if (present && schema.$ref === "#/$defs/PlanStep" && (k === "text" || k === "verify")) {
            return (
              <label key={k}>
                {pretty(k)}
                <Textarea
                  className="w-full min-w-0"
                  rows={2}
                  required={!!p.minLength}
                  minLength={p.minLength}
                  maxLength={p.maxLength}
                  value={String(obj[k] ?? "")}
                  onChange={(event) => change({ ...obj, [k]: event.target.value })}
                />
              </label>
            );
          }
          return (
            <div key={k}>
              {!s.required?.includes(k) && (
                <label>
                  <input
                    type="checkbox"
                    checked={present}
                    onChange={(e) => {
                      const next = { ...obj };
                      if (e.target.checked) next[k] = initial(p, defs);
                      else delete next[k];
                      change(next);
                    }}
                  />{" "}
                  {k === "groupBy" ? "Сгруппировать результаты" : "Указать " + pretty(k)}
                </label>
              )}
              {present && (
                <Fields
                  name={k}
                  schema={p}
                  defs={defs}
                  value={obj[k]!}
                  change={(v) => change({ ...obj, [k]: v })}
                />
              )}
            </div>
          );
        })}
      </fieldset>
    );
  }
  if (s.type === "array") {
    const items = Array.isArray(value) ? value : [];
    return (
      <fieldset>
        <legend>{pretty(name)}</legend>
        {items.map((v, i) => (
          <div key={i}>
            <Fields
              name={String(i + 1)}
              schema={s.items!}
              defs={defs}
              value={v}
              change={(next) => change(items.map((p, j) => (j === i ? next : p)))}
            />
            <button
              type="button"
              disabled={items.length <= (s.minItems ?? 0)}
              onClick={() => change(items.filter((_, j) => j !== i))}
            >
              Удалить строку {i + 1}
            </button>
          </div>
        ))}
        <button
          type="button"
          disabled={items.length >= (s.maxItems ?? 100)}
          onClick={() => {
            if (name !== "steps") return change([...items, initial(s.items!, defs)]);
            const used = new Set(
              items.map((item) =>
                item && typeof item === "object" && !Array.isArray(item) ? item.id : null,
              ),
            );
            let next = items.length + 1;
            while (used.has("step-" + next)) next++;
            change([...items, { id: "step-" + next, text: "", verify: "" }]);
          }}
        >
          Добавить строку
        </button>
      </fieldset>
    );
  }
  if (s.const !== undefined)
    return (
      <p
        className={s.const === "paused" ? "so-state" : undefined}
        aria-label={s.const === "paused" ? pretty(name) + " · На паузе" : undefined}
      >
        {pretty(name)} · {String(s.const)}
      </p>
    );
  if (s.enum)
    return (
      <label>
        {pretty(name)}
        <select value={String(value)} onChange={(e) => change(e.target.value)}>
          {s.enum.map((v) => (
            <option key={String(v)} value={String(v)}>
              {name === "groupBy" ? (grouping[String(v)] ?? String(v)) : String(v)}
            </option>
          ))}
        </select>
      </label>
    );
  if (s.type === "boolean")
    return (
      <label>
        <input
          type="checkbox"
          checked={value === true}
          onChange={(e) => change(e.target.checked)}
        />{" "}
        {pretty(name)}
      </label>
    );
  if (s.type === "integer" || s.type === "number")
    return (
      <label>
        {pretty(name)}
        <input
          type="number"
          required
          min={s.minimum}
          max={s.maximum}
          value={String(value)}
          onChange={(e) => change(e.target.value === "" ? "" : Number(e.target.value))}
        />
      </label>
    );
  return (
    <label>
      {pretty(name)}
      <input
        aria-label={name === "label" ? name : undefined}
        aria-description={name === "label" ? pretty(name) : undefined}
        placeholder={
          name === "label"
            ? "Название контрольной точки"
            : name === "id"
              ? "Латиница или цифры, например step-1"
              : undefined
        }
        required={!!s.minLength}
        minLength={s.minLength}
        maxLength={s.maxLength}
        value={String(value ?? "")}
        onChange={(e) => change(e.target.value)}
      />
    </label>
  );
}
