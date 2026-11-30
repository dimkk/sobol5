import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { test } from "node:test";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import { admit, bindTurn } from "./admission.ts";
import { body, intent, setup, token, turn } from "./admissionTestFixture.ts";
import { orgSchema } from "./orgSchema.ts";
import { organizationCommand } from "./orgRuntime.ts";
import { instanceId } from "./orgTime.ts";

test("a settled completed turn continues on the same order without renewing its budget or accepting delayed writes", async () => {
  await Effect.runPromise(
    Effect.gen(function* () {
      const sql = yield* setup;
      for (const q of orgSchema) yield* sql.unsafe(q);
      const cmd = (c: unknown) => organizationCommand(sql, c);
      const base = yield* cmd({ op: "init", branch: "base" });
      yield* cmd({
        op: "put",
        branch: "base",
        expected: 0,
        request: "order",
        entity: { kind: "order", key: "work" },
      });
      const order = instanceId(String(base.namespace), "work"),
        own = { ...intent, workOrderId: order };
      const active = { ...turn, model: "sobol-fixture/inert" };
      const next = { ...active, runId: "next", attemptId: "second" };
      const bind = (t: typeof active) =>
        sql.withTransaction(bindTurn(sql, own, t, 2));
      const call = (c: Record<string, unknown>) =>
        admit(sql, "Bearer " + token, { ...body, workOrderId: order, ...c });
      const req = (token: string) => ({
        kind: "model.reserve",
        attemptID: randomUUID(),
        logicalID: randomUUID(),
        bodyDigest: "e".repeat(64),
        requestKind: "primary",
        url: intent.fixtureUrl,
        model: "inert",
        turnPrompt: "msg_t3_turn_native:" + token,
      });
      yield* sql`UPDATE orchestration_v2_projection_runs SET payload_json=json_set(payload_json,'$.modelSelection.model','sobol-fixture/inert')`;
      yield* bind(active);
      const first = req("attempt");
      assert.ok((yield* call(first)).allowed);
      yield* sql`INSERT INTO orchestration_v2_projection_runs VALUES ('next','thread','running','{"activeAttemptId":"second","modelSelection":{"model":"sobol-fixture/inert"}}')`;
      yield* sql`INSERT INTO orchestration_v2_projection_run_attempts VALUES ('second','next','pt','thread','running')`;
      assert.ok(yield* Effect.isFailure(bind(next)));
      yield* sql`UPDATE orchestration_v2_projection_runs SET status='completed' WHERE run_id='run'`;
      yield* sql`UPDATE orchestration_v2_projection_run_attempts SET status='completed' WHERE attempt_id='attempt'`;
      assert.ok(yield* Effect.isFailure(bind(next)));
      assert.ok(
        (yield* call({
          ...first,
          kind: "model.settle",
          inputTokens: 1,
          outputTokens: 1,
        })).allowed,
      );
      yield* bind(next);
      yield* bind(next);
      assert.equal((yield* sql`SELECT * FROM sobol_bindings`).length, 1);
      assert.equal(
        (yield* sql`SELECT * FROM orchestration_command_receipts WHERE command_type='sobol.continue'`)
          .length,
        1,
      );
      assert.ok(yield* Effect.isFailure(call(req("attempt"))));
      assert.ok(
        yield* Effect.isFailure(
          call({
            invocationId: "stale",
            turnPrompt: "msg_t3_turn_native:attempt",
          }),
        ),
      );
      assert.ok(yield* Effect.isFailure(call({ invocationId: "missing" })));
      assert.ok((yield* call(req("second"))).allowed);
      const depleted = yield* call(req("second")).pipe(Effect.option);
      assert.ok(depleted._tag === "None" || !depleted.value.allowed);
    }).pipe(Effect.provide(NodeSqlite.layer({ filename: ":memory:" }))),
  );
});
