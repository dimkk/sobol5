import { indexOffice, visibleMembers } from "./organization";
import { describe, expect, it } from "vite-plus/test";
import { ancestry, officeSearch, rooms, type Entity } from "./model";
import { buildScene, floorPoint, project } from "./scene";

function entity(id: string, parentId: string | null = null): Entity {
  return {
    id,
    parentId,
    originId: id,
    kind: "matryoshka",
    title: id,
    role: "worker",
    executionState: "idle",
    stateEvidenceRef: null,
    modelId: null,
    runtimeId: null,
    nativeSessionId: null,
    activeWorkOrderId: null,
  };
}
describe("canonical Office projection", () => {
  it("retains self extent only for an explicit valid root", () => {
    expect(officeSearch({ branch: "b", root: "work-1", extent: "self" })).toEqual({
      branch: "b",
      root: "work-1",
      extent: "self",
    });
    expect(officeSearch({ branch: "b", extent: "self" })).toEqual({ branch: "b" });
    expect(officeSearch({ root: "work-1", extent: "other" })).toEqual({ root: "work-1" });
  });
  it.each([1, 4, 9, 10, 20, 100, 300, 500])(
    "gives %d inactive identities distinct non-overlapping workstations",
    (count) => {
      const input = Array.from({ length: count }, (_, i) => entity("m-" + i));
      const a = buildScene(input),
        b = buildScene([...input].reverse());
      expect(a.positions).toEqual(b.positions);
      expect(a.instances).toEqual(b.instances);
      expect(a.positions.map((p) => p.id).sort()).toEqual(input.map((e) => e.id).sort());
      expect(a.instances.length).toBeGreaterThan(count * 9);
      const overlap = a.positions.some((left, i) =>
        a.positions
          .slice(i + 1)
          .some((right) => Math.abs(left.x - right.x) < 3.12 && Math.abs(left.z - right.z) < 2.64),
      );
      expect(overlap).toBe(false);
      if (count === 10)
        expect(rooms(input.map((e) => e.id))[9]).not.toMatchObject({
          x: a.positions[0]!.x,
          z: a.positions[0]!.z,
        });
    },
  );
  it("preserves the full canonical path and stops at an unavailable parent", () => {
    const tree = Array.from({ length: 64 }, (_, i) =>
      entity("m-" + i, i === 0 ? null : "m-" + (i - 1)),
    );
    expect(ancestry(tree, "m-63").map((e) => e.id)).toEqual(tree.map((e) => e.id));
    expect(ancestry(tree.slice(60), "m-63").map((e) => e.id)).toEqual(
      tree.slice(60).map((e) => e.id),
    );
  });
  it("retains fixed cut zero, valid opaque entity IDs and rejects unsafe route fields", () => {
    expect(officeSearch({ cut: "0", selected: "m/a:b", view: "table" })).toEqual({
      cut: 0,
      selected: "m/a:b",
      view: "table",
    });
    expect(
      officeSearch({
        cut: Number.MAX_SAFE_INTEGER + 1,
        root: "<root>",
        branch: "",
        view: "script",
        grant: "owner",
      }),
    ).toEqual({});
  });
});

it("maps floor hits back to the same office location through a rotated camera", () => {
  for (const angle of [0, Math.PI / 4, Math.PI / 2, Math.PI, Math.PI * 1.7]) {
    const [x, y] = project(-3.5, 0, 12, angle);
    const picked = floorPoint(x, y, angle);
    expect(picked.x).toBeCloseTo(-3.5, 8);
    expect(picked.z).toBeCloseTo(12, 8);
  }
});

it("keeps an interior worker inside its recursive module while showing project roots and the advisor", () => {
  const org = { ...entity("org"), kind: "organization" as const, role: null };
  const module = { ...entity("module", "org"), kind: "organization" as const, role: null };
  const advisor = { ...entity("advisor", "org"), role: "advisor" as const };
  const worker = entity("worker", "module");
  const input = [org, module, advisor, worker];
  expect(visibleMembers(input, null, "advisor").map((e) => e.id)).toEqual([
    "org",
    "module",
    "advisor",
  ]);
  expect(visibleMembers(input, "module", "advisor").map((e) => e.id)).toEqual(["module", "worker"]);
});

it("filters by exact house, role, activity and visible work without guessing missing parents", () => {
  const branch = { ...entity("branch"), kind: "organization" as const, role: null };
  const sibling = { ...branch, id: "sibling" };
  const nested = { ...branch, id: "nested", parentId: branch.id };
  const specialist = {
    ...entity("agent", nested.id),
    title: "Специалист",
    activeWorkOrderId: "work",
  };
  const second = { ...specialist, id: "other", parentId: sibling.id };
  const order = { ...entity("work", specialist.id), kind: "order" as const, title: "Проверка" };
  const { matches, path } = indexOffice([branch, sibling, nested, specialist, second, order]);
  const filter = { house: "branch", role: "worker", state: "idle", text: "ПРОВЕРКА" };
  expect(matches(specialist, filter)).toBe(true);
  expect(matches(second, filter)).toBe(false);
  expect(matches(specialist, { ...filter, state: "running" })).toBe(false);
  expect(path(specialist).map((e) => e.id)).toEqual(["branch", "nested", "agent"]);
  expect(indexOffice([specialist]).matches(specialist, filter)).toBe(false);
  expect(indexOffice([entity("a", "b"), entity("b", "a")]).path(entity("a", "b"))).toHaveLength(2);
});
