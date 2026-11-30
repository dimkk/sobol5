import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* sql`ALTER TABLE orchestration_command_receipts ADD COLUMN sobol_command_digest TEXT`;
  yield* sql`CREATE TABLE sobol_bindings (
    work_order_id TEXT PRIMARY KEY, generation INTEGER NOT NULL CHECK(generation > 0),
    command_id TEXT NOT NULL UNIQUE, command_digest TEXT NOT NULL,
    thread_id TEXT NOT NULL, run_id TEXT UNIQUE NOT NULL, attempt_id TEXT UNIQUE NOT NULL,
    provider_instance_id TEXT NOT NULL, provider_thread_id TEXT NOT NULL,
    native_session_id TEXT NOT NULL, worker_id TEXT NOT NULL UNIQUE,
    credential_digest TEXT NOT NULL UNIQUE, criteria_digest TEXT NOT NULL, artifact_digest TEXT NOT NULL,
    fixture_url TEXT NOT NULL, max_model_attempts INTEGER NOT NULL, allowed_commands TEXT NOT NULL, browser_url TEXT,
    UNIQUE(provider_instance_id, native_session_id)
  ) STRICT`;
  yield* sql`CREATE TABLE sobol_tool_reservations (
    work_order_id TEXT NOT NULL REFERENCES sobol_bindings(work_order_id), generation INTEGER NOT NULL,
    invocation_id TEXT NOT NULL, action_digest TEXT NOT NULL,
    PRIMARY KEY(work_order_id,generation,invocation_id), UNIQUE(work_order_id,generation,action_digest)
  ) STRICT`;
});
