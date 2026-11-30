import { providerGrant } from "@t3tools/shared/sobolLaunchGrant";
import { createHash, timingSafeEqual } from "node:crypto";
import { constants, openSync, fstatSync, readFileSync, closeSync } from "node:fs";

const hash = /^[a-f0-9]{64}$/;
const id = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/;
export const digest = (value: string) => createHash("sha256").update(value).digest("hex");
export const isRecord = (x: unknown): x is Record<string, unknown> =>
  x !== null && typeof x === "object" && !Array.isArray(x);

function textField(x: unknown, pattern: RegExp) {
  if (typeof x !== "string" || !pattern.test(x)) throw new Error("invalid_sobol_intent");
  return x;
}

function integer(x: unknown, max = Number.MAX_SAFE_INTEGER) {
  if (typeof x !== "number" || !Number.isSafeInteger(x) || x < 1 || x > max)
    throw new Error("invalid_sobol_intent");
  return x;
}

export function readPrivateRecord(path: string | undefined): unknown {
  if (!path || !path.startsWith("/") || !process.getuid) throw new Error("missing_sobol_intent");
  const fd = openSync(path, constants.O_NOFOLLOW | constants.O_RDONLY | constants.O_NONBLOCK);
  try {
    const stat = fstatSync(fd);
    if (
      !stat.isFile() ||
      stat.uid !== process.getuid() ||
      (stat.mode & 0o077) !== 0 ||
      stat.size > 32768
    )
      throw new Error("invalid_sobol_intent_file");
    return JSON.parse(readFileSync(fd, "utf8"));
  } finally {
    closeSync(fd);
  }
}

export function readIntent(path = process.env.SOBOL_A1_INTENT) {
  return parseIntent(readPrivateRecord(path));
}

export function readProviderIntent(provider: string) {
  const scoped = providerGrant(provider);
  return scoped ? parseIntent(scoped.intent) : readIntent();
}

/** A configured provider credential remains mandatory on every turn in that process. */
export function readTurnIntent(provider: string, env: NodeJS.ProcessEnv = process.env) {
  if (env.SOBOL_A1_INTENT === undefined && env.SOBOL_ORG_GRANTS_DIR === undefined) return undefined;
  const scoped = providerGrant(provider, env.SOBOL_ORG_GRANTS_DIR);
  return scoped ? parseIntent(scoped.intent) : parseIntent(readPrivateRecord(env.SOBOL_A1_INTENT));
}

export function parseIntent(raw: unknown) {
  if (!isRecord(raw)) throw new Error("invalid_sobol_intent");
  const { allowedCommands } = raw;
  if (
    !Array.isArray(allowedCommands) ||
    allowedCommands.length > 32 ||
    !allowedCommands.every(
      (s): s is string =>
        typeof s === "string" && s.length > 0 && s.length <= 2048 && !s.includes("\0"),
    )
  )
    throw new Error("invalid_sobol_commands");
  const fixtureUrl = textField(
    raw.fixtureUrl,
    /^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/v1\/chat\/completions$/,
  );
  const browserUrl =
    raw.browserUrl === undefined
      ? undefined
      : textField(raw.browserUrl, /^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}\/$/);
  new URL(fixtureUrl); // Reject invalid TCP ports.
  if (browserUrl !== undefined) new URL(browserUrl);
  if (raw.visibleTranscript !== undefined && raw.visibleTranscript !== true)
    throw new Error("invalid_transcript_profile");
  if (raw.completionEnabled !== undefined && (raw.completionEnabled !== true || raw.planEnabled !== true))
    throw new Error("invalid_completion_profile");
  if (raw.planEnabled !== undefined && raw.planEnabled !== true)
    throw new Error("invalid_plan_profile");
  const intent = {
    commandId: textField(raw.commandId, id),
    workOrderId: textField(raw.workOrderId, /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/),
    threadId: textField(raw.threadId, id),
    providerInstanceId: textField(raw.providerInstanceId, id),
    generation: integer(raw.generation),
    workerId: textField(raw.workerId, hash),
    credentialDigest: textField(raw.credentialDigest, hash),
    criteriaDigest: textField(raw.criteriaDigest, hash),
    artifactDigest: textField(raw.artifactDigest, hash),
    fixtureUrl,
    ...(browserUrl === undefined ? {} : { browserUrl }),
    maxModelAttempts: integer(raw.maxModelAttempts, 1000),
    allowedCommands: [...new Set(allowedCommands)].sort(),
    ...(raw.visibleTranscript === true ? { visibleTranscript: true as const } : {}),
    ...(raw.planEnabled === true ? { planEnabled: true as const } : {}),
    ...(raw.completionEnabled === true ? { completionEnabled: true as const } : {}),
  };
  if (Object.keys(raw).some((k) => !Object.hasOwn(intent, k)))
    throw new Error("unknown_sobol_intent_field");
  return intent;
}

export type SobolIntent = ReturnType<typeof parseIntent>;
export interface SobolTurn {
  catalogSelectionAvailable?: boolean;
  physicalAdmissionSupported?: boolean;
  mcpFingerprint?: string | undefined;
  mcpCredentialId?: string | undefined;
  nativeMessageId?: string;
  t3ProviderSessionId?: string;
  model?: string;
  threadId: string;
  runId: string;
  attemptId: string;
  providerInstanceId: string;
  providerThreadId: string;
  driver: string;
  sessionID: string | null;
}

export function checkTurn(intent: SobolIntent, turn: SobolTurn) {
  if (
    turn.driver !== "opencode" ||
    !turn.sessionID ||
    turn.threadId !== intent.threadId ||
    turn.providerInstanceId !== intent.providerInstanceId
  )
    throw new Error("unbound_sobol_turn");
}

export function credentialMatches(header: string | undefined, expected: string) {
  const token = /^Bearer ([a-f0-9]{64})$/.exec(header ?? "")?.[1];
  return (
    !!token &&
    hash.test(expected) &&
    timingSafeEqual(Buffer.from(digest(token), "hex"), Buffer.from(expected, "hex"))
  );
}

export function validateTool(
  body: Record<string, unknown>,
  allowedCommands: readonly string[],
  browserUrl: string | null,
) {
  const input = body.input;
  if (!isRecord(input) || Object.keys(input).length !== 1) throw new Error("permission_denied");
  let value: string;
  if (
    body.tool === "shell" &&
    Object.hasOwn(input, "command") &&
    typeof input.command === "string" &&
    !input.command.startsWith("@sobol/replaceLine/v1/") &&
    allowedCommands.includes(input.command)
  ) {
    value = input.command;
  } else if (
    body.tool === "browser_screenshot" &&
    Object.hasOwn(input, "url") &&
    browserUrl !== null &&
    input.url === browserUrl
  ) {
    value = browserUrl;
  } else {
    throw new Error("permission_denied");
  }
  const invocationId = textField(body.invocationId, id);
  return { invocationId, actionDigest: digest(JSON.stringify([body.tool, value])) };
}
