import { EnvironmentId } from "@t3tools/contracts";
import type { OwnerOverview } from "@t3tools/contracts/sobol-office";
import { expect, it, vi } from "vite-plus/test";
import { page as browser } from "vite-plus/test/browser";
import { render } from "../../test/render";
import { Action } from "./Action";
import { Entrance } from "./Directory";
import { OwnerWorkspace } from "./OwnerWorkspace";
import {
  ownerDirectory,
  ownerOverview,
  grantAllowance,
  stageGoal,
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

it("limits delegation to a funded prepared goal and retries with the same reviewed intent", async () => {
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
  vi.mocked(grantAllowance).mockRejectedValueOnce(Error("transport")).mockResolvedValue(reply);
  await using view = await render(<OwnerWorkspace {...props} />);
  await view.getByRole("button", { name: "Разрешить делегирование" }).click();
  await view.getByRole("spinbutton", { name: "Всего попыток" }).fill("5");
  await view.getByRole("spinbutton", { name: "Попыток на дочернее поручение" }).fill("2");
  await view.getByRole("button", { name: "Проверить изменение" }).click();
  await expect.element(view.getByText(/results\/corrected.txt/)).toBeVisible();
  expect(grantAllowance).not.toHaveBeenCalled();
  await view.getByRole("button", { name: "Подтвердить" }).click();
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
