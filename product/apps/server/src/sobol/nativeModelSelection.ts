import { createHash } from "node:crypto";
import type { ServerProvider } from "@t3tools/contracts";

// Measured source of the managed CLI. A change to its native tools or session
// adapter must invalidate the previous practical exam, even for the same model.
export const openCodeProductTree = "af68ff13c78672dc95772f48c3ca5af834c642ac";
export const openCodeManagedTools = ["recordPlan","shell","browser_screenshot","read_workspace","write_result"] as const;

// Only the installer issues these IDs. Dispatch also verifies the exact
// installation record, profile digest and launcher before model admission.
export const isHermesInstance = (id: unknown): id is `sobol-hermes${string}` =>
  typeof id === "string" && /^sobol-hermes(?:-[0-9a-f]{16})?$/.test(id);

export type NativeSelection = { readonly instanceId: string; readonly model: string };
type Inventory = Pick<ServerProvider, "instanceId" | "enabled" | "installed" | "status" | "availability" | "auth" | "modelsRetained" | "subProviders" | "updateRequiredModels" | "models">;

// The public ID is bounded and unambiguous even for two instances of the same driver
// or a model slug containing slash, whitespace or Unicode. Dispatch retains the real
// selection from T3; user-supplied text is never decoded into a provider target.
export function nativeSelectionId(selection: NativeSelection): string {
  return "t3." + createHash("sha256").update(JSON.stringify([selection.instanceId, selection.model])).digest("hex");
}

export function nativeSelectionCatalog(providers: readonly Inventory[]) {
  const catalog = new Map<string, NativeSelection>();
  for (const provider of providers) {
    if (!provider.enabled || !provider.installed || provider.status !== "ready"
      || provider.availability === "unavailable" || provider.auth.status === "unauthenticated"
      || provider.modelsRetained) continue;
    const offline = new Set(provider.subProviders?.filter(p => p.unavailableReason).map(p => p.name));
    const updateRequired = new Set(provider.updateRequiredModels?.map(m => m.slug));
    for (const model of provider.models) {
      if (offline.has(model.subProvider ?? "") || updateRequired.has(model.slug)) continue;
      const selection = { instanceId: provider.instanceId, model: model.slug };
      catalog.set(nativeSelectionId(selection), selection);
    }
  }
  return catalog;
}

export function matchesNativeGrant(
  configuredId: string, selection: NativeSelection, granted: NativeSelection | undefined,
): boolean {
  return granted !== undefined && granted.instanceId === selection.instanceId && granted.model === selection.model
    && nativeSelectionId(selection) === configuredId;
}
