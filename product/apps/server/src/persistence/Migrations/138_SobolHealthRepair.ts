import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";

export default Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  yield* sql`CREATE UNIQUE INDEX sobol_health_repair_order ON sobol_delegation_receipts(json_extract(reply,'$.repair.orderId'))
    WHERE json_extract(reply,'$.repair.orderId') IS NOT NULL`;
  yield* sql`CREATE UNIQUE INDEX sobol_health_repair_source ON sobol_delegation_receipts(json_extract(reply,'$.repair.proof'))
    WHERE json_extract(reply,'$.repair.proof') IS NOT NULL`;
  yield* sql`CREATE TRIGGER sobol_health_repair_tool_once BEFORE INSERT ON sobol_tool_reservations
    WHEN EXISTS(SELECT 1 FROM sobol_delegation_receipts WHERE json_extract(reply,'$.repair.orderId')=NEW.work_order_id)
      AND EXISTS(SELECT 1 FROM sobol_tool_reservations WHERE work_order_id=NEW.work_order_id)
    BEGIN SELECT RAISE(ABORT,'repair tool grant already consumed'); END`;
});
