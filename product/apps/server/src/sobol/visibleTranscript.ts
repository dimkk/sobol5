import { createHash } from "node:crypto";
import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { isRecord, type SobolIntent, type SobolTurn } from "./intent.ts";
import { putVisibleTranscript } from "./orgRestoreObjects.ts";
import { execute } from "./orgRuntime.ts";
import { recordVisibleMessageProgram } from "./orgTime.ts";

const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const secret =
  /(?:-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:bearer|basic)\s+[A-Za-z0-9_.+/=-]{8,}|\b(?:password|secret|api[-_ ]?key|access[-_ ]?token|authorization|cookie)["']?\s*[:=]\s*\S|\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})\b)/i;

type Row = {
  work_order_id: string;
  generation: number;
  run_id: string;
  message_id: string;
  role: string;
  updated_at: string;
  payload_json: string;
  credential_digest: string;
};

function retain(sql: SqlClient.SqlClient, row: Row) {
  return Effect.gen(function* () {
    const m: unknown = JSON.parse(row.payload_json);
    if (
      !isRecord(m) ||
      !m.text ||
      typeof m.text !== "string" ||
      (row.role !== "user" && row.role !== "assistant") ||
      m.role !== row.role ||
      m.streaming !== false ||
      m.createdBy !== (row.role === "user" ? "user" : "agent") ||
      (row.role === "assistant" && m.creationSource !== "provider") ||
      m.notification ||
      m.workflowScript ||
      m.idleCompaction ||
      m.delegatedCompletion ||
      m.linkedSender ||
      m.senderThreadId ||
      m.scheduledTaskId
    )
      return;
    const source = sha(
      JSON.stringify([
        row.work_order_id,
        row.generation,
        row.run_id,
        row.message_id,
      ]),
    );
    const metadata = {
      source,
      role: row.role,
      updatedAt: row.updated_at,
    } as const;
    const bytes = Buffer.byteLength(m.text);
    if (bytes > 8 * 1024 * 1024) {
      yield* execute(
        sql,
        recordVisibleMessageProgram(row.work_order_id, {
          ...metadata,
          omitted: "size",
        }),
      );
      return;
    }
    if (
      secret.test(m.text) ||
      [...m.text.matchAll(/(?<![A-Za-z0-9_-])(?:[a-f0-9]{64}|[A-Za-z0-9_-]{43})(?![A-Za-z0-9_-])/g)].some(
        ([token]) => sha(token) === row.credential_digest,
      )
    ) {
      yield* execute(
        sql,
        recordVisibleMessageProgram(row.work_order_id, {
          ...metadata,
          omitted: "credential",
        }),
      );
      return;
    }
    const text = m.text;
    const oid = yield* Effect.tryPromise(() => putVisibleTranscript(text));
    yield* execute(
      sql,
      recordVisibleMessageProgram(row.work_order_id, {
        ...metadata,
        sha256: sha(text),
        oid,
        ...(bytes <= 2048 ? { inline: text } : {}),
      }),
    );
  });
}

// Reads the just-projected canonical payload. Enclosing EventSink owns the transaction.
// No provider-native event, hidden context, attachment, command, or private SDK part is read.
export function captureVisibleUpdate(
  sql: SqlClient.SqlClient,
  threadId: string,
  messageId: string,
) {
  return Effect.gen(function* () {
    // Full T3 installs have this migration. Some upstream projection-only services do not.
    const installed =
      yield* sql`SELECT 1 FROM sqlite_schema WHERE type='table' AND name='sobol_visible_runs'`;
    if (!installed.length) return;
    const rows =
      yield* sql<Row>`SELECT e.work_order_id,e.generation,e.run_id,m.message_id,m.role,m.updated_at,m.payload_json,b.credential_digest
      FROM orchestration_v2_projection_messages m JOIN sobol_visible_runs e ON e.thread_id=m.thread_id AND (
       e.run_id=m.run_id OR (m.run_id IS NULL AND m.role='user' AND e.user_message_id=m.message_id))
       JOIN sobol_bindings b ON b.work_order_id=e.work_order_id AND b.generation=e.generation
      WHERE m.thread_id=${threadId} AND m.message_id=${messageId} AND m.streaming=0 AND m.role IN ('user','assistant')
       AND (m.node_id IS NULL OR m.node_id=e.root_node_id OR EXISTS (
        SELECT 1 FROM orchestration_v2_projection_turn_items t
        WHERE t.run_id=e.run_id AND t.thread_id=e.thread_id AND t.node_id=m.node_id
         AND t.provider_thread_id=b.provider_thread_id AND t.status='completed'
         AND t.type=CASE m.role WHEN 'user' THEN 'user_message' ELSE 'assistant_message' END
         AND json_extract(t.payload_json,'$.messageId')=m.message_id))`;
    for (const row of rows) yield* retain(sql, row);
    const jobs=yield* sql`SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_orders'`;
    if(!jobs.length)return;
    const [bound]=yield* sql`SELECT 1 FROM sobol_control_native_orders WHERE thread=${threadId} AND attempt IS NOT NULL`;
    if(!bound)return;
    const observed=yield* sql<Row>`SELECT j.order_id AS work_order_id,a.generation+1 AS generation,j.run AS run_id,
      m.message_id,m.role,m.updated_at,m.payload_json,j.credential_digest FROM sobol_control_native_orders j
      JOIN sobol_control_activations a ON a.id=j.activation
      JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
      JOIN orchestration_v2_projection_messages m ON m.thread_id=j.thread AND (m.run_id=j.run OR (m.run_id IS NULL AND m.role='user' AND m.message_id=j.message))
      WHERE j.thread=${threadId} AND m.message_id=${messageId} AND m.streaming=0 AND m.role IN ('user','assistant')
      AND (m.node_id IS NULL OR m.node_id=json_extract(r.payload_json,'$.rootNodeId') OR EXISTS (
        SELECT 1 FROM orchestration_v2_projection_turn_items t WHERE t.run_id=j.run AND t.thread_id=j.thread AND t.node_id=m.node_id
         AND t.provider_thread_id=j.provider_thread AND t.status='completed'
         AND t.type=CASE m.role WHEN 'user' THEN 'user_message' ELSE 'assistant_message' END
         AND json_extract(t.payload_json,'$.messageId')=m.message_id))`;
    for (const row of observed)yield* retain(sql,row);
  });
}

// For an admitted start only. The same native thread/session/provider/generation may enroll
// later admitted runs; the retained enrollment has no role in the production execution gate.
export function enrollVisibleTranscript(
  sql: SqlClient.SqlClient,
  intent: SobolIntent,
  turn: SobolTurn,
) {
  return Effect.gen(function* () {
    if (!intent.visibleTranscript) return;
    if (
      !intent.workOrderId.startsWith("s5.") ||
      !process.env.SOBOL_ORG_GIT_DIR?.startsWith("/")
    )
      return yield* Effect.fail(
        "visible_transcript_requires_tracked_order_and_private_git",
      );
    const rows = yield* sql<{
      user_id: string;
      root_id: string | null;
    }>`SELECT json_extract(r.payload_json,'$.userMessageId') AS user_id,
       json_extract(r.payload_json,'$.rootNodeId') AS root_id
      FROM sobol_bindings b JOIN orchestration_v2_projection_runs r ON r.thread_id=b.thread_id
      WHERE b.work_order_id=${intent.workOrderId} AND b.generation=${intent.generation}
       AND b.native_session_id=${turn.sessionID} AND b.provider_instance_id=${turn.providerInstanceId}
       AND b.thread_id=${turn.threadId} AND r.run_id=${turn.runId}
       AND json_extract(r.payload_json,'$.activeAttemptId')=${turn.attemptId}
       AND (b.run_id=r.run_id OR EXISTS(SELECT 1 FROM sobol_visible_runs e WHERE e.work_order_id=b.work_order_id AND e.run_id=b.run_id))`;
    const native = rows[0];
    if (!native || typeof native.user_id !== "string")
      return yield* Effect.fail("visible_transcript_unbound_turn");
    yield* sql`INSERT INTO sobol_visible_runs(run_id,thread_id,work_order_id,generation,user_message_id,root_node_id)
      VALUES(${turn.runId},${turn.threadId},${intent.workOrderId},${intent.generation},${native.user_id},${native.root_id})
      ON CONFLICT(run_id) DO NOTHING`;
    const enrollment =
      yield* sql`SELECT 1 FROM sobol_visible_runs WHERE run_id=${turn.runId} AND thread_id=${turn.threadId}
      AND work_order_id=${intent.workOrderId} AND generation=${intent.generation} AND user_message_id=${native.user_id}
      AND root_node_id IS ${native.root_id}`;
    if (!enrollment.length)
      return yield* Effect.fail("visible_transcript_enrollment_conflict");
    const beforeBind = yield* sql<{
      message_id: string;
    }>`SELECT message_id FROM orchestration_v2_projection_messages
       WHERE thread_id=${turn.threadId} AND (run_id=${turn.runId} OR (run_id IS NULL AND message_id=${native.user_id}))
       AND streaming=0 ORDER BY created_at,message_id`;
    for (const m of beforeBind)
      yield* captureVisibleUpdate(sql, turn.threadId, m.message_id);
  });
}
