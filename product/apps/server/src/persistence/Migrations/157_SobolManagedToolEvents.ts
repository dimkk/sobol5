import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { officeToolEventSchema } from "../../sobol/officeToolEventSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of officeToolEventSchema) yield* sql.unsafe(statement);
});
