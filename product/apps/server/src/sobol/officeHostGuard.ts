import type { OrgQuery, OrgRow } from "./orgTime.ts";

type Result<T> = Generator<OrgQuery,T,OrgRow[]>;

// Standalone org databases from before the product migration have no portable
// production restore. If restore provenance exists without the activation
// migration, deny it. The read uses the same transaction as native admission.
export function* hostFenceReason(branch: string): Result<"source-retired" | "restore-not-activated" | null> {
  const schema = yield {sql:"SELECT name FROM sqlite_schema WHERE type='table' AND name IN ('sobol_host_retirements','sobol_control_restores','sobol_host_activations')",params:[]};
  const tables = new Set(schema.map(row=>row.name));
  if (tables.has("sobol_host_retirements")) {
    const retired = yield {sql:"SELECT 1 FROM sobol_host_retirements WHERE branch=?",params:[branch]};
    if (retired.length) return "source-retired";
  }
  if (tables.has("sobol_control_restores")) {
    const restored = yield {sql:"SELECT 1 FROM sobol_control_restores WHERE branch=?",params:[branch]};
    if (restored.length) {
      if (!tables.has("sobol_host_activations")) return "restore-not-activated";
      const activated = yield {sql:"SELECT 1 FROM sobol_host_activations WHERE branch=?",params:[branch]};
      if (!activated.length) return "restore-not-activated";
    }
  }
  return null;
}
