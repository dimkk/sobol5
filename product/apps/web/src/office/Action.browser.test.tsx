import { expect, it, vi } from "vite-plus/test";
import { render } from "../../test/render";
import { Action } from "./Action";
import { argsSchema, distinctTitles, Fields, type Value } from "./fields";
import { useState } from "react";
import type { Scope } from "./model";
const scope: Scope = { organizationId: "org", branchId: "main", rootId: null, extent: "subtree" };
it("confirms a scoped intent and retries exactly the same native payload after an unacknowledged call", async () => {
  const transport = vi.fn(async (_operation: string, _input: unknown) => {
    throw Error("Соединение прервано");
  });
  const receive = vi.fn();
  await using view = await render(
    <Action
      op="scope.pause"
      scope={scope}
      expected={{ branchRevision: 4, policyRevision: 1, activationGeneration: 0 }}
      call={transport}
      onReceipt={receive}
    />,
  );
  await view.getByRole("textbox", { name: "Причина" }).fill("Сверить исполнения");
  await view.getByRole("button", { name: "Проверить команду" }).click();
  expect(transport).not.toHaveBeenCalled();
  const staged = document.querySelector<HTMLElement>("section.so-confirm")!;
  expect(staged.innerText).toContain("Версия ветви 4");
  expect(staged.innerText).not.toContain("subtree");
  expect(staged.innerText).not.toContain("branchRevision");
  await view.getByText("Реквизиты команды").click();
  expect(staged.innerText).toContain("org / main / Вся организация / subtree");
  const expected = staged.innerText.split("\n").find((t) => t.startsWith("Ожидаемое состояние · "));
  expect(JSON.parse(expected!.replace(/^Ожидаемое состояние · /, ""))).toEqual({
    branchRevision: 4,
    policyRevision: 1,
    activationGeneration: 0,
  });
  await view.getByText("Реквизиты команды").click();
  expect(staged.innerText).not.toContain("branchRevision");
  expect(staged.querySelector("details[open]")).toBeNull();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  await expect.element(view.getByRole("alert")).toHaveTextContent("Соединение прервано");
  await view.getByRole("button", { name: "Повторить этот запрос" }).click();
  expect(transport).toHaveBeenCalledTimes(2);
  expect(transport.mock.calls[1]).toEqual(transport.mock.calls[0]);
  expect(transport).toHaveBeenCalledWith("scope.pause", {
    requestId: expect.stringMatching(/^[a-f0-9-]{36}$/),
    scope,
    expected: { branchRevision: 4, policyRevision: 1, activationGeneration: 0 },
    args: { reason: "Сверить исполнения" },
  });
  expect(receive).not.toHaveBeenCalled();
  await expect.element(view.getByRole("status", { name: "Квитанция" })).not.toBeInTheDocument();
});

it("shows Russian resource grouping while preserving the original values", async () => {
  const { schema, defs } = argsSchema("resources.get");
  const receive = vi.fn();
  function Controls() {
    const [value, setValue] = useState<Value>({});
    return (
      <Fields
        name="args"
        schema={schema}
        defs={defs}
        value={value}
        change={(v) => {
          setValue(v);
          receive(v);
        }}
      />
    );
  }
  await using view = await render(<Controls />);
  const toggle = view.getByRole("checkbox", { name: "Сгруппировать результаты" });
  await toggle.click();
  const selector = view.getByRole("combobox", { name: "Группировать по" });
  await selector.selectOptions(view.getByRole("option", { name: "Поручению" }));
  expect(selector.element().textContent).toContain("Поручению");
  expect(receive).toHaveBeenLastCalledWith({ groupBy: "workOrder" });
  await toggle.click();
  expect(receive).toHaveBeenLastCalledWith({});
});

it("distinguishes same-titled tasks by stable identifiers", () => {
  const rows = [
    { id: "first-dossier", title: "Сверка" },
    { id: "second-dossier", title: "Сверка" },
    { id: "unique", title: "Редакция" },
  ];
  const titles = distinctTitles(rows);
  expect(titles.get("unique")).toBe("Редакция");
  expect(titles.get("first-dossier")).toBe("Сверка · …st-dossier");
  expect(titles.get("second-dossier")).toBe("Сверка · …nd-dossier");
  expect(distinctTitles([...rows].reverse())).toEqual(titles);
});
