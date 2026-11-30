import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { orgSchema } from "../../sobol/orgSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of orgSchema) yield* sql.unsafe(statement);
});
