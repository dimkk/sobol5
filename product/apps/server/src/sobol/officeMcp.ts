import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import { McpSchema } from "effect/ai";
import type * as SqlClient from "effect/sql/SqlClient";
import {
  decodeSobolResource, parseSobolWire, type SobolOperation,
} from "@t3tools/contracts/sobol-office";
import * as Invocation from "../mcp/McpInvocationContext.ts";
import { officeTransportFailure } from "./officeIngress.ts";
import { officeRequest } from "./officeRuntime.ts";

const invalid = (message: string) => new McpSchema.InvalidParams({ message });
const internal = (message: string) => new McpSchema.InternalError({ message });
const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

type Caller = Parameters<typeof officeRequest>[1];
const currentCaller = (writes: boolean): Effect.Effect<Caller, McpSchema.InvalidParams> =>
  Effect.withFiber((fiber) => {
    // The native HTTP middleware authenticates each invocation. Sender headers, arguments
    // and resource locators are never used to construct an organization caller.
    const scope = Context.getOrUndefined(fiber.context, Invocation.McpInvocationContext);
    if (scope?.thread && scope.sobolOffice) return Effect.succeed<Caller>({
      channel: "mcp",
      threadId: scope.thread.threadId,
      ...scope.sobolOffice,
      providerInstanceId: scope.thread.providerInstanceId,
    });
    if (scope?.thread && !scope.thread.subagent) return Effect.succeed<Caller>({
      channel: "mcp", threadId: scope.thread.threadId, providerInstanceId: scope.thread.providerInstanceId,
      registryCredentialId: scope.thread.providerSessionId,
    });
    if (!scope?.client || scope.client.linked || (writes && scope.client.access === "read-only")) {
      return Effect.fail(invalid("FORBIDDEN"));
    }
    return Effect.succeed<Caller>({ channel: "mcp", sessionId: scope.client.sessionId });
  });

export const invokeSobolTool = (
  sql: SqlClient.SqlClient, operation: SobolOperation, writes: boolean, payload: unknown,
) => Effect.gen(function* () {
  const caller = yield* currentCaller(writes);
  const result = yield* officeRequest(sql, caller, operation, payload).pipe(
    Effect.mapError((error) => invalid(officeTransportFailure(error))),
  );
  const isError = record(result) && (result.error != null || ["rejected", "failed", "unknown"].includes(String(result.status)));
  const text = JSON.stringify(result);
  const response = new McpSchema.CallToolResult({
    structuredContent: result,
    content: [{ type: "text", text }],
    isError,
  });
  if (Buffer.byteLength(JSON.stringify(response)) > 65_536) {
    // Preserve a committed receipt and allow lookup/retry with its original request ID.
    const compact = new McpSchema.CallToolResult({
      structuredContent: result,
      content: [{ type: "text", text: operation }],
      isError,
    });
    if (Buffer.byteLength(JSON.stringify(compact)) > 65_536) return yield* internal("PAYLOAD_TOO_LARGE");
    return compact;
  }
  return response;
});

const subjectArgument = {
  state: null, attention: null, entity: "entityId", operation: "operationId", acceptance: "acceptanceId",
} as const;

export const readSobolResource = (sql: SqlClient.SqlClient, operation: SobolOperation, uri: string) =>
  Effect.gen(function* () {
    const caller = yield* currentCaller(false);
    const descriptor = yield* Effect.try({
      try: () => decodeSobolResource(uri), catch: () => invalid("INVALID_ARGUMENT"),
    });
    // Resolving descriptors for immutable artifacts and checkpoints requires a scoped lookup.
    if (!Object.hasOwn(subjectArgument, descriptor.kind)) return yield* invalid("UNSUPPORTED_CAPABILITY");
    const arg = subjectArgument[descriptor.kind as keyof typeof subjectArgument];
    const snapshot = yield* officeRequest(sql, caller, operation, {
      scope: descriptor.scope,
      readPoint: descriptor.readPoint,
      args: arg === null ? {} : { [arg]: descriptor.subjectId },
    }).pipe(Effect.mapError((error) => invalid(officeTransportFailure(error))));
    if (!record(snapshot) || snapshot.error != null) return yield* invalid("RESOURCE_UNAVAILABLE");
    const payload = { descriptor, kind: descriptor.kind, snapshot };
    yield* Effect.try({
      try: () => parseSobolWire("ResourcePayload", payload),
      catch: () => internal("INVALID_RESOURCE"),
    });
    const response = McpSchema.ReadResourceResult.make({
      contents: [{ uri, mimeType: "application/json", text: JSON.stringify(payload) }],
    });
    if (Buffer.byteLength(JSON.stringify(response)) > 65_536) return yield* internal("PAYLOAD_TOO_LARGE");
    return response;
  });
