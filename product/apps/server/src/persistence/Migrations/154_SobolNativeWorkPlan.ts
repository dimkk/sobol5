import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { officeNativePlanSchema } from "../../sobol/officeNativePlanSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of officeNativePlanSchema) yield* sql.unsafe(statement);
});
