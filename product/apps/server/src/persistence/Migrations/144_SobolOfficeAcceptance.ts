import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import {officeAcceptanceSchema} from "../../sobol/officeAcceptanceSchema.ts";
export default Effect.gen(function*(){
  const sql=yield* SqlClient.SqlClient;
  for(const statement of officeAcceptanceSchema)yield* sql.unsafe(statement);
});
