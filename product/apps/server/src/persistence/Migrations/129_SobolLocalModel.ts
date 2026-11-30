import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  // Preserve ledger rows and the existing retained-event triggers. Copying old rows
  // before reattaching the triggers avoids appending duplicate physical attempts.
  const triggers = yield* sql<{ sql: string }>`SELECT sql FROM sqlite_schema
    WHERE type='trigger' AND tbl_name='sobol_model_attempts' ORDER BY name`;
  yield* sql`
    CREATE TABLE sobol_model_attempts_next (
      attempt_id TEXT NOT NULL PRIMARY KEY,
      work_order_id TEXT NOT NULL,
      generation INTEGER NOT NULL CHECK (generation > 0),
      session_id TEXT NOT NULL,
      logical_id TEXT NOT NULL,
      request_kind TEXT NOT NULL,
      endpoint TEXT NOT NULL,
      model TEXT NOT NULL,
      body_digest TEXT NOT NULL,
      pricing_profile TEXT NOT NULL CHECK ((model = 'qwen3-vl-2b-instruct-q4km' AND pricing_profile = 'local-open-weight-v1') OR (model IN ('inert','inert-alt') AND pricing_profile = 'local-inert-v1')),
      state TEXT NOT NULL CHECK (state IN ('unknown', 'settled')),
      input_tokens INTEGER,
      output_tokens INTEGER,
      CHECK ((state = 'unknown' AND input_tokens IS NULL AND output_tokens IS NULL)
          OR (state = 'settled' AND input_tokens >= 0 AND output_tokens >= 0
              AND input_tokens IS NOT NULL AND output_tokens IS NOT NULL))
    )
  `;
  yield* sql`INSERT INTO sobol_model_attempts_next SELECT * FROM sobol_model_attempts`;
  yield* sql`DROP TABLE sobol_model_attempts`;
  yield* sql`ALTER TABLE sobol_model_attempts_next RENAME TO sobol_model_attempts`;
  for (const trigger of triggers) yield* sql.unsafe(trigger.sql);
  yield* sql`CREATE INDEX sobol_attempts_by_funding_order ON sobol_model_attempts(work_order_id)`;
});
