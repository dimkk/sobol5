import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import {nativeHistorySchema} from "../../sobol/officeNativeHistory.ts";
export default Effect.gen(function*(){
  const sql=yield* SqlClient.SqlClient;
  for(const statement of nativeHistorySchema)yield* sql.unsafe(statement);
});
