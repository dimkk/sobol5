import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { officeActivationSchema } from "../../sobol/officeActivationSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of officeActivationSchema) yield* sql.unsafe(statement);
});
