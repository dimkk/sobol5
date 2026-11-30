import * as Effect from "effect/Effect";
import {notifyOfficeCommit} from "./officeSignal.ts";
import {sobolOperation} from "@t3tools/contracts/sobol-office";
export {officeObserve,type OfficeObserveInput} from "./officeObserve.ts";
import type * as SqlClient from "effect/sql/SqlClient";
import type { SobolOperation } from "@t3tools/contracts/sobol-office";
import { execute } from "./orgRuntime.ts";
import { officeProgram } from "./officeProgram.ts";
import type { OfficeCaller } from "./officeAuthority.ts";

export type { OfficeCaller };
export function officeRequest(sql:SqlClient.SqlClient, caller:OfficeCaller, operation:SobolOperation, input:unknown) {
  const response=sql.withTransaction(execute(sql, officeProgram(caller, operation, input)));
  return sobolOperation(operation)?.kind==="mutation"?response.pipe(Effect.tap(()=>Effect.sync(notifyOfficeCommit))):response;
}
