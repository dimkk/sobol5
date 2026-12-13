import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";

// Only native and imported observations can limit time coverage at a historical cut.
export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* sql.unsafe(`CREATE INDEX sobol_control_ordinal_only ON sobol_control_commits(branch,seq)
    WHERE operation IN ('native.observe','legacy.observe')`);
});
