import { createHash } from "node:crypto";
import {
  constants,
  closeSync,
  fstatSync,
  lstatSync,
  openSync,
  readFileSync,
} from "node:fs";
import { isAbsolute, join } from "node:path";

const record = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);
const refused = (): never => {
  throw new Error("invalid private provider launch grant");
};
const cpuModel = "qwen3-vl-2b-instruct-q4km";
function supportedModel(model: unknown): model is "inert" | "inert-alt" | typeof cpuModel {
  return model === "inert" || model === "inert-alt" || (model === cpuModel && process.env.SOBOL_LOCAL_MODEL===cpuModel);
}
const hash = (s: string) => createHash("sha256").update(s).digest("hex");
export function providerGrant(
  instance: string,
  directory = process.env.SOBOL_ORG_GRANTS_DIR,
) {
  if (directory === undefined) return undefined;
  if (
    !isAbsolute(directory) ||
    !process.getuid ||
    !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/.test(instance)
  )
    return refused();
  const dir = lstatSync(directory);
  if (
    !dir.isDirectory() ||
    dir.uid !== process.getuid() ||
    (dir.mode & 0o077) !== 0
  )
    return refused();
  const key = hash(instance),
    fd = openSync(
      join(directory, key + ".json"),
      constants.O_NOFOLLOW | constants.O_NONBLOCK | constants.O_RDONLY,
    );
  let data: unknown;
  try {
    const stat = fstatSync(fd);
    if (
      !stat.isFile() ||
      stat.uid !== process.getuid() ||
      stat.nlink !== 1 ||
      (stat.mode & 0o077) !== 0 ||
      stat.size > 65536
    )
      return refused();
    data = JSON.parse(readFileSync(fd, "utf8"));
  } finally {
    closeSync(fd);
  }
  if (
    !record(data) ||
    data.schema !== "sobol.provider-launch.v1" ||
    !record(data.intent) ||
    data.intent.providerInstanceId !== instance ||
    typeof data.workerToken !== "string" ||
    !/^[0-9a-f]{64}$/.test(data.workerToken) ||
    hash(data.workerToken) !== data.intent.credentialDigest ||
    typeof data.intent.workOrderId !== "string" ||
    !data.intent.workOrderId.startsWith("s5.") ||
    typeof data.intent.generation !== "number" ||
    !Number.isSafeInteger(data.intent.generation) ||
    data.intent.generation < 1 ||
    !supportedModel(data.model) ||
    typeof data.intent.fixtureUrl !== "string" ||
    !/^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/v1\/chat\/completions$/.test(
      data.intent.fixtureUrl,
    )
  )
    return refused();
  const home = join(directory, key + ".runtime");
  const h = lstatSync(home);
  if (!h.isDirectory() || h.uid !== process.getuid() || (h.mode & 0o077) !== 0)
    return refused();
  return {
    intent: data.intent,
    generation: data.intent.generation,
    order: data.intent.workOrderId,
    fixtureUrl: new URL(data.intent.fixtureUrl).href,
    model: data.model,
    provider: data.model===cpuModel ? "sobol-local" : "sobol-fixture",
    token: data.workerToken,
    workspaceReceipt: data.workspaceReceipt,
    homeDelivery: data.homeDelivery,
    runtimeHome: home,
  };
}

export interface SobolOfficeSession {
  readonly providerSessionId: string;
  readonly nativeSessionId: string;
  readonly workOrderId: string;
  readonly generation: number;
}

// The incoming selector and nonce only locate an existing private binding. All identity fields
// come from the managed launch grant, its session record, and the authenticated native registry.
export function resolveOfficeSession(
  thread: { threadId: string; providerInstanceId: string; providerSessionId: string },
  credential: string, proof: string, directory = process.env.SOBOL_ORG_GRANTS_DIR,
): SobolOfficeSession | undefined {
  const match = /^([A-Za-z0-9:_-]{1,256})\.([0-9a-f]{64})$/.exec(proof);
  if (!match) return undefined;
  try {
    const grant = providerGrant(thread.providerInstanceId, directory);
    if (!grant || grant.intent.officeMcp !== true || grant.intent.threadId !== thread.threadId) return undefined;
    const fd = openSync(join(grant.runtimeHome, "office-session-" + hash(match[1]!) + ".json"),
      constants.O_NOFOLLOW | constants.O_NONBLOCK | constants.O_RDONLY);
    let binding: unknown;
    try {
      const stat = fstatSync(fd);
      if (!stat.isFile() || stat.uid !== process.getuid!() || stat.nlink !== 1 ||
          (stat.mode & 0o077) !== 0 || stat.size <= 0 || stat.size > 8192) return undefined;
      binding = JSON.parse(readFileSync(fd, "utf8"));
    } finally {
      closeSync(fd);
    }
    if (!record(binding) || binding.nativeSessionId !== match[1] || binding.nonce !== match[2] ||
        binding.authorization !== "Bearer " + credential || binding.mcpCredentialId !== thread.providerSessionId ||
        binding.instanceId !== thread.providerInstanceId || binding.threadId !== thread.threadId ||
        binding.order !== grant.order || binding.generation !== grant.generation ||
        typeof binding.providerSessionId !== "string" || !binding.providerSessionId) return undefined;
    return { providerSessionId: binding.providerSessionId, nativeSessionId: match[1]!, workOrderId: grant.order, generation: grant.generation };
  } catch {
    return undefined;
  }
}
