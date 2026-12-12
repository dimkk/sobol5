import { Input } from "../components/ui/input";
import type { Entity } from "./model";
import type { Value } from "./fields";
import { OfficeChoice } from "./OfficeChoice";
import { indexOffice } from "./organization";

export function HouseFields({
  entities,
  value,
  change,
}: {
  entities: readonly Entity[];
  value: Value;
  change: (value: Value) => void;
}) {
  const { path } = indexOffice(entities);
  const option = (e: Entity) => ({
    value: e.id,
    label: path(e)
      .map((x) => x.title)
      .join(" / "),
  });
  const fields = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  const name = String(fields.name ?? "");
  const parentId = String(fields.parentId ?? "");
  const guardianId = String(fields.guardianId ?? "");
  const draft = { action: "create_module", name, parentId, guardianId };
  return (
    <div className="mb-4 grid max-w-2xl gap-3">
      <h3>Создать продуктовый дом</h3>
      <p>
        Выберите место в дереве и хранителя. Дом получит собственный состав и отдельные поручения.
        Существующие матрёшки останутся на своих местах.
      </p>
      <label>
        Название дома
        <Input required value={name} onChange={(e) => change({ ...draft, name: e.target.value })} />
      </label>
      <OfficeChoice
        name="Родитель"
        value={parentId}
        onChange={(parentId) => change({ ...draft, parentId })}
        options={[
          { value: "", label: "Выберите место в дереве" },
          ...entities
            .filter((e) => e.kind === "organization" || e.kind === "matryoshka")
            .map(option),
        ]}
      />
      <OfficeChoice
        name="Хранитель дома"
        value={guardianId}
        onChange={(guardianId) => change({ ...draft, guardianId })}
        options={[
          { value: "", label: "Выберите матрёшку" },
          ...entities.filter((e) => e.kind === "matryoshka").map(option),
        ]}
      />
    </div>
  );
}
