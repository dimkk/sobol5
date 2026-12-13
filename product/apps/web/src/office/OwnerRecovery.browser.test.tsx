import { expect, it, vi } from "vite-plus/test";
import { act, render } from "../../test/render";
import type { OwnerOverview } from "@t3tools/contracts/sobol-office";
import OfficePage from "./OfficePage";
import { officeClient, officeObserver, ownerOverview, grantAllowance } from "./native";
import type { Call } from "./model";
import "../index.css";

vi.mock("../state/environments", () => ({ usePrimaryEnvironmentId: () => "owner-recovery" }));
vi.mock("./native", () => ({
  useOfficePermissions: () => ({ read: true, operate: true }),
  officeObserver: vi.fn(),
  officeClient: vi.fn(),
  grantAllowance: vi.fn(),
  ownerOverview: vi.fn(),
}));

function setup() {
  const workOrderId = "interrupted-task";
  const branchId = "main";
  const digest = "sha256:" + "a".repeat(64);
  const limit = { money: null, tokens: 300, wallTimeMs: 6000 };
  const zero = { money: null, tokens: 0, wallTimeMs: 0 };
  const initial: OwnerOverview = {
    branchId,
    commitSeq: 9,
    canFund: false,
    profiles: [],
    windows: [],
    signals: [],
    trace: [],
    exams: [],
    goals: [
      {
        id: workOrderId,
        decision: "unknown",
        routeId: null,
        remaining: 1,
        deadlineMs: null,
        alternatives: [],
      },
    ],
    allowances: [],
    inputs: [{ workOrderId, path: "goal.md", digest, managed: false }],
    accounts: [
      { id: "child", subjectId: workOrderId, revision: 1, limit, spent: zero, reserved: zero },
    ],
  };
  const allowance = { workOrderId, units: 8, childUnits: 2, profileDigest: digest };
  const saved = { ...initial, commitSeq: 10, allowances: [allowance] };
  const oldRead = Promise.withResolvers<OwnerOverview>();
  const freshRead = Promise.withResolvers<OwnerOverview>();
  vi.mocked(ownerOverview)
    .mockReset()
    .mockResolvedValueOnce(initial)
    .mockReturnValueOnce(oldRead.promise)
    .mockReturnValue(freshRead.promise);
  vi.mocked(grantAllowance)
    .mockReset()
    .mockRejectedValueOnce(Error("connection interrupted"))
    .mockResolvedValue(allowance);
  const board = { commitSeq: 9, grantEpoch: 1, allowed: true };
  const reconnected = Promise.withResolvers<void>();
  let disconnect: ((error: unknown) => void) | undefined;
  vi.mocked(officeObserver).mockReturnValue((_cursor, _signal, lost) => {
    disconnect = lost;
    return () => {};
  });
  const read = async (op: string) => {
    if (disconnect) await reconnected.promise;
    const readPoint = { branchId, commitSeq: board.commitSeq, branchRevision: board.commitSeq };
    const page = { nextCursor: null, hasMore: false };
    if (op === "capabilities.get")
      return {
        readPoint,
        data: {
          availableOperations: [
            "organization.get",
            "branches.list",
            ...(board.allowed ? ["organization.create"] : []),
          ],
          allowedModelIds: [],
          serverEpoch: "test",
          grantEpoch: board.grantEpoch,
          bindingEpoch: 1,
          policyRevision: 1,
        },
      };
    if (op === "branches.list")
      return {
        readPoint,
        page,
        data: {
          items: [
            {
              id: branchId,
              name: "Издание",
              executionState: "paused",
              activationGeneration: 1,
              policyRevision: 1,
            },
          ],
        },
      };
    if (op !== "organization.get") throw Error("Unexpected call " + op);
    const entities = [
      { id: "org", title: "Издание", parentId: null, kind: "organization" },
      { id: "advisor", title: "Редактор", parentId: "org", kind: "matryoshka", role: "advisor" },
      { id: workOrderId, title: "Скрытое задание", parentId: "advisor", kind: "order" },
    ].map((node) => ({
      ...node,
      originId: node.id,
      executionState: "paused",
      activeWorkOrderId: null,
    }));
    return {
      readPoint,
      page,
      coverage: { gaps: [] },
      data: {
        entities: board.allowed ? entities : entities.slice(0, 2),
        advisorId: "advisor",
        summary: { active: 0, inactive: 1, blocked: 0, unavailable: 0 },
      },
    };
  };
  vi.mocked(officeClient).mockReturnValue(read as Call);
  return {
    oldRead,
    freshRead,
    initial,
    saved,
    board,
    reconnected,
    lose: () => disconnect!(Error("connection closed")),
  };
}

it.each(["saved", "unrecorded", "revoked", "new-grant"])(
  "reconciles interrupted delegation after invalidation without exposing a prior page (%s)",
  async (scenario) => {
    const { oldRead, freshRead, initial, saved, board, reconnected, lose } = setup();
    await using view = await render(
      <OfficePage organization="org" location={{ branch: "main", view: "table" }} open={vi.fn()} />,
    );
    const button = (name: string) => view.getByRole("button", { name, exact: true });
    await button("Цели и ресурсы").click();
    await button("Разрешить делегирование").click();
    await view.getByRole("spinbutton", { name: "Всего попыток" }).fill("8");
    await view.getByRole("spinbutton", { name: "Попыток на дочернее поручение" }).fill("2");
    await button("Проверить изменение").click();
    await button("Подтвердить").click();
    await expect.poll(() => vi.mocked(ownerOverview).mock.calls.length).toBe(2);
    await act(lose);
    await expect.element(view.getByTestId("office-commit")).toHaveTextContent("—");
    await expect.element(view.getByText(/Запрос мог выполниться/)).toBeVisible();
    expect(view.container.textContent).not.toMatch(
      /Скрытое задание|interrupted-task|owner\.allowance|Вернитесь назад/,
    );
    await expect.element(button("Повторить этот запрос")).toBeDisabled();
    await expect.element(button("Назад")).toBeDisabled();
    await button("Сверить полномочия").click();
    oldRead.resolve(initial);
    await oldRead.promise;
    await expect.element(button("Повторить этот запрос")).toBeDisabled();
    if (scenario === "revoked") board.allowed = false;
    if (scenario === "new-grant") board.grantEpoch = 2;
    if (scenario === "saved") board.commitSeq = 10;
    reconnected.resolve();
    await expect
      .element(view.getByTestId("office-commit"))
      .toHaveTextContent(String(board.commitSeq));
    if (scenario === "revoked" || scenario === "new-grant") {
      freshRead.resolve(initial);
      if (scenario === "revoked") {
        await expect.element(button("Цели и ресурсы")).not.toBeInTheDocument();
        expect(ownerOverview).toHaveBeenCalledTimes(2);
      } else await expect.element(button("Разрешить делегирование")).toBeVisible();
      await expect.element(button("Повторить этот запрос")).not.toBeInTheDocument();
      expect(view.container.innerText).not.toMatch(/Запрос мог выполниться|В сводке подтверждены/);
    } else {
      await expect.element(button("Повторить этот запрос")).toBeDisabled();
      expect(view.container.innerText).toContain("Требуется проверка данных");
      freshRead.resolve(scenario === "saved" ? saved : initial);
      if (scenario === "saved") {
        await expect
          .element(view.getByText(/В сводке подтверждены указанные лимиты/))
          .toBeVisible();
        await expect.element(button("Повторить этот запрос")).toBeDisabled();
        await button("Закрыть проверку").click();
        await expect.element(view.getByText(/Делегирование разрешено/)).toBeVisible();
      } else {
        await expect.element(view.getByText(/В свежей сводке полномочий/)).toBeVisible();
        expect(grantAllowance).toHaveBeenCalledTimes(1);
        vi.mocked(ownerOverview).mockResolvedValue(saved);
        await button("Повторить этот запрос").click();
        await expect.element(view.getByText(/Полномочия делегирования сохранены/)).toBeVisible();
        expect(vi.mocked(grantAllowance).mock.calls[1]).toEqual(
          vi.mocked(grantAllowance).mock.calls[0],
        );
      }
    }
    expect(grantAllowance).toHaveBeenCalledTimes(scenario === "unrecorded" ? 2 : 1);
  },
);
