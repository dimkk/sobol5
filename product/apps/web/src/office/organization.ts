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
  const present = new Set(people.map((e) => e.id));
  const roots = new Set(
    people.filter((e) => e.kind === "organization" && e.parentId === null).map((e) => e.id),
  );
  return people.filter(
    (e) =>
      e.id === advisorId ||
      e.parentId === null ||
      e.parentId === advisorId ||
      roots.has(e.parentId ?? "") ||
      !present.has(e.parentId),
  );
}

export type RosterFilter = {
  house: string;
  role: string;
  state: string;
  text: string;
};

export function indexOffice(entities: readonly Entity[]) {
  const byId = new Map(entities.map((entity) => [entity.id, entity]));
  function path(entity: Entity) {
    const seen = new Set<string>();
    const chain: Entity[] = [];
    let item: Entity | undefined = entity;
    while (item && !seen.has(item.id)) {
      seen.add(item.id);
      chain.push(item);
      item = item.parentId ? byId.get(item.parentId) : undefined;
    }
    return chain.reverse();
  }
  function matches(entity: Entity, { house, role, state, text }: RosterFilter) {
    if (state && entity.executionState !== state) return false;
    if (role && entity.role !== role) return false;
    if (house && !path(entity).some((part) => part.kind === "organization" && part.id === house))
      return false;
    const search = text.trim().toLocaleLowerCase();
    return (
      !search ||
      [
        entity.id,
        entity.title,
        entity.modelId,
        entity.nativeSessionId,
        entity.activeWorkOrderId && byId.get(entity.activeWorkOrderId)?.title,
      ].some((value) => value?.toLocaleLowerCase().includes(search))
    );
  }
  return { byId, path, matches };
}
