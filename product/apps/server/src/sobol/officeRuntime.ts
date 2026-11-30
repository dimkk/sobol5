import {planTransfer,type TransferProof} from "./officeTransfer.ts";
import {verifyTransfer} from "./officeTransferHost.ts";
import * as Effect from "effect/Effect";
import { officeClosurePlan, verifyOfficeRoots } from "./officeBranches.ts";
import type * as SqlClient from "effect/sql/SqlClient";
import type { SobolOperation } from "@t3tools/contracts/sobol-office";
import { execute } from "./orgRuntime.ts";
import { officeProgram } from "./officeProgram.ts";
import type { OfficeCaller } from "./officeAuthority.ts";

export type { OfficeCaller };
export function officeRequest(sql:SqlClient.SqlClient, caller:OfficeCaller, operation:SobolOperation, input:unknown) {
  const apply = (roots?: ReadonlySet<string>, transfer?:TransferProof) =>
    sql.withTransaction(execute(sql, officeProgram(caller, operation, input, roots,transfer)));
  if (operation==="state.export" || operation==="state.restore") return Effect.gen(function* () {
    const plan=yield* sql.withTransaction(execute(sql,planTransfer(caller,operation,input))).pipe(
      Effect.catch(() => Effect.succeed(null)),
    );
    const proof=plan ? yield* Effect.tryPromise(() => verifyTransfer(plan)) : undefined;
    return yield* apply(undefined,proof);
  });
  if (operation !== "checkpoint.create" && operation !== "branch.fork") return apply();
  return Effect.gen(function* () {
    const refs = yield* sql.withTransaction(execute(sql, officeClosurePlan(caller, operation, input))).pipe(
      // The writer owns all public denials, including stale cuts and revoked grants.
      Effect.catch(() => Effect.succeed([])),
    );
    const verified = yield* Effect.tryPromise(() => verifyOfficeRoots(refs));
    return yield* apply(verified);
  });
}
