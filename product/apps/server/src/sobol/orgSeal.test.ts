import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { verifyWorkspaceSeal } from "./orgSeal.ts";
test("seal requires the host's exact private frozen-worker receipt", () => {
  const dir = mkdtempSync(join(tmpdir(), "org-seal-"));
  try {
    const command = {
      op: "seal",
      branch: "base",
      request: "request",
      expected: 3,
      observedWorker: "1".repeat(64),
      generation: 1,
      ref: { kind: "workspace-tree", oid: "a".repeat(40) },
    };
    const name = createHash("sha256")
      .update(JSON.stringify([command.branch, command.request]))
      .digest("hex");
    const file = join(dir, name + ".json");
    const receipt = {
      schema: "sobol.host-seal.v1",
      frozenDigest: "f".repeat(64),
      command,
    };
    assert.throws(() => verifyWorkspaceSeal(command, dir));
    writeFileSync(file, JSON.stringify(receipt), { mode: 0o600 });
    verifyWorkspaceSeal(command, dir);
    assert.throws(() => verifyWorkspaceSeal({ ...command, expected: 4 }, dir));
    chmodSync(file, 0o644);
    assert.throws(() => verifyWorkspaceSeal(command, dir));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
