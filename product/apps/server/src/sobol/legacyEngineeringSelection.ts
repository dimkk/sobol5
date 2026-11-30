export const fixtureModel = "inert";
export const localModel = "qwen3-vl-2b-instruct-q4km";
export const localRepairModel = "qwen3-vl-4b-instruct-q4km";
export const pricingProfile = (model: string) => model === localModel || model === localRepairModel ? "local-open-weight-v1" : "local-inert-v1";
export const supportedFixtureModel = (value: unknown): value is "inert" | "inert-alt" | typeof localModel | typeof localRepairModel =>
  value === fixtureModel || value === "inert-alt" || value === localModel || value === localRepairModel;

/** Compatibility for previously issued loopback engineering intents. */
export function legacyEngineeringSelection(
  stored: string,
  native: string | null | undefined,
  organization: boolean,
): string | undefined {
  const local = process.env.SOBOL_LOCAL_MODEL;
  if (!organization) {
    if (native === "sobol-local/" + localRepairModel && local === localRepairModel
        && process.env.SOBOL_SCOPED_LINE_EDIT === "1" && process.env.SOBOL_ORG_GRANTS_DIR === undefined) {
      return localRepairModel;
    }
    if (native === "sobol-local/" + localModel && local === localModel) return localModel;
    return fixtureModel;
  }
  if (!supportedFixtureModel(stored) || stored === localRepairModel) return undefined;
  if (stored === localModel && local !== localModel) return undefined;
  return native === (stored === localModel ? "sobol-local/" : "sobol-fixture/") + stored
    ? stored : undefined;
}
