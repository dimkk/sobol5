import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { officePhysicalSchema } from "../../sobol/officePhysicalSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of officePhysicalSchema) yield* sql.unsafe(statement);
});
