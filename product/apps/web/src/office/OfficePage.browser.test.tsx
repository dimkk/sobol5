import { useState } from "react";
import { expect, it, vi } from "vite-plus/test";
import { act, render } from "../../test/render";
import OfficePage from "./OfficePage";
import { officeClient, officeObserver } from "./native";
import { pageSignal, type FeedCursor, type Signal } from "./watch";
import { page as browser } from "vite-plus/test/browser";
import "../index.css";
import type { Entity, Location, Call } from "./model";

vi.mock("../state/environments", () => ({ usePrimaryEnvironmentId: () => "historical-test" }));
vi.mock("./native", () => ({
  useOfficePermissions: () => ({ read: true, operate: true }),
  officeObserver: vi.fn(() => () => () => {}),
  officeClient: vi.fn(() => readHistorical),
}));

const common = {
  kind: "matryoshka",
  modelId: null,
  runtimeId: null,
  nativeSessionId: null,
  activeWorkOrderId: null,
  stateEvidenceRef: null,
  executionState: "idle",
} as const;
const nodes: Entity[] = [
  {
    ...common,
    id: "org",
    originId: "o",
    title: "Архив",
    kind: "organization",
    parentId: null,
    role: null,
  },
  { ...common, id: "advisor", originId: "a", title: "Советник", parentId: "org", role: "advisor" },
  {
    ...common,
    id: "guardian",
    originId: "g",
    title: "Редакция",
    parentId: "advisor",
    role: "guardian",
  },
  {
    ...common,
    id: "worker",
    originId: "w",
    title: "Корректор",
    parentId: "guardian",
    role: "worker",
  },
];

async function readHistorical(
  op: string,
  input: { scope: { rootId: string | null }; readPoint: { commitSeq?: number } },
) {
  const commitSeq = input.readPoint.commitSeq ?? 13;
  const readPoint = { branchId: "main", commitSeq, branchRevision: commitSeq };
  const page = { nextCursor: null, hasMore: false };
  const root = input.scope.rootId;
  if (op === "capabilities.get")
    return {
      readPoint,
      data: {
        availableOperations: ["organization.get", "events.read"],
        serverEpoch: "test",
        grantEpoch: 1,
        bindingEpoch: 1,
      },
    };
  if (op === "organization.get") {
    const entities = nodes.slice(root === "worker" ? 3 : root === "guardian" ? 2 : 0);
    return {
      readPoint,
      page,
      coverage: { gaps: [] },
      data: {
        entities,
        advisorId: "advisor",
        summary: { active: 0, inactive: entities.length, blocked: 0, unavailable: 0 },
      },
    };
  }
  if (op === "events.read")
    return {
      readPoint,
      page,
      data: {
        headCommitSeq: commitSeq,
        deliveredThroughCommitSeq: commitSeq,
        events: [10, 13]
          .filter((n) => n <= commitSeq)
          .map((n) => ({
            id: "event-" + n,
            branchId: "main",
            commitSeq: n,
            type: "entity.changed",
            subjectId: "worker." + "x".repeat(139),
          })),
      },
    };
  throw Error("Unexpected Office operation " + op);
}

function Replay({ root, view = "space" }: { root: string | null; view?: "space" | "table" }) {
  const [location, open] = useState<Location>({
    branch: "main",
    ...(root ? { root } : {}),
    selected: "worker",
    cut: 13,
    view,
  });
  return <OfficePage organization="org" location={location} open={(_, next) => open(next)} />;
}

it.each([
  { root: null, heading: "L1 · Организация", first: 0, rooms: 3 },
  { root: "guardian", heading: "L2 · Модуль", first: 2, rooms: 2 },
  { root: "worker", heading: "L3 · Рабочее место", first: 3, rooms: 1 },
])(
  "preserves the historical selection through all views of $heading",
  async ({ root, heading, first, rooms }) => {
    await using view = await render(<Replay root={root} />);
    await expect.element(view.getByRole("heading", { name: heading, exact: true })).toBeVisible();
    const space = view.getByRole("region", { name: "Пространство Claw3D" });
    await expect.element(space).toBeVisible();
    const pins = Array.from(
      space.element().querySelectorAll<HTMLButtonElement>("button.so-pin"),
      (pin) => ({ id: pin.title, title: pin.textContent }),
    );
    expect(pins.sort((a, b) => a.id.localeCompare(b.id))).toEqual(
      nodes
        .slice(first, first + rooms)
        .map(({ id, title }) => ({ id, title }))
        .sort((a, b) => a.id.localeCompare(b.id)),
    );
    await view.getByRole("button", { name: "Граф", exact: true }).click();
    const graph = view.getByRole("list", { name: "Организационные связи" });
    await expect.element(graph).toBeVisible();
    const rows = Array.from(graph.element().querySelectorAll("li"), (row) => ({
      title: row.querySelector("button")?.textContent,
      facts: Array.from(row.querySelectorAll(":scope > small")).at(-1)?.textContent,
    }));
    expect(rows).toEqual(
      nodes
        .slice(first, first + rooms)
        .map((n) => ({ title: n.title, facts: (n.role ?? n.kind) + " · " + n.executionState })),
    );
    await view.getByRole("button", { name: "Таблица", exact: true }).click();
    await expect.element(view.getByRole("table")).toBeVisible();
    const table = view.container.querySelector("table")!;
    expect(
      Array.from(table.tBodies[0]!.rows, (row) => ({
        id: row.querySelector("td small")?.textContent,
        role: row.cells[1]?.textContent,
        status: row.cells[2]?.textContent,
        selected: row.getAttribute("aria-selected") === "true",
      })),
    ).toEqual(
      nodes.slice(first).map((n) => ({
        id: n.id,
        role: n.role ?? n.kind,
        status: n.executionState,
        selected: n.id === "worker",
      })),
    );
    if (root === "worker") expect(table.innerText).toContain("idle");
    await view.getByRole("button", { name: "Пространство", exact: true }).click();
    await expect.element(space).toBeVisible();
    await expect.element(view.getByTestId("office-commit")).toHaveTextContent("13");
  },
);

it.each([1, 4, 10])(
  "replays the same authorized cuts at %sx in the historical workspace",
  async (speed) => {
    await using view = await render(<Replay root="guardian" view="table" />);
    const marker = view.getByTestId("office-commit");
    await expect.element(marker).toHaveTextContent("13");
    await view.getByRole("button", { name: "История", exact: true }).click();
    const selector = view.getByRole("combobox", { name: /^Скорость/ });
    await expect.element(selector).toBeVisible();
    const select = selector.element() as HTMLSelectElement;
    await act(() => {
      select.value = String(speed);
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(select.value).toBe(String(speed));
    await expect.element(view.getByRole("button", { name: "10", exact: true })).toBeVisible();
    const cuts: number[] = [];
    const observed = marker.element();
    const observer = new MutationObserver(() => {
      const text = observed.textContent ?? "";
      if (/^\d+$/.test(text) && cuts.at(-1) !== Number(text)) cuts.push(Number(text));
    });
    observer.observe(observed, { subtree: true, characterData: true, childList: true });
    try {
      await view.getByRole("button", { name: "Воспроизвести выборку", exact: true }).click();
      await expect.poll(() => cuts, { timeout: 3500 }).toEqual([10, 13]);
    } finally {
      observer.disconnect();
    }
  },
);

it("wraps native event names and identifiers without widening a mobile history page", async () => {
  const original = { width: window.innerWidth, height: window.innerHeight };
  await using _size = {
    [Symbol.asyncDispose]: () => browser.viewport(original.width, original.height),
  };
  await browser.viewport(390, 844);
  await using view = await render(<Replay root="guardian" view="table" />);
  await expect.element(view.getByTestId("office-commit")).toHaveTextContent("13");
  await view.getByRole("button", { name: "История", exact: true }).click();
  await expect.element(view.getByRole("button", { name: "10", exact: true })).toBeVisible();
  const main = view.container.querySelector("main")!;
  const events = main.querySelector<HTMLOListElement>("ol[aria-label='События выборки']")!;
  const cuts = view.getByRole("list", { name: "События выборки" }).getByRole("button").elements();
  expect(cuts.map((button) => button.textContent)).toEqual(["10", "13"]);
  expect(events.innerText).toContain("Обновлены данные организации");
  expect(events.innerText).not.toContain("entity.changed");
  expect(events.innerText).not.toContain("worker.");
  await view.getByText("Реквизиты события", { exact: true }).first().click();
  expect(events.innerText).toContain("entity.changed");
  expect(events.innerText).toContain("worker." + "x".repeat(139));
  expect(events.textContent).toContain("worker." + "x".repeat(139));
  expect(main.scrollWidth).toBeLessThanOrEqual(main.clientWidth + 1);
  expect(events.scrollWidth).toBeLessThanOrEqual(events.clientWidth + 1);
});

function mockPointBoard(source: "new" | "earlier" | "exact" = "new") {
  const writes: string[] = [];
  const page = { nextCursor: null, hasMore: false };
  const digest = "sha256:" + "a".repeat(64);
  const scope = { organizationId: "org", branchId: "main", rootId: null, extent: "subtree" };
  const point = {
    id: "point",
    digest,
    scope,
    readPoint: { branchId: "main", commitSeq: 13, branchRevision: 13 },
    completeness: "complete",
    closure: { domain: "complete", workspace: "complete" },
    continuations: ["portable"],
    blockingReasons: [],
    createdAt: null,
  };
  const branch = {
    id: "main",
    name: "Редакция",
    organizationId: "org",
    executionState: "paused",
    activationGeneration: 1,
    policyRevision: 1,
    parentBranchId: null,
  };
  const read = async (
    op: string,
    input: Parameters<typeof readHistorical>[1] & { requestId?: string },
  ) => {
    const readPoint = {
      branchId: "main",
      commitSeq: input.readPoint?.commitSeq ?? 13,
      branchRevision: 13,
    };
    if (op === "capabilities.get")
      return {
        readPoint,
        data: {
          availableOperations: [
            "organization.get",
            "branches.list",
            "checkpoints.list",
            "checkpoint.create",
            "branch.fork",
          ],
          allowedModelIds: [],
          serverEpoch: "test",
          grantEpoch: 1,
          bindingEpoch: 1,
          policyRevision: 1,
        },
      };
    if (op === "branches.list") return { readPoint, page, data: { items: [branch] } };
    if (op === "checkpoints.list") {
      const available = [
        { ...point, id: "child", scope: { ...scope, rootId: "guardian" } },
        { ...point, id: "incomplete", completeness: "partial" },
        { ...point, id: "blocked", blockingReasons: ["effect"] },
        {
          ...point,
          id: "earlier",
          readPoint: { ...point.readPoint, commitSeq: 9, branchRevision: 9 },
        },
        ...(source === "exact" ? [point] : []),
      ];
      return {
        readPoint,
        page,
        data: { items: source === "new" ? (writes.length ? [point] : []) : available },
      };
    }
    if (op === "branch.fork" || op === "checkpoint.create") {
      writes.push(op);
      const fork = op === "branch.fork";
      return {
        requestId: input.requestId,
        operationId: "operation-" + writes.length,
        intentDigest: digest,
        commitSeq: 13 + writes.length,
        audit: { operation: op, channel: "office" },
        ...(source === "new"
          ? {
              status: "succeeded",
              resultRef: {
                kind: fork ? "branch" : "checkpoint",
                id: fork ? "copy" : "point",
                scope,
              },
            }
          : {
              status: "rejected",
              error: {
                code: "CHECKPOINT_INCOMPLETE",
                detail:
                  "This historical cut has no witnessed quiet runtime and workspace boundary.",
              },
            }),
      };
    }
    return readHistorical(op, input);
  };
  vi.mocked(officeClient).mockReturnValue(read as Call);
  const board = (cut?: number) => (
    <OfficePage
      organization="org"
      location={{ branch: "main", view: "table", ...(cut ? { cut } : {}) }}
      open={vi.fn()}
    />
  );
  return { board, writes, digest };
}

it.each(["live", "historical"])(
  "shows one complete checkpoint and fork receipt on the %s board",
  async (mode) => {
    const { board, writes, digest } = mockPointBoard();
    try {
      await using view = await render(board(mode === "live" ? undefined : 13));
      await view.getByRole("button", { name: "Ветви", exact: true }).click();
      await view.getByRole("button", { name: "Создать точку выбранного среза" }).click();
      await view.getByLabelText("label", { exact: true }).fill("Исходный текст");
      for (const step of [1, 2]) {
        if (step === 2) {
          await view.getByRole("button", { name: "Создать приостановленную ветвь" }).click();
          await view
            .getByRole("textbox", { name: "Название", exact: true })
            .fill("Пробная редакция");
        }
        await view.getByRole("button", { name: "Проверить команду" }).click();
        const confirmation = view.container.querySelector<HTMLElement>("section.so-confirm")!;
        expect(confirmation.innerText).toContain("Ревизия политики");
        expect(confirmation.innerText).not.toContain("policyRevision");
        await view.getByText("Реквизиты команды", { exact: true }).click();
        expect(confirmation.innerText).toContain("Ожидаемое состояние");
        await view.getByRole("button", { name: "Подтвердить" }).click();
        const status = view.getByRole("status", { name: "Квитанция", exact: true });
        await expect.element(status).toBeVisible();
        const rendered = status.element().querySelector("dl")!.innerText;
        expect(rendered).toContain("operation-" + step);
        expect(rendered).toContain(digest);
        expect(rendered).toContain(step === 1 ? "point" : "copy");
        expect(view.container.querySelectorAll("section.so-receipt")).toHaveLength(1);
      }
      expect(writes).toEqual(["checkpoint.create", "branch.fork"]);
      await view.rerender(board(12));
      await expect.element(view.getByTestId("office-commit")).toHaveTextContent("12");
      await expect
        .element(view.getByRole("status", { name: "Квитанция", exact: true }))
        .not.toBeInTheDocument();
    } finally {
      vi.mocked(officeClient).mockReset();
    }
  },
);

it.each(["earlier", "exact"] as const)(
  "explains incomplete workspace history and only selects an authorized %s point on request",
  async (source) => {
    const { board, writes } = mockPointBoard(source);
    try {
      await using view = await render(board(13));
      await view.getByRole("button", { name: "Ветви", exact: true }).click();
      await view.getByRole("button", { name: "Создать точку выбранного среза" }).click();
      await view.getByRole("button", { name: "Проверить команду" }).click();
      await view.getByRole("button", { name: "Подтвердить" }).click();
      const receipt = view.getByRole("status", { name: "Квитанция", exact: true });
      await expect.element(receipt).toBeVisible();
      const visible = (receipt.element() as HTMLElement).innerText;
      expect(visible).toContain("Контрольная точка не создана");
      expect(visible).toContain("CHECKPOINT_INCOMPLETE");
      expect(visible).not.toContain("This historical cut");
      await view.getByText("Причина отказа · CHECKPOINT_INCOMPLETE", { exact: true }).click();
      expect((receipt.element() as HTMLElement).innerText).toContain("This historical cut");
      const chosen = view.getByRole("combobox", { name: /^Сохранённая точка/ });
      expect((chosen.element() as HTMLSelectElement).value).toBe("");
      const exact = source === "exact";
      await view
        .getByRole("button", { name: "Выбрать точку среза " + (exact ? 13 : 9), exact: true })
        .click();
      expect((chosen.element() as HTMLSelectElement).value).toBe(exact ? "point" : "earlier");
      await expect.element(view.getByTestId("office-commit")).toHaveTextContent("13");
      if (!exact)
        await expect.element(view.getByText(/Для новой ветви выбран другой срез/)).toBeVisible();
      await expect
        .element(view.getByRole("button", { name: "Создать приостановленную ветвь" }))
        .toBeVisible();
      expect(writes).toEqual(["checkpoint.create"]);
    } finally {
      vi.mocked(officeClient).mockReset();
    }
  },
);

it("keeps the stop control operable while a 10× replay waits for the next authorized cut", async () => {
  const gate = Promise.withResolvers<void>();
  const requested: number[] = [];
  const read = async (op: string, input: Parameters<typeof readHistorical>[1]) => {
    const seq = input.readPoint.commitSeq ?? 13;
    if (op === "organization.get") {
      requested.push(seq);
      if (seq === 9) await gate.promise;
    }
    const response = await readHistorical(op, input);
    if (op !== "events.read") return response;
    const events = [7, 8, 9, 13]
      .filter((n) => n <= seq)
      .map((n) => ({
        id: "cut-" + n,
        branchId: "main",
        commitSeq: n,
        type: "entity.changed",
        subjectId: "worker",
      }));
    return { ...response, data: { headCommitSeq: seq, deliveredThroughCommitSeq: seq, events } };
  };
  vi.mocked(officeClient).mockReturnValue(read as Call);
  try {
    await using view = await render(<Replay root="guardian" view="table" />);
    const marker = view.getByTestId("office-commit");
    await expect.element(marker).toHaveTextContent("13");
    await view.getByRole("button", { name: "История", exact: true }).click();
    await expect.element(view.getByRole("button", { name: "7", exact: true })).toBeVisible();
    const select = view.getByRole("combobox", { name: /^Скорость/ }).element() as HTMLSelectElement;
    await act(() => {
      select.value = "10";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    const start = view.getByRole("button", { name: "Воспроизвести выборку", exact: true });
    const original = start.element();
    await start.click();
    await expect.poll(() => requested, { timeout: 3500 }).toEqual([13, 7, 8, 9]);
    expect(original.isConnected).toBe(true);
    const stop = view.getByRole("button", { name: "Остановить воспроизведение", exact: true });
    expect(stop.element()).toBe(original);
    await stop.click();
    gate.resolve();
    await expect.element(marker).toHaveTextContent("9");
    await expect.element(start).toBeEnabled();
    await new Promise((resolve) => setTimeout(resolve, 250));
    expect(requested).toEqual([13, 7, 8, 9]);
  } finally {
    gate.resolve();
    vi.mocked(officeClient).mockReset();
  }
});

it.each([undefined, 13])(
  "uses a stale event page to refresh live coverage without inventing a projection at cut %s",
  async (cut) => {
    let head = 100;
    const delayed = Promise.withResolvers<void>();
    const feeds: Array<{ cursor: () => FeedCursor; signal: (event: Signal) => void }> = [];
    const requests: number[] = [];
    const read = async (op: string, input: Parameters<typeof readHistorical>[1]) => {
      const commitSeq = input.readPoint.commitSeq ?? head;
      if (op === "organization.get") {
        requests.push(commitSeq);
        if (head === 147) await delayed.promise;
      }
      return readHistorical(op, { ...input, readPoint: { commitSeq } });
    };
    vi.mocked(officeClient).mockReturnValue(read as Call);
    vi.mocked(officeObserver).mockReturnValue((cursor, signal) => {
      const subscription = { cursor, signal };
      feeds.push(subscription);
      return () => {
        feeds.splice(feeds.indexOf(subscription), 1);
      };
    });
    try {
      const location: Location = {
        branch: "main",
        view: "table",
        ...(cut === undefined ? {} : { cut }),
      };
      await using view = await render(
        <OfficePage organization="org" location={location} open={vi.fn()} />,
      );
      const marker = view.getByTestId("office-commit");
      await expect.element(marker).toHaveTextContent(String(cut ?? 100));
      expect(feeds).toHaveLength(1);
      const feed = feeds[0]!;
      const initialReads = requests.length;
      const history = { available: true, firstCommitSeq: 1, lastCommitSeq: 145 };
      head = 147;
      await act(async () => feed.signal(pageSignal(18, 75, history)));
      expect(requests).toHaveLength(initialReads + 1);
      expect(requests.at(-1)).toBe(cut ?? 147);
      expect(feed.cursor().afterCommitSeq).toBe(100);
      await expect.element(marker).toHaveTextContent(String(cut ?? 100));
      await act(async () => delayed.resolve());
      await expect.poll(() => feed.cursor().afterCommitSeq).toBe(147);
      await expect.element(marker).toHaveTextContent(String(cut ?? 147));
      await act(async () => feed.signal(pageSignal(39, 75, history)));
      expect(requests).toHaveLength(initialReads + 1);
      expect(feeds).toEqual([feed]);
    } finally {
      delayed.resolve();
      vi.mocked(officeObserver).mockReset();
      vi.mocked(officeClient).mockReset();
    }
  },
);

it("retains scoped path labels only for the same graph revision and reading authority", async () => {
  let head = 20;
  let revision = 4;
  let epoch = 1;
  let notify: (event: Signal) => void = () => {};
  const reads: number[] = [];
  const read = async (
    op: string,
    input: Parameters<typeof readHistorical>[1] & { args: { entityId?: string } },
  ) => {
    const commitSeq = input.readPoint.commitSeq ?? head;
    const readPoint = { branchId: "main", commitSeq, branchRevision: revision };
    if (op === "entity.get") {
      reads.push(commitSeq);
      const entity = nodes.find((row) => row.id === input.args.entityId)!;
      return { readPoint, data: { entity: { ...entity, title: entity.title + revision } } };
    }
    if (op === "capabilities.get") {
      return {
        readPoint,
        data: {
          availableOperations: ["organization.get", "entity.get", "organization.create"],
          serverEpoch: "test",
          grantEpoch: epoch,
          bindingEpoch: 1,
        },
      };
    }
    return { ...(await readHistorical(op, input)), readPoint };
  };
  vi.mocked(officeClient).mockReturnValue(read as Call);
  vi.mocked(officeObserver).mockReturnValue((_, signal) => {
    notify = signal;
    return () => {};
  });
  try {
    await using view = await render(
      <OfficePage
        organization="org"
        location={{ branch: "main", root: "guardian", view: "table" }}
        open={vi.fn()}
      />,
    );
    const nav = view.getByRole("navigation", { name: "Область" });
    await expect.element(nav).toHaveTextContent("Советник4");
    expect(reads).toEqual([20, 20, 20]);
    const refresh = async () => {
      head++;
      await act(() => notify({ kind: "committed", through: head }));
      await expect.element(view.getByTestId("office-commit")).toHaveTextContent(String(head));
    };
    await refresh();
    expect(reads).toEqual([20, 20, 20]);
    revision++;
    await refresh();
    await expect.element(nav).toHaveTextContent("Советник5");
    epoch++;
    await refresh();
    await expect.poll(() => reads).toEqual([20, 20, 20, 22, 22, 22, 23, 23, 23]);
  } finally {
    vi.mocked(officeObserver).mockReset();
    vi.mocked(officeClient).mockReset();
  }
});
