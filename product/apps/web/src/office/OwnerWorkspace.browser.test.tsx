import { EnvironmentId } from "@t3tools/contracts";
import type { OwnerOverview } from "@t3tools/contracts/sobol-office";
import { expect, it, vi } from "vite-plus/test";
import { page as browser } from "vite-plus/test/browser";
import { render } from "../../test/render";
import { Action } from "./Action";
import { Entrance } from "./Directory";
import { OwnerWorkspace } from "./OwnerWorkspace";
import { WorkOrders } from "./WorkOrders";
import { EntityTable } from "./EntityTable";
import { organizationLevel } from "./organization";
import { WorkspacePageContainer } from "../components/WorkspacePageContainer";
import "../index.css";
import "./office.css";
import {
  ownerDirectory,
  ownerOverview,
  grantAllowance,
  stageGoal,
  createTimedGoal,
  setOwnerProfile,
  fundOrganization,
} from "./native";
import { registerOfficeProject } from "./native";
import type { Page } from "./read";

vi.mock("./native", () => ({
  ownerDirectory: vi.fn(),
  registerOfficeProject: vi.fn(),
  grantAllowance: vi.fn(),
  stageGoal: vi.fn(),
  createTimedGoal: vi.fn(),
  ownerOverview: vi.fn(),
  setOwnerProfile: vi.fn(),
  fundOrganization: vi.fn(),
}));

function setup() {
  const branchId = "main",
    organizationId = "office";
  const expected = { branchRevision: 4, activationGeneration: 1, policyRevision: 9 };
  const page: Page = {
    snapshot: {
      readPoint: { branchId, commitSeq: 13, branchRevision: 4 },
      data: {
        organizationId,
        advisorId: "advisor",
        entities: [
          {
            id: "advisor",
            originId: "advisor",
            parentId: null,
            kind: "matryoshka",
            role: "advisor",
            title: "Советник",
            executionState: "paused",
            stateEvidenceRef: null,
            modelId: null,
            runtimeId: null,
            nativeSessionId: null,
            activeWorkOrderId: null,
          },
        ],
        summary: { active: 0, blocked: 0, inactive: 1, unavailable: 0 },
      },
      page: { returned: 1, hasMore: false, nextCursor: null },
      coverage: {
        stateCoverage: "complete",
        nativeCoverage: "unavailable",
        gaps: [],
        history: {
          available: true,
          firstCommitSeq: 1,
          lastCommitSeq: 13,
          timeMapping: "complete",
          ordinalOnlyThroughCommitSeq: null,
        },
      },
    },
    capabilities: {
      schemaVersion: "sobol.office-mcp.v1",
      availableOperations: ["organization.create", "workOrder.create", "budget.allocate"],
      disabledOperations: [],
      allowedModelIds: ["a", "b"],
      nativeFork: "unavailable",
      serverEpoch: "test",
      bindingEpoch: 1,
      grantEpoch: 1,
      policyRevision: 9,
      responseBudgetBytes: 65536,
    },
    branches: [],
    more: false,
    moreBranches: false,
    branchLimit: 200,
    currentBranch: undefined,
    limit: 200,
    observedThrough: 13,
    liveExpected: expected,
  };
  const overview: OwnerOverview = {
    branchId,
    commitSeq: 13,
    canFund: true,
    profiles: [
      {
        instanceId: "opencode",
        model: "Runtime A",
        harness: "opencode",
        modelId: "a",
        effort: "default",
      },
      {
        instanceId: "sobol-hermes",
        model: "Runtime B",
        harness: "hermes",
        modelId: "b",
        effort: "high",
      },
      {
        instanceId: "unapproved",
        model: "No permission",
        harness: "hermes",
        modelId: "c",
        effort: "high",
      },
    ],
    accounts: [],
    goals: [],
    windows: [],
    trace: [],
    signals: [],
    exams: [
      { memberId: "advisor", modelId: "b", role: "BA", status: "CURRENT" },
      { memberId: "other", modelId: "b", role: "BA", status: "OTHER_MEMBER" },
      { memberId: "advisor", modelId: "a", role: "BA", status: "OTHER_MODEL" },
    ],
  };
  vi.mocked(ownerOverview).mockReset().mockResolvedValue(overview);
  vi.mocked(ownerDirectory).mockReset();
  vi.mocked(grantAllowance).mockReset();
  vi.mocked(stageGoal).mockReset();
  vi.mocked(registerOfficeProject).mockReset().mockResolvedValue(undefined);
  vi.mocked(setOwnerProfile).mockReset().mockRejectedValue(Error("connection interrupted"));
  vi.mocked(fundOrganization)
    .mockReset()
    .mockResolvedValue({ commitSeq: 14, budgetId: "account", branchRevision: 5 });
  const call = vi.fn(async (_operation: string, _input: unknown) => {
    throw Error("connection interrupted");
  });
  const scope = { branchId, organizationId, rootId: null, extent: "subtree" as const };
  const props = {
    page,
    expected,
    call,
    scope,
    selected: undefined,
    environmentId: EnvironmentId.make("local"),
    onReceipt: vi.fn(),
    onVerification: vi.fn(),
    inspect: vi.fn(),
    reload: vi.fn(),
    loadMore: vi.fn(),
    reviewOperation: vi.fn(),
  };
  return { props, overview };
}

it("creates the paused organization using installation defaults after explicit review", async () => {
  const { props } = setup();
  const advisorDefinitionRef = { id: "advisor.v1", digest: "sha256:" + "a".repeat(64) };
  vi.mocked(ownerDirectory)
    .mockResolvedValueOnce({ branches: [], advisorDefinitionRef, policyRevision: 9 })
    .mockResolvedValue({
      branches: [{ organizationId: "office", branchId: "main", name: "Поддержка" }],
      advisorDefinitionRef,
      policyRevision: 9,
    });
  props.call.mockImplementation(
    async (operation, input) =>
      ({
        requestId: (input as { requestId: string }).requestId,
        audit: { operation, channel: "office" },
        status: "succeeded",
        commitSeq: 14,
        operationId: "op-create",
        intentDigest: "sha256:" + "b".repeat(64),
        resultRef: { scope: props.scope, id: "office" },
      }) as never,
  );
  await using view = await render(
    <Entrance
      environmentId={props.environmentId}
      organization={undefined}
      open={vi.fn()}
      canOperate
      call={props.call}
    />,
  );
  await view.getByRole("textbox", { name: "Название", exact: true }).fill("Поддержка");
  await view.getByRole("button", { name: "Проверить команду" }).click();
  expect(props.call).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  await expect.element(view.getByRole("button", { name: "Открыть Поддержка" })).toBeVisible();
  const receipt = view.container.querySelector<HTMLElement>(
    '[role="status"][aria-label="Квитанция"] dl',
  )!;
  expect(receipt.innerText).toContain("op-create");
  expect(receipt.innerText).toContain("sha256:" + "b".repeat(64));
  await expect.element(view.getByText(/Организаций пока нет/)).not.toBeInTheDocument();
  expect(props.call).toHaveBeenCalledWith(
    "organization.create",
    expect.objectContaining({
      args: { name: "Поддержка", advisorDefinitionRef, initialState: "paused" },
      expected: { policyRevision: 9 },
    }),
  );
});

it("does not offer stale budget controls or show cross-cut budget data", async () => {
  const { props, overview } = setup();
  vi.mocked(ownerOverview).mockResolvedValue({ ...overview, commitSeq: 15 });
  await using view = await render(<OwnerWorkspace {...props} />);
  await expect.element(view.getByText(/Состояние изменилось/)).toBeVisible();
  await expect
    .element(view.getByRole("button", { name: "Задать первый бюджет" }))
    .not.toBeInTheDocument();
});

it("quotes a local test ceiling separately from external spending", async () => {
  const { props } = setup();
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Задать первый бюджет" }).click();
  await view.getByRole("checkbox", { name: "Задать расчётный тариф XTS" }).click();
  for (const [name, amount] of [
    ["Токены", "500"],
    ["Время в минутах", "10"],
    ["Лимит XTS", "900"],
    ["XTS за входной токен", "1"],
    ["XTS за выходной токен", "2"],
  ] as const)
    await view.getByRole("spinbutton", { name, exact: true }).fill(amount);
  await view.getByRole("button", { name: "Проверить изменение" }).click();
  await expect.element(view.getByText(/Входной токен — 1, выходной — 2/)).toBeVisible();
  expect(fundOrganization).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  await expect.element(view.getByText(/Подтверждено на срезе 14/)).toBeVisible();
  expect(fundOrganization).toHaveBeenCalledTimes(1);
  expect(fundOrganization).toHaveBeenCalledWith(
    props.environmentId,
    expect.objectContaining({
      amount: { tokens: 500, wallTimeMs: 600000, money: { currency: "XTS", minorUnits: 900 } },
      tariff: { inputTokenMinorUnits: 1, outputTokenMinorUnits: 2 },
    }),
  );
});

it("requires confirmation and sends exactly one reviewed local opening allowance", async () => {
  const { props } = setup();
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Задать первый бюджет" }).click();
  await view.getByRole("spinbutton", { name: "Токены" }).fill("500");
  await view.getByRole("spinbutton", { name: "Время в минутах" }).fill("10");
  await view.getByRole("button", { name: "Проверить изменение" }).click();
  expect(fundOrganization).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  await expect.element(view.getByText(/Подтверждено на срезе 14/)).toBeVisible();
  expect(fundOrganization).toHaveBeenCalledTimes(1);
  expect(fundOrganization).toHaveBeenCalledWith(props.environmentId, {
    scope: props.scope,
    expected: props.expected,
    requestId: expect.any(String),
    amount: { tokens: 500, wallTimeMs: 600000, money: null },
    tariff: { inputTokenMinorUnits: 0, outputTokenMinorUnits: 0 },
  });
  expect(props.reload).toHaveBeenCalledTimes(1);
});

it("keeps the approved harness selection and request identity when a reply is lost", async () => {
  const { props } = setup();
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Профиль исполнения" }).click();
  await view.getByRole("combobox", { name: "Среда, модель и уровень рассуждения" }).click();
  await expect.element(browser.getByRole("option", { name: /OpenCode/ })).toBeVisible();
  await expect
    .element(browser.getByRole("option", { name: /No permission/ }))
    .not.toBeInTheDocument();
  await browser.getByRole("option", { name: /Hermes Agent/ }).click();
  await expect.element(view.getByText("BA · CURRENT")).toBeVisible();
  await expect.element(view.getByText(/OTHER_MEMBER|OTHER_MODEL/)).not.toBeInTheDocument();
  await view.getByRole("button", { name: "Проверить изменение" }).click();
  expect(setOwnerProfile).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  await view.getByRole("button", { name: "Повторить этот запрос" }).click();
  expect(setOwnerProfile).toHaveBeenCalledTimes(2);
  expect(vi.mocked(setOwnerProfile).mock.calls[0]).toEqual(
    vi.mocked(setOwnerProfile).mock.calls[1],
  );
  expect(setOwnerProfile).toHaveBeenCalledWith(
    props.environmentId,
    expect.objectContaining({
      scope: props.scope,
      expected: props.expected,
      args: { entityId: "advisor", modelId: "b" },
    }),
  );
});

it("uses the chosen guardian and branch for a new house without writing on preview", async () => {
  const { props } = setup();
  const members = props.page.snapshot.data.entities;
  await using view = await render(
    <Action
      op="structure.change"
      houseMembers={members}
      defaults={{
        action: "create_module",
        name: "",
        parentId: "advisor",
        guardianId: "",
      }}
      scope={props.scope}
      expected={props.expected}
      call={props.call}
      onReceipt={props.onReceipt}
    />,
  );
  await view.getByRole("textbox", { name: "Название дома" }).fill("Поддержка");
  await view.getByRole("combobox", { name: "Хранитель дома" }).click();
  await browser.getByRole("option", { name: "Советник" }).click();
  await view.getByRole("button", { name: "Проверить команду" }).click();
  expect(props.call).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  expect(props.call).toHaveBeenCalledWith(
    "structure.change",
    expect.objectContaining({
      scope: props.scope,
      expected: props.expected,
      args: {
        action: "create_module",
        name: "Поддержка",
        parentId: "advisor",
        guardianId: "advisor",
      },
    }),
  );
});

it("reviews goal content before staging and reconciles the stored input with the same branch", async () => {
  const { props, overview } = setup();
  const workOrderId = "order";
  props.page.snapshot.data.entities.push({
    ...props.page.snapshot.data.entities[0]!,
    id: workOrderId,
    title: "Сверка",
    kind: "order",
    role: null,
  });
  const brief = {
    workOrderId,
    title: "Сверка",
    description: "Сверить список",
    criteria: [{ description: "Без пропусков", verification: "Сравнить строки" }],
  };
  const initial: OwnerOverview = {
    ...overview,
    inputs: [],
    briefs: [brief],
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
  };
  const file = { workOrderId, path: "goal.md", digest: "sha256:" + "d".repeat(64), managed: false };
  const stored = { ...initial, commitSeq: 14, inputs: [file] };
  vi.mocked(ownerOverview).mockResolvedValue(initial);
  vi.mocked(stageGoal).mockResolvedValue({ ...file, commitSeq: 14 });
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Подготовить задание" }).click();
  const preview = view.getByRole("region", { name: "Подтверждение изменения" });
  await expect.element(preview).toBeVisible();
  for (const field of ["Сверить список", "Без пропусков", "Сравнить строки", "goal.md"]) {
    expect(preview.element().textContent).toContain(field);
  }
  expect(stageGoal).not.toHaveBeenCalled();
  vi.mocked(ownerOverview).mockResolvedValue(stored);
  await view.getByRole("button", { name: "Подтвердить" }).click();
  await expect.element(view.getByText(/сохранён и сверен/)).toBeVisible();
  expect(stageGoal).toHaveBeenCalledWith(props.environmentId, {
    scope: props.scope,
    expected: props.expected,
    workOrderId,
    requestId: expect.any(String),
  });
  const snapshot = {
    ...props.page.snapshot,
    readPoint: { ...props.page.snapshot.readPoint, commitSeq: 14 },
  };
  await view.rerender(<OwnerWorkspace {...props} page={{ ...props.page, snapshot }} />);
  await expect.element(view.getByText("Задание подготовлено")).toBeVisible();
  await expect
    .element(view.getByRole("button", { name: "Подготовить задание" }))
    .not.toBeInTheDocument();
  expect(props.call).not.toHaveBeenCalled();
});

it("asks the owner to confirm only the installation project before connecting T3", async () => {
  const { props, overview } = setup();
  vi.mocked(ownerOverview).mockResolvedValue({
    ...overview,
    workspaceRoot: "/local/office",
    projectReady: false,
  });
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Подключить проект T3" }).click();
  await view.getByRole("textbox", { name: "Название проекта" }).fill("Редакция");
  await view.getByRole("button", { name: "Проверить подключение" }).click();
  await expect.element(view.getByText("/local/office")).toBeVisible();
  expect(registerOfficeProject).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  expect(registerOfficeProject).toHaveBeenCalledWith(
    props.environmentId,
    props.scope,
    "/local/office",
    "Редакция",
  );
  expect(props.reload).toHaveBeenCalledOnce();
  expect(stageGoal).not.toHaveBeenCalled();
});

it.each(["running", "unavailable"] as const)(
  "retains authorized pause for a %s branch",
  async (executionState) => {
    const { props } = setup();
    props.page.currentBranch = {
      id: "main",
      name: "Организация",
      organizationId: "office",
      parentBranchId: null,
      sourceCheckpoint: null,
      sourceReadPoint: null,
      executionState,
      activationGeneration: 1,
      policyRevision: 9,
      continuation: null,
    };
    props.page.capabilities.availableOperations.push("scope.pause", "scope.resume");
    await using view = await render(<OwnerWorkspace {...props} />);
    await view.getByRole("button", { name: "Приостановить работу" }).click();
    expect(props.reviewOperation).toHaveBeenCalledWith("scope.pause");
    await expect
      .element(view.getByRole("button", { name: "Возобновить работу" }))
      .not.toBeInTheDocument();
  },
);

function delegationSetup() {
  const { props, overview } = setup();
  const workOrderId = "task";
  props.page.snapshot.data.entities.push({
    ...props.page.snapshot.data.entities[0]!,
    id: workOrderId,
    kind: "order",
    role: null,
    title: "Задача",
  });
  const limit = { money: null, tokens: 300, wallTimeMs: 6000 };
  const zero = { money: null, tokens: 0, wallTimeMs: 0 };
  const initial: OwnerOverview = {
    ...overview,
    inputs: [{ workOrderId, path: "goal.md", digest: "sha256:" + "d".repeat(64), managed: false }],
    allowances: [],
    accounts: [
      { id: "child", subjectId: workOrderId, revision: 1, limit, spent: zero, reserved: zero },
    ],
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
  };
  vi.mocked(ownerOverview).mockResolvedValue(initial);
  const reply = { workOrderId, units: 5, childUnits: 2, profileDigest: "sha256:" + "a".repeat(64) };
  vi.mocked(grantAllowance)
    .mockRejectedValueOnce(Error("38c4d41cc5a9 is not connected."))
    .mockResolvedValue(reply);
  return { initial, props, reply, workOrderId };
}

async function prepareDelegation(view: Awaited<ReturnType<typeof render>>) {
  await view.getByRole("button", { name: "Разрешить делегирование" }).click();
  await view.getByRole("spinbutton", { name: "Всего попыток" }).fill("5");
  await view.getByRole("spinbutton", { name: "Попыток на дочернее поручение" }).fill("2");
  await view.getByRole("button", { name: "Проверить изменение" }).click();
  await expect.element(view.getByText(/results\/corrected.txt/)).toBeVisible();
  expect(grantAllowance).not.toHaveBeenCalled();
}

it("limits delegation to a funded prepared goal and retries with the same reviewed intent", async () => {
  const { initial, props, reply, workOrderId } = delegationSetup();
  await using view = await render(<OwnerWorkspace {...props} />);
  await prepareDelegation(view);
  await view.getByRole("button", { name: "Подтвердить" }).click();
  await expect.element(view.getByText(/В свежей сводке полномочий/)).toBeVisible();
  expect(grantAllowance).toHaveBeenCalledTimes(1);
  vi.mocked(ownerOverview).mockResolvedValue({ ...initial, commitSeq: 14, allowances: [reply] });
  await view.getByRole("button", { name: "Повторить этот запрос" }).click();
  await expect.element(view.getByText(/Полномочия делегирования сохранены/)).toBeVisible();
  expect(grantAllowance).toHaveBeenCalledTimes(2);
  expect(vi.mocked(grantAllowance).mock.calls[0]).toEqual(vi.mocked(grantAllowance).mock.calls[1]);
  expect(grantAllowance).toHaveBeenCalledWith(props.environmentId, {
    scope: props.scope,
    expected: props.expected,
    requestId: expect.any(String),
    workOrderId,
    units: 5,
    childUnits: 2,
  });
});

it("blocks an early grant replay until fresh readback and recovers a previously saved grant without writing", async () => {
  const { props, initial, reply } = delegationSetup();
  await using view = await render(<OwnerWorkspace {...props} />);
  await prepareDelegation(view);
  const slow = Promise.withResolvers<OwnerOverview>();
  const delayed = Promise.withResolvers<OwnerOverview>();
  vi.mocked(ownerOverview)
    .mockRejectedValueOnce(Error("All fibers interrupted without error"))
    .mockReturnValueOnce(slow.promise)
    .mockReturnValueOnce(delayed.promise);
  await view.getByRole("button", { name: "Подтвердить" }).click();
  const retry = view.getByRole("button", { name: "Повторить этот запрос" });
  await expect.element(retry).toBeDisabled();
  await expect.element(view.getByText(/Подтверждение изменения не получено/)).toBeVisible();
  await expect.element(view.getByText(/Нет связи с организацией/)).toBeVisible();
  await expect.element(view.getByText(/fibers|not connected/)).not.toBeInTheDocument();
  expect(props.onVerification).toHaveBeenLastCalledWith(true);
  await expect.poll(() => vi.mocked(ownerOverview).mock.calls.length).toBeGreaterThanOrEqual(3);
  await view.getByRole("button", { name: "Сверить полномочия" }).click();
  await expect.poll(() => vi.mocked(ownerOverview).mock.calls.length).toBe(4);
  slow.resolve(initial);
  await slow.promise;
  await expect.element(retry).toBeDisabled();
  expect(grantAllowance).toHaveBeenCalledTimes(1);
  const updated = { ...initial, commitSeq: 14, allowances: [reply] };
  vi.mocked(ownerOverview).mockResolvedValue(updated);
  delayed.resolve(updated);
  await expect.poll(() => props.reload.mock.calls.length).toBe(1);
  await expect.element(retry).toBeDisabled();
  await expect.element(view.getByText(/В сводке подтверждены/)).not.toBeInTheDocument();
  await view.rerender(
    <OwnerWorkspace
      {...props}
      expected={{ ...props.expected, branchRevision: 5 }}
      page={{
        ...props.page,
        snapshot: {
          ...props.page.snapshot,
          readPoint: { ...props.page.snapshot.readPoint, commitSeq: 14 },
        },
      }}
    />,
  );
  await expect.element(view.getByText(/В сводке подтверждены указанные лимиты/)).toBeVisible();
  await expect.element(view.getByText(/Подтверждено на срезе/)).not.toBeInTheDocument();
  await expect.element(retry).toBeDisabled();
  await view.getByRole("button", { name: "Закрыть проверку" }).click();
  await expect.element(view.getByText(/Делегирование разрешено/)).toBeVisible();
  expect(props.onVerification).toHaveBeenLastCalledWith(false);
  expect(grantAllowance).toHaveBeenCalledTimes(1);
  expect(props.onReceipt).not.toHaveBeenCalled();
});

it("does not mistake another grant for a successful reply or overwrite it", async () => {
  const { props, initial, reply } = delegationSetup();
  await using view = await render(<OwnerWorkspace {...props} />);
  await prepareDelegation(view);
  vi.mocked(ownerOverview).mockResolvedValue({ ...initial, allowances: [{ ...reply, units: 7 }] });
  await view.getByRole("button", { name: "Подтвердить" }).click();
  await expect.element(view.getByText(/Обнаружены другие действующие лимиты/)).toBeVisible();
  await expect.element(view.getByText(/Подтверждено на срезе/)).not.toBeInTheDocument();
  await expect.element(view.getByRole("button", { name: "Повторить этот запрос" })).toBeDisabled();
  expect(grantAllowance).toHaveBeenCalledTimes(1);
  expect(props.onReceipt).not.toHaveBeenCalled();
});

it("reviews a preset by name, restores both installation values and keeps technical controls editable", async () => {
  const { props } = setup();
  const original = { width: window.innerWidth, height: window.innerHeight };
  await using _size = {
    [Symbol.asyncDispose]: () => browser.viewport(original.width, original.height),
  };
  await browser.viewport(390, 844);
  const advisorDefinitionRef = { id: "advisor.v2", digest: "sha256:" + "b".repeat(64) };
  vi.mocked(ownerDirectory).mockResolvedValue({
    policyRevision: 9,
    advisorDefinitionRef,
    branches: [],
  });
  await using view = await render(
    <Entrance
      environmentId={props.environmentId}
      organization={undefined}
      open={vi.fn()}
      canOperate
      call={props.call}
    />,
  );
  await view.getByRole("textbox", { name: "Название", exact: true }).fill("Библиотека");
  await expect.element(view.getByRole("textbox", { name: "SHA-256" })).not.toBeInTheDocument();
  expect(view.container.querySelector("main")!.scrollWidth).toBeLessThanOrEqual(390);
  await browser.viewport(1440, 900);
  const group = view.getByRole("group", { name: "Определение советника", exact: true });
  await group.getByLabelText("Идентификатор", { exact: true }).fill("alternate");
  await group.getByLabelText("SHA-256", { exact: true }).fill("sha256:" + "e".repeat(64));
  await view.getByRole("spinbutton", { name: "Ревизия политики" }).fill("10");
  expect(
    view.container.querySelectorAll(
      "form > fieldset > fieldset > div > fieldset > div > label > input",
    ),
  ).toHaveLength(2);
  await view.getByRole("button", { name: "Вернуть настройки установки" }).click();
  await view.getByRole("button", { name: "Советник и политика" }).click();
  await view.getByRole("button", { name: "Проверить команду" }).click();
  await expect.element(view.getByRole("heading", { name: "organization.create" })).toBeVisible();
  await expect
    .element(view.getByRole("spinbutton", { name: "Ревизия политики" }))
    .not.toBeInTheDocument();
  expect(props.call).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  expect(props.call).toHaveBeenCalledWith(
    "organization.create",
    expect.objectContaining({
      args: { name: "Библиотека", advisorDefinitionRef, initialState: "paused" },
      expected: { policyRevision: 9 },
    }),
  );
});

it("requires a real definition when the installation has no advisor preset", async () => {
  const { props } = setup();
  vi.mocked(ownerDirectory).mockResolvedValue({
    policyRevision: 9,
    advisorDefinitionRef: null,
    branches: [],
  });
  await using view = await render(
    <Entrance
      environmentId={props.environmentId}
      organization={undefined}
      open={vi.fn()}
      canOperate
      call={props.call}
    />,
  );
  await view.getByRole("textbox", { name: "Название", exact: true }).fill("Справка");
  await expect.element(view.getByText(/нет стандартного советника/)).toBeVisible();
  const id = view.getByRole("textbox", { name: "Идентификатор" });
  await expect.element(id).toHaveValue("");
  await view.getByRole("button", { name: "Проверить команду" }).click();
  await expect.element(view.getByRole("button", { name: "Подтвердить" })).not.toBeInTheDocument();
  await id.fill("imported");
  await view.getByRole("textbox", { name: "SHA-256" }).fill("sha256:" + "f".repeat(64));
  await view.getByRole("button", { name: "Проверить команду" }).click();
  await expect.element(view.getByText(/из указанного вами определения/)).toBeVisible();
  expect(props.call).not.toHaveBeenCalled();
});

it("shows a verified plan on its original cut and pins the recipient while scrolling narrow budgets", async () => {
  const { props, overview } = setup();
  const original = { width: window.innerWidth, height: window.innerHeight };
  await using _size = {
    [Symbol.asyncDispose]: () => browser.viewport(original.width, original.height),
  };
  await browser.viewport(390, 844);
  const workOrderId = "task";
  const primary = "Редакция журнала",
    subtitle = "Сверить оглавление";
  const worker = props.page.snapshot.data.entities[0]!;
  props.page.snapshot.data.entities.push(
    { ...worker, kind: "organization", id: "org", title: primary, role: null },
    { ...worker, kind: "order", id: workOrderId, title: subtitle, role: null },
  );
  const limit = { money: null, tokens: 2100, wallTimeMs: 600000 };
  const zero = { money: null, tokens: 0, wallTimeMs: 0 };
  const longTitle =
    "Проверить авторов и названия мест в подписях к фотографиям по каталогу городского архива за последние три года";
  props.page.capabilities.availableOperations.push("workOrders.list");
  vi.mocked(ownerOverview).mockResolvedValue({
    ...overview,
    inputs: [{ workOrderId, path: "goal.md", digest: "sha256:" + "d".repeat(64), managed: false }],
    accounts: [
      { id: "root", subjectId: "org", revision: 1, limit, spent: zero, reserved: zero },
      {
        id: "child",
        subjectId: workOrderId,
        revision: 1,
        limit: { ...limit, tokens: 1100, wallTimeMs: 300000 },
        spent: zero,
        reserved: zero,
      },
    ],
    briefs: [{ workOrderId, title: longTitle, description: "Сверить", criteria: [] }],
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
  });
  props.call.mockImplementation(
    async () =>
      ({
        readPoint: props.page.snapshot.readPoint,
        data: {
          items: [{ id: workOrderId, planRef: { id: "plan", digest: "sha256:" + "d".repeat(64) } }],
        },
      }) as never,
  );
  await using view = await render(
    <main className="sobol-office">
      <WorkspacePageContainer width="expanded" className="gap-3">
        <OwnerWorkspace {...props} />
      </WorkspacePageContainer>
    </main>,
  );
  await expect.element(view.getByText(/План сохранён/)).toBeVisible();
  expect(props.call).toHaveBeenCalledWith(
    "workOrders.list",
    expect.objectContaining({ readPoint: { mode: "at", branchId: "main", commitSeq: 13 } }),
  );
  const table = view.container.querySelector<HTMLTableElement>(".so-budget")!;
  const parent = table.closest<HTMLElement>('[data-slot="table-container"]')!;
  const rows = [...table.rows];
  const first = rows[1]!.cells[0]!;
  const main = view.container.querySelector("main")!;
  await document.fonts.ready;
  parent.scrollIntoView({ block: "center" });
  expect(getComputedStyle(first).position).toBe("sticky");
  expect(parent.scrollWidth).toBeGreaterThan(parent.clientWidth);
  const x = first.getBoundingClientRect().x;
  parent.scrollLeft = parent.scrollWidth;
  await expect
    .poll(() => parent.scrollWidth - parent.scrollLeft - parent.clientWidth)
    .toBeLessThan(2);
  expect(first.innerText).toBe(primary);
  expect(rows[2]!.cells[0]!.innerText).toBe(subtitle);
  const viewport = parent.getBoundingClientRect();
  for (const row of rows) {
    const pinned = row.cells[0]!,
      last = row.cells[4]!;
    const left = pinned.getBoundingClientRect(),
      right = last.getBoundingClientRect();
    expect(left.width).toBeGreaterThan(100);
    expect(left.height).toBeLessThan(86);
    expect(Math.abs(left.x - x)).toBeLessThan(2);
    expect(left.right).toBeLessThanOrEqual(right.left);
    expect(right.right).toBeLessThanOrEqual(viewport.right + 1);
    for (const cell of [pinned, last]) {
      const rect = cell.getBoundingClientRect();
      expect(
        cell.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2)),
      ).toBe(true);
      expect(cell.scrollWidth).toBeLessThanOrEqual(cell.clientWidth + 1);
    }
  }
  expect(rows[1]!.cells[4]!.innerText.replace(/\s/g, "")).toContain("2100ток.");
  expect(rows[1]!.cells[4]!.textContent).toContain("600\u00a0с");
  const title = view.getByRole("button", { name: longTitle, exact: true });
  await expect.element(title).toBeVisible();
  expect(title.element().getBoundingClientRect().width).toBeLessThanOrEqual(parent.clientWidth);
  expect(title.element().getBoundingClientRect().height).toBeGreaterThan(48);
  expect(main.scrollWidth).toBeLessThanOrEqual(main.clientWidth + 1);
  await title.click();
  expect(props.inspect).toHaveBeenCalledWith(workOrderId);
});

it("keeps plan steps and same-cut briefs on the second page and avoids showing newer terms on old cursors", async () => {
  const { props, overview } = setup();
  const { snapshot } = props.page;
  const workOrderId = "order-2";
  vi.mocked(ownerOverview).mockResolvedValue({
    ...overview,
    briefs: [
      { workOrderId, title: "Вторая цель", description: "Условия второй цели", criteria: [] },
    ],
  });
  props.call.mockImplementation(async (op, input) => {
    const request = input as { page?: { cursor: string | null }; args: { workOrderId: string } };
    const next = !!request.page?.cursor;
    if (op === "workOrders.list")
      return {
        readPoint: snapshot.readPoint,
        page: { nextCursor: next ? null : "second" },
        data: {
          items: [
            {
              id: next ? workOrderId : "order-1",
              title: next ? "Вторая цель" : "Первая цель",
              status: "paused",
              acceptanceState: "none",
              resultRefs: [],
            },
          ],
        },
      } as never;
    if (op === "plan.get")
      return {
        readPoint: snapshot.readPoint,
        data: {
          workOrderId: request.args.workOrderId,
          planVersion: 1,
          steps: [{ id: "step-2", text: "Сверить", verify: "Сравнить" }],
        },
      } as never;
    throw Error(op);
  });
  const orders = (commitSeq: number) => (
    <WorkOrders
      call={props.call}
      ownerEnvironment={props.environmentId}
      scope={props.scope}
      snapshot={{ ...snapshot, readPoint: { ...snapshot.readPoint, commitSeq } }}
      expected={props.expected}
      selected={undefined}
      available={["workOrders.list", "plan.get", "plan.set"]}
      onReceipt={props.onReceipt}
    />
  );
  await using view = await render(orders(13));
  await view.getByRole("button", { name: "Следующие поручения" }).click();
  await expect.element(view.getByText("Условия второй цели")).toBeVisible();
  await view.getByRole("button", { name: "Изменить план" }).click();
  await expect.element(view.getByRole("textbox", { name: "Действие" })).toHaveValue("Сверить");
  await view.getByRole("button", { name: "Добавить строку" }).click();
  await expect
    .element(view.getByRole("textbox", { name: "Идентификатор" }).nth(1))
    .toHaveValue("step-3");
  await view.rerender(orders(14));
  await expect.element(view.getByText("Условия второй цели")).not.toBeInTheDocument();
  await expect.element(view.getByRole("button", { name: "К текущему списку" })).toBeVisible();
  await expect
    .element(view.getByRole("button", { name: "Проверить команду" }))
    .not.toBeInTheDocument();
});

it("shows native execution state alongside its local label at a worker's desk, including inactive workers", async () => {
  const { props } = setup();
  const worker = {
    ...props.page.snapshot.data.entities[0]!,
    id: "worker",
    title: "Вычитка",
    parentId: "guardian",
    role: "worker" as const,
    executionState: "idle" as const,
  };
  const rows = [worker];
  const selected = vi.fn();
  const level = organizationLevel(rows, worker.id);
  expect(level).toBe(3);
  await using view = await render(
    <EntityTable tableRows={rows} level={level} selected={worker.id} setSelected={selected} />,
  );
  const table = view.container.querySelector("table")!;
  expect(table.innerText).toContain(worker.id);
  expect(table.innerText).toContain("idle");
  await expect.element(view.getByRole("cell", { name: "Свободен" })).toBeVisible();
  await view.getByRole("button", { name: worker.title }).click();
  expect(selected).toHaveBeenCalledWith(worker.id);
  await view.rerender(
    <EntityTable
      tableRows={[{ ...worker, executionState: "running" }]}
      level={level}
      selected={worker.id}
      setSelected={selected}
    />,
  );
  expect(table.innerText).toContain("running");
  expect(table.innerText).not.toContain("idle");
});

const procedure = {
  memberId: "advisor",
  action: "adopt" as const,
  title: "Сверка подписей с источником",
  description: "Проверять подпись по оригиналу фотографии и фиксировать расхождения.",
  digest: "sha256:" + "d".repeat(64),
  parent: "sha256:" + "f".repeat(64),
};

function methodFixture() {
  const { props, overview } = setup();
  const entity = props.page.snapshot.data.entities[0]!;
  const board = (commitSeq: number, methods: OwnerOverview["methods"], modelId = "a") => {
    const expected = { ...props.expected, branchRevision: commitSeq - 9 };
    const page = {
      ...props.page,
      snapshot: {
        ...props.page.snapshot,
        readPoint: {
          ...props.page.snapshot.readPoint,
          commitSeq,
          branchRevision: expected.branchRevision,
        },
        data: { ...props.page.snapshot.data, entities: [{ ...entity, modelId }] },
      },
      liveExpected: expected,
      observedThrough: commitSeq,
      capabilities: { ...props.page.capabilities },
    };
    vi.mocked(ownerOverview).mockResolvedValue({
      ...overview,
      commitSeq,
      ...(methods && { methods }),
    });
    return <OwnerWorkspace {...props} page={page} expected={expected} />;
  };
  vi.mocked(setOwnerProfile).mockImplementation(async (_env, input) => {
    const branchRevision = input.expected.branchRevision + 1;
    const commitSeq = branchRevision + 9;
    return {
      schemaVersion: "sobol.office-mcp.v1",
      status: "succeeded",
      requestId: input.requestId,
      operationId: "bc588cb3-62c1-4968-ba42-6624eb9d8b14",
      intentDigest: "sha256:" + "a".repeat(64),
      audit: {
        channel: "office",
        operation: "branch.configure",
        actorRef: null,
        causationRequestId: null,
        expected: input.expected,
        actual: null,
        recordedAt: null,
      },
      error: null,
      nextAction: null,
      phase: "paused",
      branchRevision,
      commitSeq,
      resultRef: {
        scope: { ...input.scope, rootId: input.args.entityId },
        kind: "branch",
        id: input.scope.branchId,
        commitSeq,
        branchRevision,
        digest: procedure.digest,
      },
    };
  });
  return { board, props };
}

it("adopts and reverts a reviewed procedure for one paused instance without switching its model", async () => {
  const { board, props } = methodFixture();
  const other = { ...procedure, memberId: "second", title: "Чужая процедура" };
  const undo = { ...procedure, action: "revert" as const };
  await using view = await render(board(13, [procedure, other]));
  const profile = view.getByRole("button", { name: "Профиль исполнения" });
  const adopt = view.getByRole("button", { name: /Применить процедуру/ });
  const confirm = view.getByRole("button", { name: "Подтвердить", exact: true });
  await profile.click();
  await expect.element(adopt).toBeVisible();
  expect(view.container.innerText).not.toContain("Чужая процедура");
  expect(view.getByRole("textbox").elements()).toHaveLength(0);
  expect(adopt.element().closest("fieldset")!.querySelector("input,textarea")).toBeNull();
  // A separate draft for a model change must never leak into a procedure command.
  await view.getByRole("combobox", { name: "Среда, модель и уровень рассуждения" }).click();
  await browser.getByRole("option", { name: /Hermes Agent/ }).click();
  await adopt.click();
  const summary = () => view.container.querySelector<HTMLElement>("section.so-confirm")!.innerText;
  expect(summary()).toContain("Применить процедуру «" + procedure.title + "»");
  expect(summary()).toContain(procedure.description);
  expect(summary()).toContain("Советник");
  expect(summary()).toContain("OpenCode · Runtime A");
  expect(summary()).not.toContain("Runtime B");
  expect(summary()).not.toContain("Вы назначаете профиль для пробы");
  await view.getByRole("button", { name: "Назад" }).click();
  expect(setOwnerProfile).not.toHaveBeenCalled();
  await adopt.click();
  await confirm.click();
  expect(props.onReceipt).toHaveBeenCalledTimes(1);
  expect(setOwnerProfile).toHaveBeenCalledWith(props.environmentId, {
    scope: props.scope,
    expected: props.expected,
    requestId: expect.any(String),
    args: {
      entityId: "advisor",
      modelId: "a",
      strategyRef: { id: "adopt", digest: procedure.digest },
    },
  });
  await expect.element(view.getByText(/Сверяем версию процедуры/)).toBeVisible();
  await view.rerender(board(14, [undo, other]));
  await expect.element(view.getByText(/Применение проверено на срезе 14/)).toBeVisible();
  await profile.click();
  await view.getByRole("button", { name: /Откатить процедуру/ }).click();
  expect(summary()).toContain("Откатить процедуру «" + procedure.title + "»");
  expect(summary()).toContain("Вернётся исходная версия");
  expect(setOwnerProfile).toHaveBeenCalledTimes(1);
  await confirm.click();
  expect(props.onReceipt).toHaveBeenCalledTimes(2);
  expect(setOwnerProfile).toHaveBeenLastCalledWith(props.environmentId, {
    scope: props.scope,
    expected: { ...props.expected, branchRevision: 5 },
    requestId: expect.any(String),
    args: {
      entityId: "advisor",
      modelId: "a",
      strategyRef: { id: "revert", digest: procedure.digest },
    },
  });
  await view.rerender(board(15, []));
  await expect.element(view.getByText(/Откат проверен на срезе 15/)).toBeVisible();
  await profile.click();
  await expect.element(view.getByText("Проверенные процедуры")).not.toBeInTheDocument();
});

it("blocks a stale procedure and does not infer a skill change from another member or parent", async () => {
  const { board } = methodFixture();
  await using view = await render(board(13, [procedure]));
  await view.getByRole("button", { name: "Профиль исполнения" }).click();
  await view.getByRole("button", { name: /Применить процедуру/ }).click();
  const confirm = view.getByRole("button", { name: "Подтвердить", exact: true });
  await view.rerender(board(13, []));
  await expect.element(confirm).toBeDisabled();
  expect(setOwnerProfile).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Назад" }).click();
  await view.rerender(board(14, [procedure]));
  await view.getByRole("button", { name: /Применить процедуру/ }).click();
  await confirm.click();
  const undo = { ...procedure, action: "revert" as const };
  await view.rerender(
    board(15, [
      { ...undo, memberId: "another" },
      { ...undo, parent: "sha256:" + "0".repeat(64) },
    ]),
  );
  await expect
    .element(view.getByText(/текущую версию процедуры подтвердить не удалось/))
    .toBeVisible();
  expect(setOwnerProfile).toHaveBeenCalledTimes(1);
});
it("reviews a local deadline and submits it once on the same work order", async () => {
  const { props } = setup();
  vi.mocked(createTimedGoal).mockReset().mockRejectedValue(Error("connection interrupted"));
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Задать цель" }).click();
  await view.getByRole("textbox", { name: "Цель", exact: true }).fill("Сверить поставку");
  await view.getByRole("textbox", { name: "Какой результат нужен" }).fill("Готовый архив");
  await view.getByRole("textbox", { name: "Критерий приёмки" }).fill("Открывается");
  await view.getByRole("textbox", { name: "Как проверить результат" }).fill("Распаковать");
  await browser.getByLabelText("Срок цели (необязательно)").fill("2032-02-29T11:42");
  await view.getByRole("button", { name: "Проверить изменение" }).click();
  expect(createTimedGoal).not.toHaveBeenCalled();
  await expect.element(view.getByText(/^29.02.2032.*11:42/)).toBeVisible();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  expect(createTimedGoal).toHaveBeenCalledTimes(1);
  expect(createTimedGoal).toHaveBeenCalledWith(
    props.environmentId,
    expect.objectContaining({
      deadlineMs: new Date(2032, 1, 29, 11, 42).getTime(),
      scope: props.scope,
      expected: props.expected,
      args: expect.objectContaining({ title: "Сверить поставку", assigneeId: "advisor" }),
    }),
  );
  expect(props.call).not.toHaveBeenCalled();
});

it("reviews automatic selection on a paused qualified member and preserves the exact appointment", async () => {
  const { props, overview } = setup();
  const member = props.page.snapshot.data.entities[0]!;
  props.page.snapshot.data.entities = [{ ...member, modelId: "a" }];
  vi.mocked(ownerOverview).mockResolvedValue({
    ...overview,
    automaticEligible: [member.id],
    automaticMembers: [],
    exams: [{ memberId: member.id, role: "advisor", modelId: "a", status: "PASS" }],
  });
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Профиль исполнения" }).click();
  await view.getByRole("button", { name: "Включить автоматический выбор" }).click();
  await expect.element(view.getByText(/Без подходящего профиля/)).toBeVisible();
  expect(view.container.innerText).not.toMatch(
    /Вы назначаете профиль для пробы|пробный запуск через loopback/,
  );
  expect(setOwnerProfile).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
  expect(setOwnerProfile).toHaveBeenCalledWith(props.environmentId, {
    requestId: expect.any(String),
    scope: props.scope,
    expected: props.expected,
    args: { entityId: member.id, modelId: "a", automatic: true },
  });
  expect(props.call).not.toHaveBeenCalled();
});

it("shows automatic readback and reviews a manual return without carrying an exam over", async () => {
  const { props, overview } = setup();
  vi.mocked(ownerOverview).mockResolvedValue({
    ...overview,
    automaticEligible: [],
    automaticMembers: ["advisor"],
  });
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Профиль исполнения" }).click();
  await expect.element(view.getByText(/Автоматический выбор включён/)).toBeVisible();
  await expect
    .element(view.getByRole("button", { name: "Включить автоматический выбор" }))
    .not.toBeInTheDocument();
  await view.getByRole("combobox", { name: "Среда, модель и уровень рассуждения" }).click();
  await browser.getByRole("option", { name: /Hermes Agent/ }).click();
  await view.getByRole("button", { name: "Проверить изменение" }).click();
  await expect.element(view.getByText(/Автоматический выбор будет выключен/)).toBeVisible();
  expect(view.container.innerText).toContain("Вы назначаете профиль для пробы");
  await view.getByRole("button", { name: "Подтвердить" }).click();
  expect(setOwnerProfile).toHaveBeenCalledWith(props.environmentId, {
    requestId: expect.any(String),
    scope: props.scope,
    expected: props.expected,
    args: { entityId: "advisor", modelId: "b" },
  });
});

it("keeps the available balance visible and identifies separate accounts with identical paths", async () => {
  const { props, overview } = setup();
  const original = { width: window.innerWidth, height: window.innerHeight };
  await using _size = {
    [Symbol.asyncDispose]: () => browser.viewport(original.width, original.height),
  };
  await browser.viewport(1440, 900);
  const sample = props.page.snapshot.data.entities[0]!;
  const title = "Проверить таблицу";
  const ids = ["reportA", "reportB"];
  for (const id of ids)
    props.page.snapshot.data.entities.push({ ...sample, kind: "order", role: null, id, title });
  const limit = {
    tokens: 123456789,
    wallTimeMs: 1234567890,
    money: { currency: "XTS", minorUnits: 99999999 },
  };
  const zero = { tokens: 0, wallTimeMs: 0, money: { currency: "XTS", minorUnits: 0 } };
  vi.mocked(ownerOverview).mockResolvedValue({
    ...overview,
    accounts: ids.map((id) => ({
      id,
      subjectId: id,
      revision: 1,
      limit,
      spent: zero,
      reserved: zero,
    })),
  });
  await using view = await render(
    <main className="sobol-office" style={{ width: 840 }}>
      <OwnerWorkspace {...props} />
    </main>,
  );
  await expect.element(view.getByText(/счёт 1$/)).toBeVisible();
  await expect.element(view.getByText(/счёт 2$/)).toBeVisible();
  const table = view.container.querySelector<HTMLTableElement>(".so-budget")!;
  const panel = table.closest<HTMLElement>('[data-slot="table-container"]')!;
  await document.fonts.ready;
  expect(panel.clientWidth).toBeGreaterThan(640);
  expect(panel.scrollWidth).toBeLessThanOrEqual(panel.clientWidth + 1);
  for (const row of table.rows)
    for (const cell of row.cells)
      expect(cell.scrollWidth).toBeLessThanOrEqual(cell.clientWidth + 1);
});
