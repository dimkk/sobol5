import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { officeKeeperContinuationSchema } from "../../sobol/officeKeeperContinuationSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of officeKeeperContinuationSchema) yield* sql.unsafe(statement);
});
