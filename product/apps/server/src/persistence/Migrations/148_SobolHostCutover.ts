import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import {officeHostSchema} from "../../sobol/officeHostSchema.ts";
export default Effect.gen(function*(){
  const sql=yield* SqlClient.SqlClient;
  for(const statement of officeHostSchema)yield* sql.unsafe(statement);
});
