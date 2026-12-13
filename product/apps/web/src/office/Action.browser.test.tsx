import "../index.css";
import "./office.css";
import { expect, it, vi } from "vite-plus/test";
import { render } from "../../test/render";
import { Action, ReceiptView } from "./Action";
import { argsSchema, distinctTitles, Fields, type Value } from "./fields";
import { useState } from "react";
import type { Scope, Receipt } from "./model";
const scope: Scope = { organizationId: "org", branchId: "main", rootId: null, extent: "subtree" };
it("checks the destination from the publication receipt without a second transfer", async () => {
  const digest = "sha256:" + "d".repeat(64);
  const ref = {
    kind: "publication",
    scope,
    id: "new-publication",
    digest,
    commitSeq: 54,
    branchRevision: 23,
  };
  const receipt = {
    status: "succeeded",
    audit: { operation: "result.transfer", channel: "office" },
    requestId: "transfer",
    commitSeq: 54,
    resultRef: ref,
  } as Receipt;
  const readPoint = { branchId: scope.branchId, commitSeq: 54, branchRevision: 23 };
  const artifact = {
    id: ref.id,
    digest,
    availability: "available",
    sizeBytes: 120,
    producerWorkOrderId: "source-order",
    acceptanceIds: [],
  };
  const request = vi.fn().mockResolvedValue({ readPoint, data: { artifact } });
  const wrong = [
    { readPoint: { ...readPoint, commitSeq: 55 } },
    { readPoint: { ...readPoint, branchId: "other" } },
    { readPoint: { ...readPoint, branchRevision: 24 } },
    ...[
      { digest: "other" },
      { id: "other" },
      { acceptanceIds: ["old-acceptance"] },
      { availability: "unavailable" },
      { producerWorkOrderId: null },
    ].map((v) => ({ data: { artifact: { ...artifact, ...v } } })),
  ];
  for (const change of wrong)
    request.mockResolvedValueOnce({ readPoint, data: { artifact }, ...change });
  await using view = await render(<ReceiptView receipt={receipt} call={request} />);
  const button = view.getByRole("button", { name: "Проверить результат в ветви назначения" });
  expect(request).not.toHaveBeenCalled();
  for (const _case of wrong) {
    await button.click();
    await expect
      .element(view.getByRole("alert"))
      .toHaveTextContent(
        "Сведения в ветви назначения расходятся с квитанцией. Проверьте срез и версию результата.",
      );
    expect(document.body.innerText).not.toContain("Версия подтверждена");
  }
  await button.click();
  await expect.element(view.getByText(/Версия подтверждена на срезе 54/)).toBeVisible();
  await view.getByText("Происхождение и версия результата").click();
  await expect.element(view.getByText(/Исходное поручение · source-order/)).toBeVisible();
  expect(request).toHaveBeenCalledTimes(wrong.length + 1);
  for (const args of request.mock.calls)
    expect(args).toEqual([
      "artifact.get",
      {
        scope,
        readPoint: { mode: "at", branchId: "main", commitSeq: 54 },
        args: { artifactRef: { id: ref.id, digest } },
      },
    ]);
});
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

it("wraps action and verification in T3 plan fields without losing IDs or schema limits", async () => {
  const { schema, defs } = argsSchema("plan.set");
  const original = {
    workOrderId: "order",
    basedOnPlanVersion: null,
    steps: [{ id: "step-1", text: "", verify: "" }],
  };
  const receive = vi.fn();
  function Plan() {
    const [value, setValue] = useState<Value>(original);
    return (
      <div className="sobol-office" style={{ width: 390 }}>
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
      </div>
    );
  }
  await using ui = await render(<Plan />);
  const text = "Сверить весь перечень включая два длинных заголовка в тексте и оглавлении.";
  const verify =
    "Сначала подтвердить совпадение номеров страниц.\nЗатем сверить порядок заголовков.";
  for (const [name, value] of [
    ["Действие", text],
    ["Проверка", verify],
  ] as const) {
    const field = ui.getByRole("textbox", { name, exact: true });
    const el = field.element() as HTMLTextAreaElement;
    expect(el.tagName).toBe("TEXTAREA");
    expect(el.required).toBe(true);
    expect(el.maxLength).toBe(350);
    await field.fill(value);
    expect(el.value).toBe(value);
    expect(el.scrollWidth).toBeLessThanOrEqual(el.clientWidth + 1);
    expect(el.closest("label")!.getBoundingClientRect().width).toBeGreaterThan(200);
  }
  expect(receive).toHaveBeenLastCalledWith({
    ...original,
    steps: [{ id: "step-1", text, verify }],
  });
  expect(ui.container.querySelector<HTMLInputElement>('input[placeholder*="step-1"]')?.value).toBe(
    "step-1",
  );
});
