import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { officeBranchSchema } from "../../sobol/officeBranchSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of officeBranchSchema) yield* sql.unsafe(statement);
});
