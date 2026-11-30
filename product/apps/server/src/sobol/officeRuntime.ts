import {transferClosurePlan} from "./officeTransfer.ts";
import {planTransfer,type TransferProof} from "./officePortable.ts";
import {verifyTransfer} from "./officePortableHost.ts";
import { officeReviewerContext } from "./officeManagedReview.ts";
import { officeRepairEvidence } from "./officeRepairEvidence.ts";
import { officePlanAt } from "./officePlans.ts";
import { ServerConfig } from "../config.ts";
import { EffectOutboxV2 } from "../orchestration-v2/EffectOutbox.ts";
import { CommandId, ThreadId } from "@t3tools/contracts";
import {notifyOfficeCommit} from "./officeSignal.ts";
import {parseSobolOutput,sobolOperation,SobolContractError} from "@t3tools/contracts/sobol-office";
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
import { OfficeFault, type OfficeCaller, type Program } from "./officeAuthority.ts";

export type { OfficeCaller };
// Only public validation and authorization errors can be deferred to the
// authoritative writer receipt. Driver failures must abort the transaction.
function* prepareOfficeProof<A>(plan:Program<A>, fallback:A):Program<A> {
  try {
    return yield* plan;
  } catch (error) {
    if (error instanceof OfficeFault || error instanceof SobolContractError) return fallback;
    throw error;
  }
}
export function officeRequest(sql:SqlClient.SqlClient, caller:OfficeCaller, operation:SobolOperation, input:unknown) {
  const response = Effect.gen(function* () {
    const providers = operation === "capabilities.get" || operation === "branch.configure" || operation === "scope.resume"
      ? yield* Effect.withFiber(fiber => Context.getOrUndefined(fiber.context, ProviderRegistry)?.getProviders ?? Effect.succeed([]))
      : [];
    let verified: ReadonlySet<string> = new Set();
    if (operation === "checkpoint.create" || operation === "branch.fork" || operation === "result.transfer") {
      const closure = operation === "result.transfer" ? transferClosurePlan(caller,input) : officeClosurePlan(caller,operation,input);
      const refs = yield* sql.withTransaction(execute(sql,prepareOfficeProof(closure,[])));
      verified = yield* Effect.tryPromise({
        try: () => verifyOfficeRoots(refs),
        catch: () => new OfficeFault("ASSET_CLOSURE_INCOMPLETE","The fixed Git roots could not be verified."),
      });
    }
    let proof:TransferProof|undefined;
    if (operation==="state.export" || operation==="state.restore") {
      const plan=yield* sql.withTransaction(execute(sql,prepareOfficeProof(planTransfer(caller,operation,input),null)));
      if(plan)proof=yield* Effect.tryPromise({
        try: ()=>verifyTransfer(plan),
        catch: ()=>new OfficeFault(plan.kind==="export"?"ASSET_CLOSURE_INCOMPLETE":"MANIFEST_INVALID","The portable proof could not be verified."),
      });
    }
    const cwd = yield* Effect.withFiber(f => Effect.succeed(Context.getOrUndefined(f.context,ServerConfig)?.cwd));
    const outbox = yield* Effect.withFiber(f => Effect.succeed(Context.getOrUndefined(f.context,EffectOutboxV2)));
    return yield* sql.withTransaction(Effect.gen(function*(){
      const result = yield* execute(sql, officeProgram(caller,operation,input,nativeSelectionCatalog(providers),verified,proof,cwd,{repair:officeRepairEvidence,plan:officePlanAt,review:officeReviewerContext}));
      if(operation==="scope.resume" && result && typeof result==="object" && "status" in result && result.status==="accepted"
          && "operationId" in result && typeof result.operationId==="string"){
        if(!outbox)return yield* Effect.fail("TEMPORARILY_UNAVAILABLE");
        const [job]=yield* sql<{thread:string}>`SELECT thread FROM sobol_control_native_orders WHERE activation=${result.operationId} ORDER BY thread LIMIT 1`;
        if(job)yield* outbox.enqueue([{id:"sobol.activate."+result.operationId,commandId:CommandId.make(result.operationId),
          threadId:ThreadId.make(job.thread),request:{type:"sobol.scope.activate",operationId:result.operationId}}]);
      }
      if(operation==="scope.pause" && result && typeof result==="object" && "status" in result && result.status==="succeeded"){
        const acknowledged=parseSobolOutput("scope.pause",result);
        if(!acknowledged.resultRef)return yield* Effect.fail("Missing scoped pause receipt");
        const branch=acknowledged.resultRef.scope.branchId;
        const jobs=yield* sql<{thread:string,run:string,stop_id:string}>`SELECT j.thread,j.run,j.stop_id FROM sobol_control_native_orders j
          JOIN sobol_control_activations a ON a.id=j.activation AND a.status='cancelled'
          JOIN orchestration_v2_projection_runs r ON r.thread_id=j.thread AND r.run_id=j.run
            AND r.status IN ('preparing','queued','starting','waiting','running')
          WHERE a.branch=${branch} AND j.stop_id IS NOT NULL AND j.attempt IS NOT NULL`;
        if(jobs.length && !outbox)return yield* Effect.fail("TEMPORARILY_UNAVAILABLE");
        if(outbox)yield* outbox.enqueue(jobs.map(job=>({id:"sobol.stop."+job.stop_id,commandId:CommandId.make(job.stop_id),
          threadId:ThreadId.make(job.thread),request:{type:"sobol.scope.stop" as const,run:job.run}})));
      }
      return result;
    })).pipe(Effect.tap(()=>(operation==="scope.resume"||operation==="scope.pause") && outbox ? outbox.notifyAvailable() : Effect.void));
  });
  return sobolOperation(operation)?.kind === 'mutation' ? response.pipe(Effect.tap(() => Effect.sync(notifyOfficeCommit))) : response;
}
