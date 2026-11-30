import { createHash, randomBytes, randomUUID } from "node:crypto";
import { renameSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { sobolTools } from "@t3tools/contracts/sobol-office";
import { providerGrant } from "@t3tools/shared/sobolLaunchGrant";
import type { ProviderAdapterV2TurnInput } from "@t3tools/provider-core/server/ProviderAdapter";
import type { McpProviderSessionConfig } from "@t3tools/provider-core/server/mcpSession";

function writePrivate(home: string, name: string, value: unknown) {
  const tmp = join(home, ".office-" + randomUUID());
  try {
    writeFileSync(tmp, JSON.stringify(value), { mode: 0o600, flag: "wx" });
    renameSync(tmp, join(home, name));
  } finally {
    rmSync(tmp, { force: true });
  }
}

/** OpenCode applies this presentation to one existing, authenticated per-thread MCP registration. */
export function officeMcpRegistration(
  url: string,
  credential: string,
  grant: ProviderAdapterV2TurnInput["sobolPhysicalGrant"],
  codeMode: boolean,
) {
  return {
    type: "remote" as const,
    url,
    headers: { Authorization: credential },
    // Signed producer plans filter the direct catalog as each work phase starts.
    ...(grant ? { codemode: codeMode && !grant.managedWorkPlan && !grant.workerCapture } : {}),
    oauth: false as const,
  };
}

export function installOfficeCatalog(home: string) {
  writePrivate(home, "office-tools.json", sobolTools.map(({ name, description, inputSchema }) => ({ name, description, inputSchema })));
}

// Only the managed control process can read this directory. The retained worker has its own filesystem.
export function bindOfficeSession(
  instanceId: string,
  providerSessionId: string,
  threadId: string,
  nativeSessionId: string,
  session: McpProviderSessionConfig | undefined,
) {
  const grant = providerGrant(instanceId);
  if (!grant || grant.intent.officeMcp !== true) return false;
  const name = "office-session-" + createHash("sha256").update(nativeSessionId).digest("hex") + ".json";
  // Remove a stale credential before evaluating a replacement.
  rmSync(join(grant.runtimeHome, name), { force: true });
  if (!session) return true;
  const admit = new URL(process.env.SOBOL_T3_ADMIT_URL ?? "");
  const endpoint = new URL("/mcp", admit);
  if (admit.protocol !== "http:" || admit.hostname !== "127.0.0.1" || !admit.port ||
      admit.pathname !== "/api/sobol/v1/admit" || admit.search || admit.hash || admit.username || admit.password ||
      session.endpoint !== endpoint.href || session.providerInstanceId !== instanceId ||
      !session.providerSessionId || !providerSessionId || session.threadId !== threadId ||
      grant.intent.threadId !== threadId || !/^Bearer [A-Za-z0-9_-]{32,128}$/.test(session.authorizationHeader)) {
    throw new Error("Native Sobol MCP binding does not match active provider and work order");
  }
  writePrivate(grant.runtimeHome, name, {
    nativeSessionId, providerSessionId, instanceId, threadId, order: grant.order, generation: grant.generation,
    mcpCredentialId: session.providerSessionId, nonce: randomBytes(32).toString("hex"),
    endpoint: endpoint.href, authorization: session.authorizationHeader,
  });
  return true;
}
