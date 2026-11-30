import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { digest, parseIntent } from "./intent.ts";
import nativeEvents from "../persistence/Migrations/001_OrchestrationEvents.ts";
import migrate from "../persistence/Migrations/121_SobolBinding.ts";
import modelMigration from "../persistence/Migrations/122_SobolModelAttempts.ts";
import historyMigration from "../persistence/Migrations/123_SobolSemanticHistory.ts";
import planMigration from "../persistence/Migrations/124_SobolPlan.ts";
// This fixture exercises the real T3 SQLite client and admission transaction; the native smoke owns the live turn.
export const token = "a".repeat(64);
export const intent = parseIntent({
  commandId: "local",
  workOrderId: "order",
  threadId: "thread",
  providerInstanceId: "opencode",
  generation: 1,
  workerId: "1".repeat(64),
  credentialDigest: digest(token),
  criteriaDigest: "2".repeat(64),
  artifactDigest: "3".repeat(64),
  fixtureUrl: "http://127.0.0.1:34111/v1/chat/completions",
  maxModelAttempts: 2,
  allowedCommands: ["node --version", "node --help"],
});
export const turn = {
  threadId: "thread",
  runId: "run",
  attemptId: "attempt",
  providerInstanceId: "opencode",
  providerThreadId: "pt",
  driver: "opencode",
  sessionID: "native",
};
export const body = {
  workOrderId: "order",
  generation: 1,
  sessionID: "native",
  tool: "shell",
  input: { command: "node --version" },
  invocationId: "call1",
};
export const setup = Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* sql`CREATE TABLE orchestration_command_receipts(command_id TEXT PRIMARY KEY,aggregate_kind TEXT,aggregate_id TEXT,command_type TEXT,accepted_at TEXT,result_sequence INTEGER,status TEXT,error TEXT)`;
  yield* nativeEvents;
  yield* sql`ALTER TABLE orchestration_events ADD COLUMN application_event_version INTEGER NOT NULL DEFAULT 1`;
  yield* migrate;
  yield* modelMigration;
  yield* historyMigration;
  yield* planMigration;
  yield* sql`CREATE TABLE orchestration_v2_projection_threads(thread_id TEXT,active_provider_thread_id TEXT,deleted_at TEXT,archived_at TEXT)`;
  yield* sql`INSERT INTO orchestration_v2_projection_threads VALUES ('thread','pt',NULL,NULL)`;
  yield* sql`CREATE TABLE orchestration_v2_projection_runs(run_id TEXT,thread_id TEXT,status TEXT,payload_json TEXT)`;
  yield* sql`CREATE TABLE orchestration_v2_projection_run_attempts(attempt_id TEXT,run_id TEXT,provider_thread_id TEXT,thread_id TEXT,status TEXT)`;
  yield* sql`CREATE TABLE orchestration_v2_projection_provider_threads(provider_thread_id TEXT,thread_id TEXT,status TEXT,owner_node_id TEXT,payload_json TEXT)`;
  yield* sql`INSERT INTO orchestration_v2_projection_runs VALUES ('run','thread','running','{"activeAttemptId":"attempt"}')`;
  yield* sql`INSERT INTO orchestration_v2_projection_run_attempts VALUES ('attempt','run','pt','thread','running')`;
  yield* sql`INSERT INTO orchestration_v2_projection_provider_threads VALUES ('pt','thread','active',NULL,'{"providerInstanceId":"opencode","nativeThreadRef":{"nativeId":"native","strength":"strong"}}')`;
  return sql;
});
