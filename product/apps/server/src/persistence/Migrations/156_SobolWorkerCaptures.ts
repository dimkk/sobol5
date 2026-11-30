import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { workerCaptureSchema } from "../../sobol/officeWorkerCaptureSchema.ts";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  for (const statement of workerCaptureSchema) yield* sql.unsafe(statement);
});
