import assert from "node:assert/strict";
import { test } from "node:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import nativeEvents from "../persistence/Migrations/001_OrchestrationEvents.ts";
import nativeReceipts from "../persistence/Migrations/002_OrchestrationCommandReceipts.ts";
import bindingSchema from "../persistence/Migrations/121_SobolBinding.ts";
import attemptSchema from "../persistence/Migrations/122_SobolModelAttempts.ts";
import historySchema from "../persistence/Migrations/123_SobolSemanticHistory.ts";
import { bindTurn } from "./admission.ts";
import { digest, parseIntent } from "./intent.ts";
import { handleModelAdmission } from "./modelAdmission.ts";
import { replay, type SemanticRow } from "./semanticHistory.ts";
import { verifyFile } from "./verifyHistory.ts";

const beforeUpgrade = Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* nativeEvents;
  yield* nativeReceipts;
  yield* sql`ALTER TABLE orchestration_events ADD COLUMN application_event_version INTEGER NOT NULL DEFAULT 1`;
  yield* sql`ALTER TABLE orchestration_command_receipts ADD COLUMN command_type TEXT NOT NULL DEFAULT 'legacy'`;
  yield* bindingSchema;
  yield* attemptSchema;
  return sql;
});
function fixture(id: string) {
  const intent = parseIntent({
    workOrderId: id,
    commandId: id,
    threadId: id,
    providerInstanceId: "opencode",
    generation: 1,
    workerId: digest(id),
    credentialDigest: digest("token" + id),
    criteriaDigest: digest("criteria"),
    artifactDigest: digest("artifact"),
    fixtureUrl: "http://127.0.0.1:4000/v1/chat/completions",
    maxModelAttempts: 3,
    allowedCommands: ["node --version"],
  });
  const turn = {
    threadId: id,
    runId: id,
    attemptId: id,
    providerInstanceId: "opencode",
    providerThreadId: id,
    driver: "opencode",
    sessionID: id,
  };
  const request = {
    workOrderId: id,
    generation: 1,
    sessionID: id,
    logicalID: randomUUID(),
    attemptID: randomUUID(),
    requestKind: "primary",
    url: intent.fixtureUrl,
    model: "inert",
    bodyDigest: digest("body"),
    kind: "model.reserve",
  };
  return { intent, turn, request };
}
const seed = (sql: SqlClient.SqlClient, f: ReturnType<typeof fixture>) =>
  Effect.gen(function* () {
    yield* sql.withTransaction(bindTurn(sql, f.intent, f.turn, 1));
    yield* sql`INSERT INTO sobol_tool_reservations VALUES (${f.intent.workOrderId},1,'tool',${digest(JSON.stringify(["shell", "node --version"]))})`;
    assert.ok((yield* sql.withTransaction(handleModelAdmission(sql, f.intent, f.request))).allowed);
  });

test("upgrade snapshots spent A1 reservations, then live changes replay exactly across restart", async () => {
  const root = mkdtempSync(join(tmpdir(), "sobol-b1-"));
  const filename = join(root, "t3.sqlite");
  try {
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* beforeUpgrade;
        const old = fixture("order-a");
        const current = fixture("order-b");
        yield* seed(sql, old);
        yield* sql.withTransaction(historySchema);
        const snap = yield* sql<{
          event_type: string;
          principal: string;
        }>`SELECT event_type,json_extract(metadata_json,'$.principal') AS principal FROM orchestration_events ORDER BY sequence`;
        assert.deepEqual(
          snap.map((e) => e.event_type),
          ["sobol.order.bound", "sobol.tool.reserved", "sobol.model.imported"],
        );
        assert.ok(snap.every((e) => e.principal === "upgrade-123"));
        yield* seed(sql, current);
        yield* sql.withTransaction(bindTurn(sql, current.intent, current.turn, 1));
        assert.ok(
          !(yield* sql.withTransaction(handleModelAdmission(sql, current.intent, current.request)))
            .allowed,
        );
        const settle = {
          ...current.request,
          kind: "model.settle",
          inputTokens: 20,
          outputTokens: 3,
        };
        assert.ok(
          (yield* sql.withTransaction(handleModelAdmission(sql, current.intent, settle))).allowed,
        );
        assert.ok(
          (yield* sql.withTransaction(handleModelAdmission(sql, current.intent, settle))).allowed,
        );
        assert.ok(
          !(yield* sql.withTransaction(
            handleModelAdmission(sql, current.intent, { ...settle, outputTokens: 4 }),
          )).allowed,
        );
        const counts = yield* sql<{ head: number }>`SELECT head FROM sobol_organization`;
        assert.equal(counts[0]?.head, 7);
        const failed = yield* Effect.isFailure(
          sql.withTransaction(
            Effect.gen(function* () {
              yield* sql`INSERT INTO sobol_tool_reservations VALUES ('order-b',1,'rolled-back','rollback')`;
              return yield* Effect.fail("before_commit");
            }),
          ),
        );
        assert.ok(failed);
        assert.ok(
          yield* Effect.isFailure(
            sql`DELETE FROM orchestration_events WHERE aggregate_kind='sobol'`,
          ),
        );
        assert.ok(
          yield* Effect.isFailure(
            sql`UPDATE orchestration_events SET payload_json='{}' WHERE aggregate_kind='sobol'`,
          ),
        );
        assert.ok(
          yield* Effect.isFailure(sql`INSERT OR REPLACE INTO orchestration_events
          (event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,actor_kind,payload_json,metadata_json)
          SELECT event_id,'thread','replacement',1,'test','now','server','{}','{}' FROM orchestration_events WHERE aggregate_kind='sobol' LIMIT 1`),
        );
        yield* sql`INSERT INTO orchestration_events(event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,actor_kind,payload_json,metadata_json,application_event_version) VALUES ('chat','thread','order-a',1,'test','now','server','{}','{}',2)`;
        yield* sql`DELETE FROM orchestration_events WHERE aggregate_kind='thread' AND stream_id='order-a'`;
      }).pipe(Effect.provide(NodeSqlite.layer({ filename }))),
    );
    const snapshot = verifyFile(filename);
    assert.equal(snapshot.ordinal, 7);
    assert.equal(snapshot.bindings, 2);
    assert.equal(snapshot.tools, 2);
    assert.equal(snapshot.attempts, 2);
    assert.deepEqual(verifyFile(filename), snapshot);
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* SqlClient.SqlClient;
        const rows =
          yield* sql<SemanticRow>`SELECT * FROM orchestration_events WHERE aggregate_kind='sobol' ORDER BY stream_version`;
        assert.throws(() => replay(rows.slice(1), snapshot.organization, 7), /ordinal_gap/);
        assert.throws(() => replay(rows.slice(0, -1), snapshot.organization, 7), /semantic_tail/);
        const alter = (source: SemanticRow, change: Record<string, unknown>) => {
          const envelope = JSON.parse(source.payload_json);
          return {
            ...source,
            payload_json: JSON.stringify({
              ...envelope,
              record: { ...envelope.record, ...change },
            }),
          };
        };
        for (const change of [
          { endpoint: "http://127.0.0.1:5000/v1/chat/completions" },
          { model: "unapproved" },
          { request_kind: "unapproved" },
          { attempt_id: "not-an-attempt" },
          { body_digest: "not-a-digest" },
        ]) {
          const invalid = [...rows];
          invalid[5] = alter(rows[5]!, change);
          assert.throws(() => replay(invalid, snapshot.organization, 7));
        }
        const fractional = [...rows];
        fractional[6] = alter(rows[6]!, { output_tokens: 1.5 });
        assert.throws(() => replay(fractional, snapshot.organization, 7));
        let overBudget = [...rows];
        for (let n = 0; n < 3; n++) {
          const next = alter(rows[5]!, { attempt_id: randomUUID() });
          const envelope = JSON.parse(next.payload_json);
          overBudget.push({
            ...next,
            stream_version: 8 + n,
            payload_json: JSON.stringify({ ...envelope, revision: 5 + n }),
          });
        }
        assert.throws(() => replay(overBudget, snapshot.organization, 10), /invalid_reservation/);
        const lateImport = [...rows];
        lateImport[6] = {
          ...rows[6]!,
          metadata_json: '{"origin":"a1-snapshot","principal":"upgrade-123"}',
        };
        assert.throws(() => replay(lateImport, snapshot.organization, 7), /late_legacy_snapshot/);
        const wrong = [...rows];
        wrong[0] = {
          ...wrong[0]!,
          metadata_json: '{"principal":"worker:foreign","origin":"live"}',
        };
        assert.throws(() => replay(wrong, snapshot.organization, 7), /binding_fact/);
        yield* sql`UPDATE sobol_tool_reservations SET action_digest='changed' WHERE work_order_id='order-a'`;
      }).pipe(Effect.provide(NodeSqlite.layer({ filename }))),
    );
    assert.throws(() => verifyFile(filename), /projection_mismatch/);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("upgrade with an orphaned attempt rolls back before creating an organization", () =>
  Effect.runPromise(
    Effect.gen(function* () {
      const sql = yield* beforeUpgrade;
      const missing = fixture("unbound");
      assert.ok(
        (yield* sql.withTransaction(handleModelAdmission(sql, missing.intent, missing.request)))
          .allowed,
      );
      assert.ok(yield* Effect.isFailure(sql.withTransaction(historySchema)));
      const tables = yield* sql`SELECT name FROM sqlite_schema WHERE name='sobol_organization'`;
      assert.equal(tables.length, 0);
      assert.equal((yield* sql`SELECT * FROM sobol_model_attempts`).length, 1);
    }).pipe(Effect.provide(NodeSqlite.layer({ filename: ":memory:" }))),
  ));
