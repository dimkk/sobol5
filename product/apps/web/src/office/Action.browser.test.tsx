import { expect, it, vi } from "vite-plus/test";
import { render } from "../../test/render";
import { Action } from "./Action";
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
  const staged=document.querySelector<HTMLElement>("section.so-confirm")!;
  const expected=staged.innerText.split("\n").find(t=>t.startsWith("Ожидаемое состояние · "));
  expect(JSON.parse(expected!.replace(/^Ожидаемое состояние · /,""))).toEqual({branchRevision:4,policyRevision:1,activationGeneration:0});
  expect(staged.querySelector("details")?.open).toBe(false);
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
