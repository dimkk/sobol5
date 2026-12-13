import { createHash, randomBytes } from "node:crypto";
import { CommandId, ThreadId } from "@t3tools/contracts";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { EffectOutboxV2 } from "../orchestration-v2/EffectOutbox.ts";
import { provisionedPreview } from "./officeWorkerCapture.ts";
import { managedPlanInput, recordManagedPlanPost } from "./officeNativePlan.ts";
import { checkDelegatedOrder } from "./delegation.ts";
import { validAttemptId, validDigest, validRequestKind, validUsage } from "./fixturePolicyV1.ts";
import { fail, rows, type Program } from "./officeAuthority.ts";
import { historicalOrgGraph } from "./orgTime.ts";
import { chargeOfficeAttempt, dispatchAccount } from "./officeBudget.ts";
import { finishMeasuredInterruption } from "./officeInterruptedUsage.ts";
import { nativeOfficePhysicalActor, nextNativeOrder, settleOfficeNativeUsage, type NativeWake } from "./officeNativeAdmission.ts";
import { notifyOfficeCommit } from "./officeSignal.ts";
import { execute } from "./orgRuntime.ts";
import { automaticReceipt, queuedAutomatic } from "./officeAutomatic.ts";

const sha = (value: string) => createHash("sha256").update(value).digest("hex");
const denied = { allowed: false } as const;

export function* issuePhysicalGrant(thread: string, attempt: string): Program<{bearer:string;workOrderId:string;generation:number;maxWallMs?:number;managedWorkPlan?:true;workerCapture?:true}> {
  const [job] = yield* rows(`SELECT j.order_id,j.order_key,j.prompt,j.previous_thread,j.repair_marker,j.repair_evidence,a.branch,a.generation+1 AS generation FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation WHERE j.thread=? AND j.attempt=?`,thread,attempt);
  if (!job) throw new Error("No current issued turn for physical admission.");
  const account = dispatchAccount(yield* historicalOrgGraph(String(job.branch)),String(job.order_key));
  const bearer = randomBytes(32).toString("hex");
  yield* rows("INSERT INTO sobol_control_native_grants(thread,turn_attempt,bearer_sha,wall_ceiling) VALUES(?,?,?,?)", thread, attempt, sha(bearer),account.maxWallMs??null);
  return {bearer,workOrderId:String(job.order_id),generation:Number(job.generation),...((yield* managedPlanInput(job))?{managedWorkPlan:true as const}:{}),...((yield* provisionedPreview(job))?{workerCapture:true as const}:{}),...(account.maxWallMs ? {maxWallMs:account.maxWallMs} : {})};
}

function safeEndpoint(endpoint: unknown): endpoint is string {
  if (typeof endpoint !== "string" || endpoint.length > 1024) return false;
  try {
    const u = new URL(endpoint);
    return !u.username && !u.password && !u.search && !u.hash && u.href === endpoint &&
      (u.protocol === "https:" || (u.protocol === "http:" && ["127.0.0.1", "[::1]"].includes(u.hostname)));
  } catch { return false; }
}

export function* physicalAdmission(bearer: string, body: Record<string, unknown>,
    onWake?:(previous:string,next:NativeWake)=>void): Program<
  typeof denied | { allowed: true; attemptID: string; logicalID: string; bodyDigest: string; turnAttempt: string; workOrderId: string; generation: number }
> {
  const { attemptID, logicalID, bodyDigest, rootSession, sessionID, model, endpoint, requestKind,
    turnAttempt, maxInputTokens, maxOutputTokens, maxWallMs } = body;
  if (!/^[0-9a-f]{64}$/.test(bearer) || !validAttemptId(attemptID) || !validAttemptId(logicalID) ||
      !validDigest(bodyDigest) || !validRequestKind(requestKind) || !safeEndpoint(endpoint) ||
      typeof rootSession !== "string" || typeof sessionID !== "string" || sessionID.length > 192 || !sessionID ||
      typeof model !== "string" || typeof turnAttempt !== "string" || !validUsage(maxInputTokens) ||
      !validUsage(maxOutputTokens) || !maxOutputTokens || !validUsage(maxWallMs) || !maxWallMs) return denied;

  const [job] = yield* rows(`SELECT j.*,a.branch,a.generation+1 AS generation,g.wall_ceiling
    FROM sobol_control_native_grants g JOIN sobol_control_native_orders j ON j.thread=g.thread AND j.attempt=g.turn_attempt
    JOIN sobol_control_activations a ON a.id=j.activation
    WHERE g.bearer_sha=? AND g.turn_attempt=? AND j.native_session=? AND j.model=?`,
    sha(bearer), turnAttempt, rootSession, model);
  if (!job || (job.wall_ceiling!==null && maxWallMs>Number(job.wall_ceiling))) return denied;
  const receipt = { allowed: true as const, attemptID, logicalID, bodyDigest, turnAttempt, workOrderId:String(job.order_id), generation: Number(job.generation) };
  if (body.kind === "office.model.reserve") {
    // A long-running agent may ask for another inference after its exam expires.
    // Outstanding reservations still have to settle at their original prices.
    if(automaticReceipt(job)!==undefined)
      queuedAutomatic(yield* historicalOrgGraph(String(job.branch)),job);
    // The local first-run envelope never authorizes a remote model, including
    // after a child allocation or a switch to another provider instance.
    if(!["127.0.0.1","[::1]"].includes(new URL(endpoint).hostname)){
      const payer=dispatchAccount(yield* historicalOrgGraph(String(job.branch)),String(job.order_key));
      if(payer.loopbackOnly)return denied;
    }
    const actor = yield* nativeOfficePhysicalActor(String(job.thread),String(job.instance),String(job.credential_id));
    if (!actor || actor.workOrder !== job.order_id ||
        !(yield* checkDelegatedOrder(String(job.branch), String(job.order_key), String(job.order_id)))) return denied;
    if ((yield* rows("SELECT 1 FROM sobol_control_charges WHERE attempt=?",attemptID)).length) return denied;
    if (actor.continuationID) {
      const observed = body.completedOfficeOperations;
      if (requestKind !== "primary" || sessionID !== rootSession || !Array.isArray(observed) ||
          observed.length !== 1 || observed[0] !== actor.continuationID ||
          (yield* rows("SELECT 1 FROM sobol_control_keeper_continuations WHERE operation=?",actor.continuationID)).length) return denied;
    }
    yield* chargeOfficeAttempt(String(job.order_id),attemptID,"reserve",0,0,
      { inputTokens:maxInputTokens, outputTokens:maxOutputTokens, wallTimeMs:maxWallMs },String(job.model_id));
    yield* rows(`INSERT INTO sobol_control_native_physical(attempt,turn_attempt,work_order_id,generation,
      logical_id,session_id,model,endpoint,kind,body_digest,max_input,max_output,max_wall)
      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)`,attemptID,turnAttempt,String(job.order_id),Number(job.generation),
      logicalID,sessionID,model,endpoint,requestKind,bodyDigest,maxInputTokens,maxOutputTokens,maxWallMs);
    yield* recordManagedPlanPost(job,attemptID,sessionID,requestKind,body.planContext);
    if (actor.continuationID) yield* rows("INSERT INTO sobol_control_keeper_continuations(operation,attempt) VALUES(?,?)",actor.continuationID,attemptID);
    return receipt;
  }
  // Reconciliation after a pause can settle the precise existing liability.
  // It never receives a new dispatch authorization.
  if (body.kind !== "office.model.settle" || !validUsage(body.inputTokens) || !validUsage(body.outputTokens) ||
      body.inputTokens > maxInputTokens || body.outputTokens > maxOutputTokens) return denied;
  const [prior] = yield* rows(`SELECT 1 FROM sobol_control_native_physical WHERE attempt=? AND turn_attempt=?
    AND work_order_id=? AND generation=? AND logical_id=? AND session_id=? AND model=? AND endpoint=? AND kind=?
    AND body_digest=? AND max_input=? AND max_output=? AND max_wall=?`,attemptID,turnAttempt,String(job.order_id),
    Number(job.generation),logicalID,sessionID,model,endpoint,requestKind,bodyDigest,maxInputTokens,maxOutputTokens,maxWallMs);
  if (!prior) return denied;
  yield* chargeOfficeAttempt(String(job.order_id),attemptID,"settle",body.inputTokens,body.outputTokens);
  // A complete terminal aggregate may have reached T3 before the final
  // physical receipt. Recheck that exact aggregate, including every hold.
  // An interruption without an aggregate has a separate, stricter proof.
  const thread=String(job.thread);
  let next:NativeWake|undefined;
  if(job.usage_problem==="OUTCOME_UNKNOWN")next=yield* settleOfficeNativeUsage(thread);
  else if((yield* finishMeasuredInterruption(thread)) || (yield* finishMeasuredInterruption(thread,"failed")))next=yield* nextNativeOrder(String(job.activation));
  if(next){
    if(!onWake)fail("TEMPORARILY_UNAVAILABLE","The next order requires a durable activation queue.");
    onWake(thread,next);
  }
  return receipt;
}

export const admitNativePhysical = (sql: SqlClient.SqlClient, authorization: string, body: Record<string, unknown>) =>
  sql.withTransaction(Effect.gen(function*(){
    const wakes:Array<NativeWake & {previous:string}>=[];
    const reply=yield* execute(sql,physicalAdmission(authorization.slice(7),body,
      (previous,next)=>wakes.push({...next,previous})));
    if(!wakes.length)return {reply,notify:Effect.void};
    // Same durable identity as EventSink. Either delivery order must settle
    // and enqueue in one transaction. Never expose the next thread on HTTP.
    const outbox=yield* Effect.withFiber(f=>Effect.succeed(Context.getOrUndefined(f.context,EffectOutboxV2)));
    if(!outbox)return yield* Effect.fail("TEMPORARILY_UNAVAILABLE");
    yield* outbox.enqueue(wakes.map(next=>({id:"sobol.activate.after."+next.previous,
      threadId:ThreadId.make(next.thread),commandId:CommandId.make(next.operation),
      request:{type:"sobol.scope.activate" as const,operationId:next.operation}})));
    return {reply,notify:outbox.notifyAvailable().pipe(Effect.andThen(Effect.sync(notifyOfficeCommit)))};
  })).pipe(
    Effect.flatMap(({reply,notify})=>Effect.as(notify,reply)),
    Effect.catchCause(() => Effect.succeed(denied)),
  );
