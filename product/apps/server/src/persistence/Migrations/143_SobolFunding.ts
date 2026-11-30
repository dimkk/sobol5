import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import {officeBudgetSchema} from "../../sobol/officeBudgetSchema.ts";
export default Effect.gen(function*(){
  const sql=yield* SqlClient.SqlClient;
  for(const statement of officeBudgetSchema)yield* sql.unsafe(statement);
});
