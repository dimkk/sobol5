import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { officePhysicalPriceSchema } from "../../sobol/officePhysicalPriceSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of officePhysicalPriceSchema) yield* sql.unsafe(statement);
});
