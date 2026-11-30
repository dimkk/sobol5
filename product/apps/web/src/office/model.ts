import type { SobolInput, SobolOutput, SobolOperation } from "@t3tools/contracts/sobol-office";
export type Scope = SobolInput<"organization.get">["scope"];
export type Snapshot = Extract<SobolOutput<"organization.get">, { data: unknown }>;
export type Entity = Snapshot["data"]["entities"][number];
export type Expected = SobolInput<"scope.pause">["expected"];
export type Receipt = Extract<SobolOutput<"operation.get">, { data: unknown }>["data"]["receipt"];
export type Call = <Op extends SobolOperation>(
  op: Op,
  input: SobolInput<Op>,
) => Promise<SobolOutput<Op>>;
export const validId = (v: unknown): v is string =>
  typeof v === "string" && /^[a-z0-9][a-z0-9._:/-]{0,191}$/i.test(v);
export type View = "space" | "graph" | "table";
export type Location = {
  branch?: string;
  root?: string;
  extent?: "self";
  selected?: string;
  cut?: number;
  view?: View;
};
export function officeSearch(raw: Record<string, unknown>): Location {
  const cut =
    typeof raw.cut === "number"
      ? raw.cut
      : typeof raw.cut === "string" && /^\d+$/.test(raw.cut)
        ? Number(raw.cut)
        : NaN;
  return {
    ...(validId(raw.branch) ? { branch: raw.branch } : {}),
    ...(validId(raw.root) ? { root: raw.root } : {}),
    ...(validId(raw.root) && raw.extent === "self" ? { extent: raw.extent } : {}),
    ...(validId(raw.selected) ? { selected: raw.selected } : {}),
    ...(Number.isSafeInteger(cut) && cut >= 0 ? { cut } : {}),
    ...(raw.view === "space" || raw.view === "graph" || raw.view === "table"
      ? { view: raw.view }
      : {}),
  };
}
export function checked<T extends { data: unknown } | { error: { code: string; detail: string } }>(
  response: T,
): Exclude<T, { error: unknown }> {
  if ("error" in response) throw Error(response.error.code + " · " + response.error.detail);
  return response as Exclude<T, { error: unknown }>;
}
export function ancestry(entities: readonly Entity[], id: string) {
  const byId = new Map(entities.map((e) => [e.id, e]));
  const visited = new Set<string>(),
    path: Entity[] = [];
  let current = byId.get(id);
  while (current && !visited.has(current.id)) {
    path.unshift(current);
    visited.add(current.id);
    current = current.parentId ? byId.get(current.parentId) : undefined;
  }
  return path;
}
export function rooms(ids: readonly string[]) {
  const ordered = [...ids].sort(),
    columns = Math.max(1, Math.ceil(Math.sqrt(ordered.length))),
    rows = Math.ceil(ordered.length / columns);
  return ordered.map((id, i) => ({
    id,
    x: 3.5 * ((i % columns) - (columns - 1) / 2),
    z: 3 * (Math.floor(i / columns) - (rows - 1) / 2),
  }));
}
