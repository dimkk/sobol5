// @effect-diagnostics nodeBuiltinImport:off
import { createHash } from "node:crypto";
import { readFileSync, lstatSync } from "node:fs";
import { isAbsolute, join } from "node:path";
import { sobolTools } from "@t3tools/contracts/sobol-office";
import type { AcpRegistrySettings } from "../settings.ts";
import type { AcpAdapterV2Flavor } from "@t3tools/provider-acp/server/adapter";

export const hermesRelease = "0d1146454c1f98757ec420f14ab480c29dc8367e";

// Trust only the launcher installed beside the host. A local ACP command, a
// claimed agentInfo.name or a per-provider environment override cannot opt in.
export function managedHermes(
  instanceId: string,
  settings: Pick<AcpRegistrySettings, "source" | "commandPath" | "commandArgs">,
  root = process.env.SOBOL_HERMES_ROOT,
) {
  if (instanceId !== "sobol-hermes" || settings.source !== "local" || !root || !isAbsolute(root))
    return undefined;
  const python = join(root, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  const shim = join(root, "sobol_hermes.py");
  if (settings.commandPath !== python || settings.commandArgs.length !== 3 ||
      settings.commandArgs[0] !== "-I" || settings.commandArgs[1] !== "-B" ||
      settings.commandArgs[2] !== shim) return undefined;
  return installedHermesProfile(root);
}

export function installedHermesProfile(root = process.env.SOBOL_HERMES_ROOT):
  { profileDigest: string; model: string; effort: string } | undefined {
  if (!root || !isAbsolute(root)) return undefined;
  const shim = join(root, "sobol_hermes.py");
  try {
    const dir = lstatSync(root);
    if (!dir.isDirectory() || (process.getuid &&
        ((dir.mode & 0o077) !== 0 || dir.uid !== process.getuid()))) return undefined;
    const digest = (path: string) => createHash("sha256").update(readFileSync(path)).digest("hex");
    const release = JSON.parse(readFileSync(join(root, "release.json"), "utf8"));
    const profilePath = join(root, "profile.json");
    if (release.commit !== hermesRelease || release.shim !== digest(shim) ||
        release.profile !== digest(profilePath)) return undefined;
    const profile = JSON.parse(readFileSync(profilePath, "utf8"));
    if (typeof profile.model !== "string" || !profile.model || typeof profile.endpoint !== "string" ||
        !/^http:\/\/127\.0\.0\.1:[1-9]\d{0,4}\/v1\/chat\/completions$/.test(profile.endpoint) ||
        !["none", "low", "medium", "high"].includes(profile.effort)) return undefined;
    return { profileDigest: release.profile, model: profile.model, effort: profile.effort };
  } catch {
    return undefined;
  }
}

export function hermesToolNames(managedWorkPlan = false): string[] {
  return [
    ...sobolTools.map(({ name }) => name),
    ...(managedWorkPlan ? ["record_work_plan", "read_workspace", "write_result"] : []),
  ];
}

// Pin the installation at T3 thread creation. These options are owned by the
// managed adapter, never forwarded to an arbitrary ACP config endpoint.
export function hermesSelectionOptions(profile: NonNullable<ReturnType<typeof installedHermesProfile>>) {
  return [
    { id: "effort", value: profile.effort },
    { id: "sobolProfileDigest", value: profile.profileDigest },
  ];
}

export function hermesBinding(
  provider: NonNullable<ReturnType<typeof managedHermes>>,
): NonNullable<AcpAdapterV2Flavor["sobolPromptMeta"]> {
  return (turn, nativeSession, session) => {
    const grant = turn.sobolPhysicalGrant;
    const pinned = hermesSelectionOptions(provider);
    const supplied = turn.modelSelection.options ?? [];
    if (!grant || grant.workerCapture || !session?.nativeAdmissionEndpoint || session.threadId !== turn.threadId ||
        session.providerInstanceId !== "sobol-hermes" ||
        turn.modelSelection.instanceId !== session.providerInstanceId ||
        pinned.length !== supplied.length ||
        !pinned.every(pin => supplied.some(option => option.id === pin.id && option.value === pin.value)) ||
        turn.modelSelection.model !== provider.model ||
        turn.providerThread.nativeThreadRef?.strength !== "strong" ||
        turn.providerThread.nativeThreadRef.nativeId !== nativeSession ||
        !/^Bearer [A-Za-z0-9_-]{32,128}$/.test(session.authorizationHeader))
      throw new Error("Missing or stale managed Hermes work order");
    const url = new URL(session.nativeAdmissionEndpoint);
    if (url.protocol !== "http:" || !["127.0.0.1", "[::1]"].includes(url.hostname) ||
        !url.port || url.href !== url.origin + "/api/sobol/v1/admit" ||
        session.endpoint !== url.origin + "/mcp")
      throw new Error("Missing local Office authority");
    return {
      sobol: {
        ...grant,
        ...provider,
        nativeSession,
        turnAttempt: turn.attemptId,
        thread: turn.threadId,
        endpoint: url.href,
        mcpAuthorization: session.authorizationHeader,
        tools: hermesToolNames(),
      },
    };
  };
}
