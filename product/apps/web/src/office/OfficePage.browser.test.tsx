import { useState } from "react";
import { expect, it, vi } from "vite-plus/test";
import { act, render } from "../../test/render";
import OfficePage from "./OfficePage";
import type { Entity, Location } from "./model";

vi.mock("../state/environments", () => ({ usePrimaryEnvironmentId: () => "historical-test" }));
vi.mock("./native", () => ({
  useOfficePermissions: () => ({ read: true, operate: false }),
  officeObserver: () => () => () => {},
  officeClient: () => readHistorical,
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
            subjectId: "worker",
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
