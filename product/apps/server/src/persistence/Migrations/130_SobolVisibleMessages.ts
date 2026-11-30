import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";

// Enrollment supplies historical attribution only. It never authorizes execution or inherits on fork.
export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* sql`CREATE TABLE sobol_visible_runs (
    run_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, work_order_id TEXT NOT NULL REFERENCES sobol_bindings(work_order_id),
    generation INTEGER NOT NULL CHECK(generation > 0), user_message_id TEXT NOT NULL, root_node_id TEXT
  ) STRICT`;
  yield* sql`CREATE INDEX sobol_visible_run_prompt ON sobol_visible_runs(thread_id,user_message_id)`;
});
