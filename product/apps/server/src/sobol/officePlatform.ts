// The SQLite generator also runs synchronously in the offline verifier. These
// primitives operate on the same bytes there and in the native T3 process.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { createHash, createHmac, randomBytes, randomUUID, timingSafeEqual } from "node:crypto";

export const newOfficeId = randomUUID;

export function officeDigestHex(bytes: string | Uint8Array): string {
  return createHash("sha256").update(bytes).digest("hex");
}

// A new process starts a new Office epoch and expires previous page cursors.
const cursorSecret = randomBytes(32);

export function signOfficeCursor(payload: string): string {
  return createHmac("sha256", cursorSecret).update(payload).digest("base64url");
}

export function validOfficeCursor(payload: string, mac: string): boolean {
  const expected = Buffer.from(signOfficeCursor(payload), "ascii");
  const actual = Buffer.from(mac, "utf8");
  return actual.byteLength === expected.byteLength && timingSafeEqual(actual, expected);
}
