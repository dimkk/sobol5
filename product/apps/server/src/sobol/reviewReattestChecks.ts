import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { generateKeyPairSync } from "node:crypto";
import {
  writeFileSync,
  readFileSync,
  mkdirSync,
  mkdtempSync,
  rmSync,
} from "node:fs";
import { createPublicKey } from "node:crypto";
import { tmpdir } from "node:os";
import { join } from "node:path";
import * as Effect from "effect/Effect";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import { setup } from "./admissionTestFixture.ts";
import { canonical as graphCanonical, instanceId } from "./orgTime.ts";
import { orgSchema } from "./orgSchema.ts";
import { organizationCommand } from "./orgRuntime.ts";
import { submitReattestation } from "./reviewReattest.ts";
import { verifyFile } from "./verifyHistory.ts";
import { canonical, command, shaBytes } from "./reviewProof.ts";
import { DatabaseSync } from "node:sqlite";

export async function portableReviewChecks(
  dir: string,
  sourceGit: string,
  key: string,
  snapshot: Record<string, unknown>,
  selected: unknown,
  trusted: Set<string>,
) {
  const c = command(selected);
  const destination = join(dir, "receiver.sqlite"),
    git = join(dir, "receiver.git");
  execFileSync("git", ["init", "--bare", "-q", git]);
  const branch = "receiver";
  const transfer = {
    op: "transfer",
    branch: "publication",
    request: "publish-portable",
    expected: 0,
    from: branch,
    sourceAt: 0,
    key: c.result,
    decision: c.key,
  };
  const req = {
    ...c,
    op: "review.reattest",
    request: "reattest",
    branch,
    expected: 0,
    checkpoint: snapshot.digest,
  };
  const wrongKey = join(dir, "wrong.pem");
  writeFileSync(
    wrongKey,
    generateKeyPairSync("ed25519").publicKey.export({
      type: "spki",
      format: "pem",
    }),
  );
  await Effect.runPromise(
    Effect.gen(function* () {
      const sql = yield* setup;
      for (const ddl of orgSchema) yield* sql.unsafe(ddl);
      const org = (x: unknown) => organizationCommand(sql, x);
      yield* org({ op: "init", branch: "publication" });
      yield* org({
        op: "restore",
        branch,
        request: "restore-source",
        snapshot,
      });
      const transport = (raw: unknown, authority = key) =>
        submitReattestation(sql, raw, git, authority);
      assert.ok(yield* Effect.isFailure(org(transfer)));
      assert.ok(yield* Effect.isFailure(transport(req))); // Receiver's store initially has no objects.
      const ids = new Set<string>();
      for (const e of snapshot.entities as { refs: { oid: string }[] }[])
        for (const r of e.refs) ids.add(r.oid);
      for (const oid of ids) {
        const blob = execFileSync("git", [
          "--git-dir",
          sourceGit,
          "cat-file",
          "blob",
          oid,
        ]);
        assert.equal(
          execFileSync(
            "git",
            ["--git-dir", git, "hash-object", "-w", "--stdin"],
            { input: blob },
          )
            .toString()
            .trim(),
          oid,
        );
      }
      assert.ok(yield* Effect.isFailure(transport(req, wrongKey)));
      assert.ok(yield* Effect.isFailure(transport({ ...req, generation: 2 })));
      assert.ok(
        yield* Effect.isFailure(
          transport({ ...req, expectedPlanRevision: 99 }),
        ),
      );
      assert.ok(
        yield* Effect.isFailure(
          transport({ ...req, checkpoint: "a".repeat(64) }),
        ),
      );
      // A well-formed re-export can carry a foreign namespace. The signed issuer,
      // original placement and protected plan must still describe this exact subject.
      for (const role of ["order", "decision", "plan"] as const) {
        const altered = structuredClone(snapshot);
        const entities = altered.entities as { key: string; kind: string; origin: string }[];
        const entity = entities.find((entry) => {
          if (role === "order") return entry.key === c.order;
          if (role === "decision") return entry.key === c.key;
          return entry.kind === "plan" && entry.key.startsWith("n.");
        });
        assert.ok(entity);
        entity.origin = instanceId("ab".repeat(16), entity.key);
        const { digest: _priorDigest, ...body } = altered;
        altered.digest = shaBytes(graphCanonical(body));
        const branch = "different-" + role;
        yield* org({ op: "restore", branch, request: "restore-" + role, snapshot: altered });
        const outcome = transport({
          ...req, branch, request: "verify-" + role, checkpoint: altered.digest,
        });
        assert.ok(yield* Effect.isFailure(outcome), "different " + role + " origin was accepted");
      }
      assert.equal((yield* sql`SELECT COUNT(*) AS n FROM sobol_org_approvals`)[0]?.n, 0);
      const ack = yield* transport(req);
      assert.equal(ack.result, "verified");
      assert.deepEqual(yield* transport(req), ack);
      yield* org({
        op: "restore",
        branch: "sibling",
        request: "restore-sibling",
        snapshot,
      });
      const point = yield* org({
        op: "checkpoint",
        branch,
        request: "fork-point",
        expected: 0,
      });
      yield* org({
        op: "fork",
        branch: "child",
        request: "fork-child",
        checkpoint: point.checkpoint,
      });
      for (const independent of ["sibling", "child"]) {
        const target = independent + "-publication";
        yield* org({ op: "init", branch: target });
        const move = {
          ...transfer,
          from: independent,
          branch: target,
          request: "publish-" + independent,
        };
        assert.ok(
          yield* Effect.isFailure(org(move)),
          "another branch's receipt must not authorize transfer",
        );
        const local = yield* transport({
          ...req,
          branch: independent,
          request: "attest-" + independent,
        });
        assert.notEqual(local.namespace, ack.namespace);
        assert.equal((yield* org(move)).decisionMode, "verified");
      }
      const accepted = yield* org(transfer);
      assert.equal(accepted.decisionMode, "verified");
      assert.equal((yield* org({ op: "view", branch })).at, 0);
      assert.equal(
        (yield* sql`SELECT COUNT(*) AS n FROM sobol_bindings`)[0]?.n,
        0,
      );
      assert.equal(
        (yield* sql`SELECT COUNT(*) AS n FROM sobol_model_attempts`)[0]?.n,
        0,
      );
    }).pipe(
      Effect.scoped,
      Effect.provide(NodeSqlite.layer({ filename: destination })),
    ),
  );
  verifyFile(destination, trusted);
  assert.throws(() => verifyFile(destination, new Set()));
  const original = new DatabaseSync(destination),
    partial = join(dir, "receiver-partial.sqlite");
  try {
    original.prepare("VACUUM INTO ?").run(partial);
  } finally {
    original.close();
  }
  const missingGrant = join(dir, "receiver-missing-grant.sqlite");
  const complete = new DatabaseSync(destination);
  try {
    complete.prepare("VACUUM INTO ?").run(missingGrant);
  } finally {
    complete.close();
  }
  const withoutGrant = new DatabaseSync(missingGrant);
  try {
    withoutGrant.exec("DROP TRIGGER sobol_org_receipts_immutable_delete");
    assert.equal(
      withoutGrant
        .prepare(
          "DELETE FROM sobol_org_receipts WHERE request GLOB 'sobol.reattest:*' AND json_extract(reply,'$.branch')=?",
        )
        .run(branch).changes,
      1,
    );
  } finally {
    withoutGrant.close();
  }
  assert.throws(
    () => verifyFile(missingGrant, trusted),
    /portable_review_authority/,
  );
  const broken = new DatabaseSync(partial);
  try {
    broken.exec("DROP TRIGGER sobol_org_approvals_immutable_delete");
    broken.exec("DELETE FROM sobol_org_approvals");
  } finally {
    broken.close();
  }
  assert.throws(
    () => verifyFile(partial, trusted),
    /portable_review_authority/,
  );
  return shaBytes(canonical(req));
}

// CI producer writes only public verifier material, the native command and the
// portable bundle. A fresh runner can reconstruct every dependency from that bundle.
export function shipReview(
  out: string,
  tool: string,
  git: string,
  key: string,
  snapshot: Record<string, unknown>,
  raw: unknown,
) {
  mkdirSync(out, { mode: 0o700 });
  const temp = mkdtempSync(join(tmpdir(), "sobol-export-review-"));
  try {
    const checkpoint = join(temp, "source.json");
    writeFileSync(checkpoint, JSON.stringify(snapshot));
    const receipt = JSON.parse(
      execFileSync(
        "python3",
        [tool, "pack", checkpoint, git, join(out, "bundle.json")],
        { encoding: "utf8" },
      ),
    );
    writeFileSync(join(out, "public.pem"), readFileSync(key));
    writeFileSync(
      join(out, "control.json"),
      canonical({ command: command(raw), bundle: receipt.bundleSha256 }),
    );
  } finally {
    rmSync(temp, { recursive: true, force: true });
  }
}

export async function receiveReview(
  source: string,
  tool: string,
  workspace: string,
) {
  const key = join(source, "public.pem"),
    input = JSON.parse(readFileSync(join(source, "control.json"), "utf8"));
  const git = join(workspace, "transport.git");
  execFileSync("git", ["init", "--bare", "-q", git]);
  const point = join(workspace, "snapshot.json");
  execFileSync("python3", [
    tool,
    "unpack",
    join(source, "bundle.json"),
    input.bundle,
    git,
    point,
  ]);
  const snapshot = JSON.parse(readFileSync(point, "utf8"));
  const verifier = shaBytes(
    createPublicKey(readFileSync(key)).export({ type: "spki", format: "der" }),
  );
  await portableReviewChecks(
    workspace,
    git,
    key,
    snapshot,
    input.command,
    new Set([verifier]),
  );
  return {
    scope: "sobol.verified-result.cross-host.v1",
    status: "pass",
    checkpoint: snapshot.digest,
    verifier,
    authenticatedDecision: "verified",
    localModelReservations: 0,
    receivedLiveBindings: 0,
  };
}
