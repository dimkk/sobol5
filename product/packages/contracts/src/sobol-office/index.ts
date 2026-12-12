import catalog from "./v1/mcp-tool-catalog.v1.json" with { type: "json" };
import wireTools from "./v1/mcp-tools.v1.json" with { type: "json" };
import resources from "./v1/resources.catalog.json" with { type: "json" };
import * as validators from "./generated/validators.mjs";
import type { SobolSignature, Request, Response, ResourceDescriptor, ResourcePayload, StreamMessage } from "./generated/types.ts";
import { checkRequest, checkResponse, checkEventPage, matchPoint } from "./semantics.mjs";
import { bounded, canonical, invalid, parseSobolJson, SobolContractError } from "./json.ts";

export { SOBOL_BYTE_LIMIT, parseSobolJson, SobolContractError } from "./json.ts";
export type { Scope, ReadPoint, Receipt, StreamMessage, ResourceDescriptor, ResourcePayload, Coverage } from "./generated/types.ts";
export type SobolOperation = keyof SobolSignature;
export type SobolInput<Op extends SobolOperation> = SobolSignature[Op]["input"];
export type SobolOutput<Op extends SobolOperation> = SobolSignature[Op]["output"];
type CatalogRow = Omit<(typeof catalog.operations)[number], "operation" | "kind"> & {
  readonly operation: SobolOperation;
  readonly kind: "query" | "mutation";
};
export const sobolOperations: ReadonlyArray<CatalogRow> = catalog.operations as CatalogRow[];
export const sobolResources = resources;
export interface SobolTool {
  readonly name: string;
  readonly description: string;
  readonly inputSchema: Record<string, unknown>;
  readonly outputSchema: Record<string, unknown>;
  readonly annotations: { readOnlyHint: boolean; idempotentHint: boolean; openWorldHint: boolean };
}
export const sobolTools: ReadonlyArray<SobolTool> = wireTools.tools;
const byOperation = new Map<string, CatalogRow>(sobolOperations.map((op) => [op.operation, op]));
const byTool = new Map(sobolOperations.map((op) => [op.mcpName, op.operation]));
export const sobolOperation = (name: string) => byOperation.get(name);
export const sobolOperationForTool = (name: string) => byTool.get(name);

type ValidatorName = keyof typeof validators;
function validate(name: ValidatorName, value: unknown) {
  if (!validators[name](value)) throw new SobolContractError("SCHEMA_INVALID", "Invalid " + name);
}
function schemaKey(operation: string, direction: "input" | "output"): ValidatorName {
  const row = sobolOperation(operation);
  if (!row) invalid("Unknown Sobol operation");
  const ref = direction === "input" ? row.inputSchemaRef : row.outputSchemaRef;
  return ref.slice(ref.lastIndexOf("/") + 1) as ValidatorName;
}

export function parseSobolInput<Op extends SobolOperation>(operation: Op, input: unknown): SobolInput<Op> {
  bounded(canonical({ operation, input }));
  validate(schemaKey(operation, "input"), input);
  checkRequest({ operation, input } as Request);
  return input as SobolInput<Op>;
}
export function parseSobolOutput<Op extends SobolOperation>(operation: Op, output: unknown): SobolOutput<Op> {
  bounded(canonical({ operation, output }));
  validate(schemaKey(operation, "output"), output);
  checkResponse({ operation, output } as Response);
  return output as SobolOutput<Op>;
}
export function canonicalSobolIntent<Op extends SobolOperation>(operation: Op, value: unknown): Uint8Array {
  const input = parseSobolInput(operation, value);
  if (sobolOperation(operation)?.kind !== "mutation") invalid("Queries do not create command intents");
  return new TextEncoder().encode(canonical({ schemaVersion: catalog.schemaVersion, operation, ...input }));
}
export function parseSobolStream(value: unknown): StreamMessage {
  bounded(canonical(value));
  validate("StreamMessage", value);
  const stream = value as StreamMessage;
  if (stream.kind === "events") {
    if (stream.readPoint.branchId !== stream.scope.branchId) throw new SobolContractError("READ_POINT_MISMATCH", "Stream snapshot belongs to a different branch");
    checkEventPage(stream.events, stream.scope.branchId, stream.deliveredThroughCommitSeq, stream.readPoint.commitSeq);
  }
  return stream;
}
export function encodeSobolResource(descriptor: ResourceDescriptor): string {
  validate("ResourceDescriptor", descriptor);
  matchPoint(descriptor.readPoint, descriptor.scope);
  const bytes = bounded(canonical(descriptor), 3072);
  const token = btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/u, "");
  return "sobol://v1/" + descriptor.kind + "/" + token;
}
export function decodeSobolResource(uri: string): ResourceDescriptor {
  bounded(uri);
  const match = /^sobol:\/\/v1\/([a-z]+)\/([A-Za-z0-9_-]+)$/u.exec(uri);
  if (!match) invalid("Malformed resource URI");
  const token = match[2]!;
  if (token.length > 4096) throw new SobolContractError("PAYLOAD_TOO_LARGE", "Resource descriptor exceeds 3072 bytes");
  let decoded: string;
  try {
    const bytes = Uint8Array.from(atob(token.replaceAll("-", "+").replaceAll("_", "/")), (c) => c.charCodeAt(0));
    decoded = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch { invalid("Malformed resource descriptor"); }
  const descriptor = parseSobolJson(decoded) as ResourceDescriptor;
  validate("ResourceDescriptor", descriptor);
  if (encodeSobolResource(descriptor) !== uri) invalid("Resource URI is not canonical");
  return descriptor;
}
export function parseSobolResourceRead(value: unknown): ResourceDescriptor {
  bounded(canonical(value));
  validate("ResourceReadInput", value);
  return decodeSobolResource((value as { uri: string }).uri);
}
export function parseSobolResourcePayload(value: unknown): ResourcePayload {
  bounded(canonical(value));
  validate("ResourcePayload", value);
  return value as ResourcePayload;
}

const wireNames = [
  "LegacyResourceReadInput", "LegacyResourceReadResult", "ModernResourceReadInput", "ModernResourceReadResult",
  "LegacyResourceSubscribeInput", "LegacyResourceSubscribeResult", "LegacyResourceUnsubscribeInput", "LegacyResourceUpdatedNotification",
  "ModernSubscriptionsListenInput", "ModernSubscriptionsAcknowledged", "ModernResourceUpdatedNotification", "ModernSubscriptionsComplete"
] as const satisfies ReadonlyArray<ValidatorName>;
export type SobolWireName = (typeof wireNames)[number];
export function parseSobolWire(name: SobolWireName, value: unknown): unknown {
  if (!wireNames.includes(name)) invalid("Unknown native resource profile");
  bounded(canonical(value, true));
  validate(name, value);
  if (name === "ModernResourceReadInput" || name === "LegacyResourceReadInput" || name === "LegacyResourceUnsubscribeInput") {
    decodeSobolResource((value as { uri: string }).uri);
  }
  if (name === "ModernSubscriptionsListenInput" || name === "LegacyResourceSubscribeInput") {
    const uris = name === "LegacyResourceSubscribeInput" ? [(value as {uri: string}).uri] :
      (value as { notifications: { resourceSubscriptions: string[] } }).notifications.resourceSubscriptions;
    for (const uri of uris) if (decodeSobolResource(uri).readPoint.mode !== "live") invalid("Historical immutable resources cannot be subscribed");
  }
  return value;
}

export type SobolStreamMessage = StreamMessage;
export const parseSobolStreamMessage = parseSobolStream;
export type { OwnerDirectory, OwnerOverview, OwnerProfile, OwnerProfileIntent } from "./owner.ts";
