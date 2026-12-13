import { CommandId, ThreadId } from "@t3tools/contracts";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import type { EffectOutboxV2Shape } from "../orchestration-v2/EffectOutbox.ts";
import { execute } from "./orgRuntime.ts";
import { nextNativeOrder, settleOfficeNativeUsage, terminalWorkspace } from "./officeNativeAdmission.ts";
import { finishMeasuredInterruption } from "./officeInterruptedUsage.ts";
import { notifyOfficeCommit } from "./officeSignal.ts";

// The deadline starts at durable completion, never at submission. A silent
// provider may still be executing. Never infer success or retry its request.
export const completionGraceMs = 60_000;
export const recoverOfficeCompletions = (
  sql: SqlClient.SqlClient, outbox: EffectOutboxV2Shape, nowMs: number,
) => sql.withTransaction(Effect.gen(function* () {
  const [installed] = yield* sql`SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_orders'`;
  if (!installed) return false;
  const cutoff = new Date(nowMs - completionGraceMs).toISOString();
  // Only the last admitted sibling can release the queue. Ignore old
  // generations, explicit stops, unresolved settlements and existing claims.
  const due = yield* sql<{thread:string, activation:string, settled:number}>`
    SELECT j.thread,j.activation,j.settled FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation AND a.status IN ('ready','running')
    JOIN sobol_control_branches b ON b.branch=a.branch AND b.generation=a.generation+1
    JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
    JOIN orchestration_v2_projection_run_attempts t ON t.run_id=r.run_id AND t.thread_id=j.thread AND t.attempt_id=j.attempt
    WHERE j.usage_problem IS NULL AND r.status IN ('completed','failed','cancelled','interrupted')
      AND t.status IN ('completed','failed','cancelled','interrupted')
      AND julianday(r.completed_at)<=julianday(${cutoff})
      AND NOT EXISTS (SELECT 1 FROM orchestration_v2_effect_outbox e WHERE e.effect_id='sobol.activate.after.'||j.thread)
      AND NOT EXISTS (SELECT 1 FROM sobol_control_native_orders n WHERE n.activation=j.activation
        AND n.thread>j.thread AND (n.submitted=1 OR n.attempt IS NOT NULL OR n.settled=1))
      AND ((j.settled=0 AND (SELECT json_extract(o.body,'$.state') FROM sobol_control_native_observations o
            WHERE o.branch=a.branch AND o.subject=j.order_key AND o.thread=j.thread ORDER BY o.seq DESC LIMIT 1)='running')
        OR (j.settled=1 AND a.status='ready' AND EXISTS (SELECT 1 FROM sobol_control_native_orders n
            WHERE n.activation=j.activation AND n.thread>j.thread AND n.settled=0)))
    ORDER BY r.completed_at,j.thread LIMIT 16`;
  for (const previous of due) {
    const next = yield* execute(sql, previous.settled
      ? nextNativeOrder(previous.activation)
      : settleOfficeNativeUsage(previous.thread));
    if (yield* execute(sql, terminalWorkspace(previous.thread))) {
      const id = "sobol.seal." + previous.thread;
      yield* outbox.enqueue([{ id, threadId: ThreadId.make(previous.thread),
        commandId: CommandId.make(id), request: { type: "sobol.order.seal" } }]);
    }
    // Same unique outbox key and same dispatch command as the callback. The
    // normal activation worker still checks the current principal and grants.
    if (next) yield* outbox.enqueue([{ id: "sobol.activate.after." + previous.thread,
      threadId: ThreadId.make(next.thread), commandId: CommandId.make(next.operation),
      request: { type: "sobol.scope.activate", operationId: next.operation } }]);
  }
  // Older builds recorded failed turns without reconciling their settled
  // physical requests. A subsequent pause may have cancelled the activation.
  // Reconcile accounting only, never reissue the failed turn or wake a stopped
  // activation. A current ready sibling still goes through the normal poll.
  const failed = yield* sql<{thread:string}>`
    SELECT j.thread FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation
    JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
    JOIN orchestration_v2_projection_run_attempts t ON t.run_id=j.run AND t.attempt_id=j.attempt AND t.thread_id=j.thread
    WHERE j.instance='opencode' AND j.settled=0 AND j.usage_problem IS NULL AND j.sealed_tree IS NOT NULL
      AND r.status='failed' AND t.status='failed' AND julianday(r.completed_at)<=julianday(${cutoff})
      AND EXISTS (SELECT 1 FROM sobol_control_native_observations o WHERE o.thread=j.thread
        AND o.seq=(SELECT MAX(seq) FROM sobol_control_native_observations WHERE branch=a.branch AND subject=j.order_key)
        AND json_extract(o.body,'$.state')='failed')
    ORDER BY r.completed_at,j.thread LIMIT 16`;
  let changed = due.length > 0;
  for (const job of failed) {
    if (yield* execute(sql,finishMeasuredInterruption(job.thread,"failed"))) changed=true;
  }
  return changed;
})).pipe(Effect.flatMap(changed => changed
  ? outbox.notifyAvailable().pipe(Effect.andThen(Effect.sync(notifyOfficeCommit))) : Effect.void));
