import { ownerRpc } from "./officeOwnerRpc.ts";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { sobolOperations, SobolContractError } from "@t3tools/contracts/sobol-office";
import { OfficeFault } from "./officeAuthority.ts";
import { officeRequest } from "./officeRuntime.ts";

export function dispatchOfficeRpc(
  sql: SqlClient.SqlClient,
  sessionId: string,
  kind: "query" | "mutation",
  payload: { readonly operation: string; readonly input: unknown },
) {
  if (payload.operation.startsWith("owner.")) return ownerRpc(sql, sessionId, kind, payload).pipe(Effect.mapError(officeTransportFailure));
  const row = sobolOperations.find((row) => row.operation === payload.operation && row.kind === kind);
  if (!row) return Effect.fail("INVALID_ARGUMENT");
  return officeRequest(sql, { channel: "office", sessionId }, row.operation, payload.input).pipe(
    Effect.mapError(officeTransportFailure),
  );
}

// SQL exceptions and parse traces can contain confidential input.
export function officeTransportFailure(failure: unknown): string {
  if (typeof failure === "object" && failure !== null && "_tag" in failure &&
      failure._tag === "UnknownError" && "cause" in failure && failure.cause !== failure) {
    return officeTransportFailure(failure.cause);
  }
  if (failure instanceof SobolContractError) {
    return failure.code === "SCHEMA_INVALID" ? "INVALID_ARGUMENT" : failure.code;
  }
  if (failure instanceof OfficeFault) return failure.code;
  const code = typeof failure === "string" ? failure
    : typeof failure === "object" && failure !== null && "code" in failure ? failure.code : null;
  switch (code) {
    case "INVALID_ARGUMENT":
    case "PAYLOAD_TOO_LARGE":
    case "FORBIDDEN":
    case "UNAUTHENTICATED":
    case "BINDING_STALE":
    case "UNSUPPORTED_CAPABILITY":
      return code;
    default:
      return "TEMPORARILY_UNAVAILABLE";
  }
}
