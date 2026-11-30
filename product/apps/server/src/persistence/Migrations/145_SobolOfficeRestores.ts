import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import {officeRestoreSchema} from "../../sobol/officeRestoreSchema.ts";

export default Effect.gen(function* () {
  const sql=yield* SqlClient.SqlClient;
  for (const statement of officeRestoreSchema) yield* sql.unsafe(statement);
});
