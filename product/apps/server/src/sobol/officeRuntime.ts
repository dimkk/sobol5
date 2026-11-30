import type * as SqlClient from "effect/sql/SqlClient";
import type { SobolOperation } from "@t3tools/contracts/sobol-office";
import { execute } from "./orgRuntime.ts";
import { officeProgram } from "./officeProgram.ts";
import type { OfficeCaller } from "./officeAuthority.ts";

export type { OfficeCaller };
export function officeRequest(sql:SqlClient.SqlClient, caller:OfficeCaller, operation:SobolOperation, input:unknown) {
  return sql.withTransaction(execute(sql, officeProgram(caller, operation, input)));
}
