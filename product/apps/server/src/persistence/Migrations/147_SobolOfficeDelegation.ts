import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import {officeDelegationSchema} from "../../sobol/officeDelegationSchema.ts";
export default Effect.gen(function*(){
  const sql=yield* SqlClient.SqlClient;
  for(const statement of officeDelegationSchema)yield* sql.unsafe(statement);
});
