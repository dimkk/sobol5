import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { checkRestoreObjects } from "./orgRestoreObjects.ts";

test("a live restore needs the exact Git tree and its portable snapshot anchor", async () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-git-root-"));
  try {
    const git = (args: string[], input = "") =>
      execFileSync("git", args, { cwd: dir, input, encoding: "utf8" }).trim();
    git(["init", "--bare", "-q"]);
    const oid = git(["mktree"]);
    const blob = git(["hash-object", "-w", "--stdin"], "data");
    const entity = { refs: [{ kind: "workspace-tree", oid }] };
    const digest = "e".repeat(64);
    const restore = { op: "restore", snapshot: { digest, entities: [entity] } };
    await checkRestoreObjects({ op: "put", entity }, dir);
    await assert.rejects(
      checkRestoreObjects(
        { op: "repin", ref: { kind: "workspace-tree", oid: blob } },
        dir,
      ),
    );
    await assert.rejects(checkRestoreObjects(restore, dir));
    git(["update-ref", "refs/sobol/checkpoints/" + digest + "/" + oid, oid]);
    await checkRestoreObjects(restore, dir);
    await assert.rejects(
      checkRestoreObjects(
        {
          ...restore,
          snapshot: { ...restore.snapshot, digest: "f".repeat(64) },
        },
        dir,
      ),
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("owner-referenced content survives a real prune and corrupt retention anchors fail closed", async () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-accepted-gc-"));
  try {
    const git = (args: string[], input = "") =>
      execFileSync("git", args, { cwd: dir, input, encoding: "utf8" }).trim();
    git(["init", "--bare", "-q"]);
    const first = git(["hash-object", "-w", "--stdin"], "accepted product");
    const other = git(["hash-object", "-w", "--stdin"], "discard me");
    const put = {
      op: "put",
      entity: { refs: [{ kind: "artifact", oid: first }] },
    };
    await Promise.all([
      checkRestoreObjects(put, dir),
      checkRestoreObjects(put, dir),
    ]);
    git(["gc", "--prune=now", "--quiet"]);
    assert.equal(git(["cat-file", "blob", first]), "accepted product");
    assert.throws(() => git(["cat-file", "-e", other]));
    const changed = git(["hash-object", "-w", "--stdin"], "changed");
    git(["update-ref", "refs/sobol/assets/" + first, changed]);
    await assert.rejects(checkRestoreObjects(put, dir));
    assert.equal(git(["rev-parse", "refs/sobol/assets/" + first]), changed);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
