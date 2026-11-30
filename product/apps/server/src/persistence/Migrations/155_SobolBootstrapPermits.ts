import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { bootstrapPermitSchema } from "../../sobol/officeBootstrapPermit.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of bootstrapPermitSchema) yield* sql.unsafe(statement);
});
