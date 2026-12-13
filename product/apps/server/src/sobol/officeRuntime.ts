import { officeReadTransaction } from "./officeReadTransaction.ts";
import { preferredRoutes, localHarness } from "./officeRouting.ts";
import { ownerProfiles } from "./officeOwnerView.ts";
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
import {parseSobolOutput,sobolOperation} from "@t3tools/contracts/sobol-office";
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
import type { ActivationEvidence } from "./officeActivation.ts";
import type { OfficeCaller } from "./officeAuthority.ts";

export type { OfficeCaller };
export function officeRequest(sql:SqlClient.SqlClient, caller:OfficeCaller, operation:SobolOperation, input:unknown,
    owner:Pick<ActivationEvidence,"ownerProfile"|"automatic"|"ownerGoalDeadlineMs">={}) {
  const {ownerProfile=false,automatic=false,ownerGoalDeadlineMs}=owner;
  const response = Effect.gen(function* () {
    const returning = operation === "acceptance.record" && caller.channel === "office" && process.env.SOBOL_FEEDBACK === "ACTIVE";
    const providers = returning || operation === "capabilities.get" || operation === "branch.configure" || operation === "scope.resume"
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
    const cwd = yield* Effect.withFiber(f => Effect.succeed(Context.getOrUndefined(f.context,ServerConfig)?.cwd));
    const outbox = yield* Effect.withFiber(f => Effect.succeed(Context.getOrUndefined(f.context,EffectOutboxV2)));
    let notify = false;
    const request = Effect.gen(function*(){
      const catalog=nativeSelectionCatalog(providers);
      const profiles=ownerProfile?ownerProfiles(providers,localHarness()):[];
      if(ownerProfile){
        const eligible=new Set(profiles.map(p=>p.modelId));
        for(const key of catalog.keys())if(!eligible.has(key))catalog.delete(key);
      }
      let correction: string | undefined;
      const result = yield* execute(sql, officeProgram(caller,operation,input,catalog,verified,proof,cwd,{
        ...(ownerGoalDeadlineMs===undefined?{}:{ownerGoalDeadlineMs}),
        ...(returning && outbox ? {onCorrection:(id:string)=>{ correction=id; }} : {}),
        ownerProfile,automatic,profiles,repair:officeRepairEvidence,plan:officePlanAt,review:officeReviewerContext,
        preferred:(g,batch)=>preferredRoutes(g,providers,Date.now(),batch),
      }));
      const activation = operation==="scope.resume" && result && typeof result==="object" && "status" in result && result.status==="accepted"
          && "operationId" in result && typeof result.operationId==="string" ? result.operationId : correction;
      if(activation){
        if(!outbox)return yield* Effect.fail("TEMPORARILY_UNAVAILABLE");
        const [job]=yield* sql<{thread:string}>`SELECT thread FROM sobol_control_native_orders WHERE activation=${activation} ORDER BY thread LIMIT 1`;
        notify = !!job;
        if(job)yield* outbox.enqueue([{id:"sobol.activate."+activation,commandId:CommandId.make(activation),
          threadId:ThreadId.make(job.thread),request:{type:"sobol.scope.activate",operationId:activation}}]);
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
        notify = jobs.length > 0;
        if(outbox && notify)yield* outbox.enqueue(jobs.map(job=>({id:"sobol.stop."+job.stop_id,commandId:CommandId.make(job.stop_id),
          threadId:ThreadId.make(job.thread),request:{type:"sobol.scope.stop" as const,run:job.run}})));
      }
      return result;
    });
    if (sobolOperation(operation)?.kind === "query")
      return yield* officeReadTransaction(sql, input, request);
    const result = yield* sql.withTransaction(request);
    if (notify && outbox) yield* outbox.notifyAvailable();
    return result;
  });
  return sobolOperation(operation)?.kind === 'mutation' ? response.pipe(Effect.tap(() => Effect.sync(notifyOfficeCommit))) : response;
}
