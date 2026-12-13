import type { Entity } from "./model";
import { label } from "./OwnerLabels";
import { shortRef, distinctTitles } from "./fields";

export function EntityTable({
  tableRows,
  level,
  selected,
  setSelected,
}: {
  tableRows: readonly Entity[];
  level: 1 | 2 | 3;
  selected: string | undefined;
  setSelected: (id: string) => void;
}) {
  const orders = distinctTitles(tableRows.filter((e) => e.kind === "order"));
  function context(row: Entity) {
    if (row.kind !== "criteria") return undefined;
    const parent = orders.get(row.parentId ?? "");
    return "Критерии · " + (parent ?? shortRef(row.id));
  }
  return (
    <div className="overflow-x-auto">
      <table>
        <thead className="whitespace-nowrap">
          <tr>
            <th scope="col">Сущность</th>
            <th scope="col">Роль</th>
            <th scope="col">Состояние</th>
          </tr>
        </thead>
        <tbody>
          {tableRows.map((e) => (
            <tr key={e.id} aria-selected={selected === e.id}>
              <td>
                {e.kind === "criteria" && <span className="block text-sm">{context(e)}</span>}
                <button
                  aria-label={e.kind === "criteria" ? e.title + " · " + context(e) : undefined}
                  onClick={() => setSelected(e.id)}
                >
                  {e.title}
                </button>
                <small className="so-identifier text-left" dir="rtl" title={e.id}>
                  {e.id}
                </small>
              </td>
              <td aria-label={label(e.role ?? e.kind)}>
                <details>
                  <summary className="so-state" aria-label={label(e.role ?? e.kind)}></summary>
                  <code>{e.role ?? e.kind}</code>
                </details>
              </td>
              <td aria-label={label(e.executionState)}>
                <details open={level === 3}>
                  <summary className="so-state" aria-label={label(e.executionState)}></summary>
                  <code>{e.executionState}</code>
                </details>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
