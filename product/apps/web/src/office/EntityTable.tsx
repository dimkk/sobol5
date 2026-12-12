import type { Entity } from "./model";
import { label } from "./OwnerLabels";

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
  return (
    <div className="overflow-x-auto">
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
            <tr key={e.id} aria-selected={selected === e.id}>
              <td>
                <button onClick={() => setSelected(e.id)}>{e.title}</button>
                <small className="so-identifier" title={e.id}>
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
