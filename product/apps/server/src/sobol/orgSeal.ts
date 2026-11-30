import { createHash } from "node:crypto";
import { lstatSync } from "node:fs";
import { isAbsolute, join } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { isRecord, readPrivateRecord } from "./intent.ts";

export function verifyWorkspaceSeal(
  command: Record<string, unknown>,
  directory = process.env.SOBOL_ORG_SEALS_DIR,
) {
  if (!directory || !isAbsolute(directory) || !process.getuid)
    throw new Error("missing host seal attestation");
  const dir = lstatSync(directory);
  if (
    !dir.isDirectory() ||
    dir.uid !== process.getuid() ||
    (dir.mode & 0o077) !== 0
  )
    throw new Error("invalid host seal directory");
  const name =
    createHash("sha256")
      .update(JSON.stringify([command.branch, command.request]))
      .digest("hex") + ".json";
  const receipt = readPrivateRecord(join(directory, name));
  if (
    !isRecord(receipt) ||
    receipt.schema !== "sobol.host-seal.v1" ||
    typeof receipt.frozenDigest !== "string" ||
    !/^[a-f0-9]{64}$/.test(receipt.frozenDigest) ||
    !isDeepStrictEqual(command, receipt.command)
  )
    throw new Error("host freeze attestation mismatch");
}
