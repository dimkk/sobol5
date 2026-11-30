import { ServerConfig } from "../config.ts";
import { EffectOutboxV2 } from "../orchestration-v2/EffectOutbox.ts";
import { CommandId, ThreadId } from "@t3tools/contracts";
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
    const providers = operation === "capabilities.get" || operation === "branch.configure" || operation === "scope.resume"
      ? yield* Effect.withFiber(fiber => Context.getOrUndefined(fiber.context, ProviderRegistry)?.getProviders ?? Effect.succeed([]))
      : [];
    let verified: ReadonlySet<string> = new Set();
    if (operation === "checkpoint.create" || operation === "branch.fork") {
      const refs = yield* sql.withTransaction(execute(sql, officeClosurePlan(caller, operation, input))).pipe(
        Effect.catch(() => Effect.succeed([])),
      );
      verified = yield* Effect.tryPromise(() => verifyOfficeRoots(refs));
    }
    const cwd = yield* Effect.withFiber(f => Effect.succeed(Context.getOrUndefined(f.context,ServerConfig)?.cwd));
    const outbox = yield* Effect.withFiber(f => Effect.succeed(Context.getOrUndefined(f.context,EffectOutboxV2)));
    return yield* sql.withTransaction(Effect.gen(function*(){
      const result = yield* execute(sql, officeProgram(caller,operation,input,nativeSelectionCatalog(providers),verified,cwd));
      if(operation==="scope.resume" && result && typeof result==="object" && "status" in result && result.status==="accepted"
          && "operationId" in result && typeof result.operationId==="string"){
        if(!outbox)return yield* Effect.fail("TEMPORARILY_UNAVAILABLE");
        const [job]=yield* sql<{thread:string}>`SELECT thread FROM sobol_control_native_orders WHERE activation=${result.operationId} ORDER BY thread LIMIT 1`;
        if(job)yield* outbox.enqueue([{id:"sobol.activate."+result.operationId,commandId:CommandId.make(result.operationId),
          threadId:ThreadId.make(job.thread),request:{type:"sobol.scope.activate",operationId:result.operationId}}]);
      }
      return result;
    })).pipe(Effect.tap(()=>operation==="scope.resume" && outbox ? outbox.notifyAvailable() : Effect.void));
  });
  return sobolOperation(operation)?.kind === 'mutation' ? response.pipe(Effect.tap(() => Effect.sync(notifyOfficeCommit))) : response;
}
