import type { Entity } from "./model";

export function organizationLevel(entities: readonly Entity[], root: string | null): 1 | 2 | 3 {
  if (!root) return 1;
  const node = entities.find((e) => e.id === root);
  return node?.role === "worker" ? 3 : 2;
}
export function visibleMembers(
  entities: readonly Entity[],
  root: string | null,
  advisorId: string | null,
) {
  const people = entities.filter((e) => e.kind === "matryoshka" || e.kind === "organization");
  if (root) return people.filter((e) => e.id === root || e.parentId === root);
  const orgRoots = new Set(people.filter((e) => e.kind === "organization").map((e) => e.id));
  return people.filter(
    (e) =>
      e.id === advisorId ||
      e.kind === "organization" ||
      e.parentId === null ||
      e.parentId === advisorId ||
      orgRoots.has(e.parentId ?? "") ||
      !people.some((parent) => parent.id === e.parentId),
  );
}
