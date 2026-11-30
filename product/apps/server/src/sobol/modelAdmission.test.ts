import { randomUUID } from "node:crypto";
import { assert, it } from "@effect/vitest";
import * as NodeSqliteClient from "@t3tools/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import migrate from "../persistence/Migrations/122_SobolModelAttempts.ts";
import { handleModelAdmission } from "./modelAdmission.ts";

const layer = it.layer(NodeSqliteClient.layer({ filename: ":memory:" }));
layer("Sobol fixture accounting", (it) => {
  it.effect(
    "holds unknown attempts and gates retries across sessions and generations",
    () =>
      Effect.gen(function* () {
        const sql = yield* SqlClient.SqlClient;
        yield* migrate;
        const binding = {
          workOrderId: "fixture",
          generation: 1,
          workerId: "b".repeat(64),
          fixtureUrl: "http://127.0.0.1:43210/v1/chat/completions",
          maxModelAttempts: 2,
        };
        const base = {
          kind: "model.reserve",
          sessionID: "one",
          generation: 1,
          workOrderId: binding.workOrderId,
          logicalID: randomUUID(),
          attemptID: randomUUID(),
          requestKind: "primary",
          url: binding.fixtureUrl,
          model: "inert",
          bodyDigest: "d".repeat(64),
        };
        const admit = (
          body: typeof base & { inputTokens?: number; outputTokens?: number },
          generation = 1,
        ) =>
          sql.withTransaction(
            handleModelAdmission(sql, { ...binding, generation }, body),
          );
        assert.isFalse(
          (yield* admit({ ...base, url: "https://example.invalid" })).allowed,
        );
        assert.isFalse((yield* admit({ ...base, model: "unknown" })).allowed);
        assert.isFalse((yield* admit({ ...base, generation: 2 })).allowed);
        assert.isTrue((yield* admit(base)).allowed);
        assert.isFalse((yield* admit(base)).allowed);
        const settle = {
          ...base,
          kind: "model.settle",
          inputTokens: 7,
          outputTokens: 2,
        };
        assert.isFalse(
          (yield* admit({ ...settle, bodyDigest: "a".repeat(64) })).allowed,
        );
        assert.isTrue((yield* admit(settle)).allowed);
        assert.isTrue((yield* admit(settle)).allowed);
        assert.isFalse((yield* admit({ ...settle, inputTokens: 8 })).allowed);
        const retry = {
          ...base,
          generation: 2,
          sessionID: "two",
          attemptID: randomUUID(),
        };
        const race = yield* Effect.all(
          [
            admit(retry, 2),
            admit(
              { ...retry, attemptID: randomUUID(), requestKind: "compaction" },
              2,
            ),
          ],
          { concurrency: 2 },
        );
        assert.strictEqual(race.filter((reply) => reply.allowed).length, 1);
        const rows = yield* sql<{ state: string; input_tokens: number | null }>`
        SELECT state, input_tokens FROM sobol_model_attempts ORDER BY state
      `;
        assert.deepStrictEqual(
          rows.map((row) => [row.state, row.input_tokens]),
          [
            ["settled", 7],
            ["unknown", null],
          ],
        );
      }),
  );
});
