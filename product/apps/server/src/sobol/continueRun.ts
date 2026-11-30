import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import type { SobolIntent, SobolTurn } from "./intent.ts";

export const bindNextRun = (
  sql: SqlClient.SqlClient,
  intent: SobolIntent,
  turn: SobolTurn,
  sequence: number,
  commandDigest: string,
) =>
  Effect.gen(function* () {
    const order = intent.workOrderId;
    if (!order.startsWith("s5."))
      return yield* Effect.fail("sobol_binding_conflict");
    // A native command receipt ties exactly one subsequent attempt to the unchanged grant and budget.
    const commandId = "sobol.continue:" + order + ":" + turn.attemptId;
    const [receipt] =
      yield* sql`SELECT command_type,sobol_command_digest,aggregate_id FROM orchestration_command_receipts WHERE command_id=${commandId}`;
    if (receipt) {
      if (
        receipt.command_type === "sobol.continue" &&
        receipt.sobol_command_digest === commandDigest &&
        receipt.aggregate_id === turn.runId
      )
        return;
      return yield* Effect.fail("sobol_continuation_conflict");
    }
    const [previous] = yield* sql`
      SELECT r.status AS runStatus, a.status AS attemptStatus
      FROM sobol_bindings b
      JOIN orchestration_v2_projection_run_attempts a ON a.thread_id=b.thread_id AND a.provider_thread_id=b.provider_thread_id
      JOIN orchestration_v2_projection_runs r ON r.run_id=a.run_id AND r.thread_id=a.thread_id
      LEFT JOIN orchestration_command_receipts c ON c.command_id='sobol.continue:'||b.work_order_id||':'||a.attempt_id
        AND c.command_type='sobol.continue' AND c.aggregate_id=r.run_id AND c.sobol_command_digest=b.command_digest
      WHERE b.work_order_id=${order} AND ((a.run_id=b.run_id AND a.attempt_id=b.attempt_id) OR c.command_id IS NOT NULL)
      ORDER BY COALESCE(c.result_sequence,-1) DESC LIMIT 1`;
    if (
      previous?.runStatus !== "completed" ||
      previous?.attemptStatus !== "completed"
    )
      return yield* Effect.fail("sobol_previous_turn_incomplete");
    const [unsettled] =
      yield* sql`SELECT 1 FROM sobol_model_attempts WHERE work_order_id=${order} AND generation=${intent.generation} AND state='unknown' LIMIT 1`;
    if (unsettled) return yield* Effect.fail("sobol_previous_model_unsettled");
    const [current] =
      yield* sql`SELECT 1 FROM orchestration_v2_projection_runs r
      JOIN orchestration_v2_projection_run_attempts a ON a.run_id=r.run_id AND a.thread_id=r.thread_id
      WHERE r.thread_id=${turn.threadId} AND r.run_id=${turn.runId} AND a.attempt_id=${turn.attemptId}
        AND a.provider_thread_id=${turn.providerThreadId} AND a.status='running' AND r.status='running'
        AND json_extract(r.payload_json,'$.activeAttemptId')=a.attempt_id`;
    if (!current) return yield* Effect.fail("sobol_continuation_not_current");
    yield* sql`INSERT INTO orchestration_command_receipts
      (command_id,aggregate_kind,aggregate_id,command_type,accepted_at,result_sequence,status,error,sobol_command_digest)
      VALUES (${commandId},'run',${turn.runId},'sobol.continue',strftime('%Y-%m-%dT%H:%M:%fZ','now'),${sequence},'accepted',NULL,${commandDigest})`;
  });
