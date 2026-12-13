// @effect-diagnostics nodeBuiltinImport:off
import { createHash } from "node:crypto";
import { readFileSync, lstatSync } from "node:fs";
import { isAbsolute, join } from "node:path";
import { sobolTools } from "@t3tools/contracts/sobol-office";
import type { AcpRegistrySettings } from "../settings.ts";
import type { AcpAdapterV2Flavor } from "@t3tools/provider-acp/server/adapter";

export const hermesRelease = "0d1146454c1f98757ec420f14ab480c29dc8367e";

type Profile = { profileDigest: string; shimDigest: string; model: string; effort: string };
const primary = "sobol-hermes";
const sha = (data: string | Buffer) => createHash("sha256").update(data).digest("hex");

function validRoute(model: unknown, effort: unknown) {
  return typeof model === "string" && /^[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,127}$/.test(model) &&
    typeof effort === "string" && ["none", "low", "medium", "high"].includes(effort);
}

// The root, interpreter, endpoint and resource limits are installation-owned.
// An alternative can change only its model and effort. The complete base pin
// is part of every alternative's identity, including in historical runs.
export function installedHermesProfiles(
  root = process.env.SOBOL_HERMES_ROOT,
  expected = process.env.SOBOL_HERMES_RELEASE_SHA256,
): ReadonlyMap<string, Profile> {
  const absent = new Map<string, Profile>();
  if (!root || !isAbsolute(root)) return absent;
  try {
    for (const name of ["", "sobol_hermes.py", "release.json", "profile.json"]) {
      const info = lstatSync(join(root, name));
      if (!(name ? info.isFile() : info.isDirectory()) || (process.getuid &&
          ((info.mode & 0o077) !== 0 || info.uid !== process.getuid()))) return absent;
    }
    const raw = readFileSync(join(root, "release.json"));
    const release = JSON.parse(raw.toString("utf8"));
    const bytes = readFileSync(join(root, "profile.json"));
    if ((expected !== undefined && sha(raw) !== expected) ||
        release.commit !== hermesRelease || release.shim !== sha(readFileSync(join(root, "sobol_hermes.py"))) ||
        release.profile !== sha(bytes)) return absent;
    const profile = JSON.parse(bytes.toString("utf8"));
    const endpoint = typeof profile.endpoint === "string" &&
      /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})\/v1\/chat\/completions$/.exec(profile.endpoint);
    if (!validRoute(profile.model, profile.effort) || !endpoint || Number(endpoint[1]) > 65535)
      return absent;
    const result = new Map<string, Profile>();
    result.set(primary, { profileDigest: release.profile, shimDigest: release.shim, model: profile.model, effort: profile.effort });
    if (release.profiles === undefined) return result;
    if (!expected || !Array.isArray(release.profiles) || !release.profiles.length || release.profiles.length > 15)
      return absent;
    for (const item of release.profiles) {
      if (!item || Object.keys(item).sort().join() !== "effort,model" || !validRoute(item.model, item.effort) ||
          (profile.model === item.model && profile.effort === item.effort)) return absent;
      const profileDigest = sha(JSON.stringify([release.profile, item.model, item.effort]));
      const id = primary + "-" + profileDigest.slice(0, 16);
      if (result.has(id)) return absent;
      result.set(id, { profileDigest, shimDigest: release.shim, model: item.model, effort: item.effort });
    }
    return result;
  } catch {
    return absent;
  }
}

export function installedHermesProfile(root = process.env.SOBOL_HERMES_ROOT) {
  return installedHermesProfiles(root).get(primary);
}

// A local ACP command or an agentInfo name alone cannot opt in.
export function managedHermes(
  instanceId: string,
  settings: Pick<AcpRegistrySettings, "source" | "commandPath" | "commandArgs">,
  root = process.env.SOBOL_HERMES_ROOT,
) {
  if (settings.source !== "local" || !root || !isAbsolute(root)) return undefined;
  const python = join(root, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  const args = ["-I", "-B", join(root, "sobol_hermes.py")];
  if (instanceId !== primary) args.push(instanceId);
  if (settings.commandPath !== python || settings.commandArgs.length !== args.length ||
      args.some((arg, index) => arg !== settings.commandArgs[index])) return undefined;
  const profile = installedHermesProfiles(root).get(instanceId);
  return profile && { ...profile, instanceId };
}

export function hermesToolNames(managedWorkPlan = false): string[] {
  return [
    ...sobolTools.map(({ name }) => name),
    ...(managedWorkPlan ? ["record_work_plan", "read_workspace", "write_result"] : []),
  ];
}

// Pin the installation at T3 thread creation. These options are owned by the
// managed adapter, never forwarded to an arbitrary ACP config endpoint.
export function hermesSelectionOptions(profile: Profile) {
  return [
    { id: "effort", value: profile.effort },
    { id: "sobolProfileDigest", value: profile.profileDigest },
    { id: "sobolShimDigest", value: profile.shimDigest },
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
        session.providerInstanceId !== provider.instanceId ||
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
