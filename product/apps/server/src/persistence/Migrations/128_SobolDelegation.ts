import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { delegationSchema } from "../../sobol/delegation.ts";
export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of delegationSchema) yield* sql.unsafe(statement);
});
