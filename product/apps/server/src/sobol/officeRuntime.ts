import {transferClosurePlan} from "./officeTransfer.ts";
import {planTransfer,type TransferProof} from "./officePortable.ts";
import {verifyTransfer} from "./officePortableHost.ts";
import {notifyOfficeCommit} from "./officeSignal.ts";
import {sobolOperation} from "@t3tools/contracts/sobol-office";
export {officeObserve,type OfficeObserveInput} from "./officeObserve.ts";
import * as Effect from "effect/Effect";
import {officeClosurePlan, verifyOfficeRoots} from "./officeBranches.ts";
import * as Context from "effect/Context";
import { ProviderRegistry } from "../provider/ProviderRegistry.ts";
import { nativeSelectionCatalog } from "./nativeModelSelection.ts";
import type * as SqlClient from "effect/sql/SqlClient";
import type { SobolOperation } from "@t3tools/contracts/sobol-office";
import { execute } from "./orgRuntime.ts";
import { officeProgram } from "./officeProgram.ts";
import type { OfficeCaller } from "./officeAuthority.ts";

export type { OfficeCaller };
export function officeRequest(sql:SqlClient.SqlClient, caller:OfficeCaller, operation:SobolOperation, input:unknown) {
  const response = Effect.gen(function* () {
    const providers = operation === "capabilities.get" || operation === "branch.configure"
      ? yield* Effect.withFiber(fiber => Context.getOrUndefined(fiber.context, ProviderRegistry)?.getProviders ?? Effect.succeed([]))
      : [];
    let verified: ReadonlySet<string> = new Set();
    if (operation === "checkpoint.create" || operation === "branch.fork" || operation === "result.transfer") {
      const closure = operation === "result.transfer" ? transferClosurePlan(caller,input) : officeClosurePlan(caller,operation,input);
      const refs = yield* sql.withTransaction(execute(sql,closure)).pipe(
        Effect.catch(() => Effect.succeed([])),
      );
      verified = yield* Effect.tryPromise(() => verifyOfficeRoots(refs));
    }
    let proof:TransferProof|undefined;
    if (operation==="state.export" || operation==="state.restore") {
      const plan=yield* sql.withTransaction(execute(sql,planTransfer(caller,operation,input))).pipe(
        Effect.catch(()=>Effect.succeed(null)),
      );
      if (plan) proof=yield* Effect.tryPromise(()=>verifyTransfer(plan));
    }
    return yield* sql.withTransaction(execute(sql, officeProgram(caller, operation, input, nativeSelectionCatalog(providers), verified, proof)));
  });
  return sobolOperation(operation)?.kind === 'mutation' ? response.pipe(Effect.tap(() => Effect.sync(notifyOfficeCommit))) : response;
}
