import { assertOfficeHostCanRun } from "./officeHostAuthority.ts";
import { parseInstanceId } from "./orgTime.ts";
import { completionClaim, enrollmentKey, enrollmentDigest } from "./completion.ts";
import { lineEdit, lineReservation } from "./scopedLineEdit.ts";
import { bindNextRun } from "./continueRun.ts";
import { providerGrant } from "@t3tools/shared/sobolLaunchGrant";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import {
  checkTurn,
  credentialMatches,
  digest,
  validateTool,
  type SobolIntent,
  type SobolTurn,
} from "./intent.ts";
import { enrollVisibleTranscript } from "./visibleTranscript.ts";
import { activeModel, execute, retainNativeFacts } from "./orgRuntime.ts";
import { handlePlan, shellPlanReady } from "./plan.ts";
import { handleModelAdmission } from "./modelAdmission.ts";

/** Check immutable enrollment history inside the same writer transaction as native dispatch. */
export const assertOrdinaryNativeTurn = Effect.fn("assertOrdinaryNativeTurn")(function* (sql: SqlClient.SqlClient, turn: SobolTurn) {
    const [enrollment] = yield* sql`
      SELECT 1 FROM orchestration_events
      WHERE aggregate_kind='sobol' AND event_type='sobol.order.bound' AND (
        json_extract(payload_json, '$.record.thread_id')=${turn.threadId}
        OR json_extract(payload_json, '$.record.run_id')=${turn.runId}
        OR json_extract(payload_json, '$.record.provider_thread_id')=${turn.providerThreadId}
        OR (json_extract(payload_json, '$.record.provider_instance_id')=${turn.providerInstanceId}
          AND json_extract(payload_json, '$.record.native_session_id')=${turn.sessionID})
      ) LIMIT 1`;
    if (enrollment) return yield* Effect.fail("missing_sobol_intent");
  });

/** EventSink calls this in the same transaction as the native run-start projections. */
export const bindTurn = (
  sql: SqlClient.SqlClient,
  intent: SobolIntent,
  turn: SobolTurn,
  sequence: number,
) =>
  Effect.gen(function* () {
    yield* Effect.try(() => checkTurn(intent, turn));
    yield* activeModel(sql, intent.workOrderId, turn.model, intent);
    const commandId = `sobol.bind:${intent.commandId}`;
    const commandDigest = digest(JSON.stringify(intent));
    const [existing] = yield* sql<{
      command_digest: string;
      run_id: string;
      attempt_id: string;
      native_session_id: string;
      provider_thread_id: string;
    }>`SELECT command_digest, run_id, attempt_id, native_session_id, provider_thread_id
      FROM sobol_bindings WHERE command_id = ${commandId}`;
    if (existing) {
      if (
        existing.command_digest === commandDigest &&
        existing.run_id === turn.runId &&
        existing.attempt_id === turn.attemptId &&
        existing.native_session_id === turn.sessionID &&
        existing.provider_thread_id === turn.providerThreadId
      )
        return;
      if (existing.command_digest === commandDigest && existing.native_session_id === turn.sessionID &&
          existing.provider_thread_id === turn.providerThreadId && existing.run_id !== turn.runId && existing.attempt_id !== turn.attemptId) {
        yield* bindNextRun(sql,intent,turn,sequence,commandDigest);
        if (intent.visibleTranscript) yield* enrollVisibleTranscript(sql,intent,turn);
        return;
      }
      return yield* Effect.fail("sobol_binding_conflict");
    }
    yield* sql`INSERT INTO orchestration_command_receipts
      (command_id,aggregate_kind,aggregate_id,command_type,accepted_at,result_sequence,status,error,sobol_command_digest)
      VALUES (${commandId},'thread',${turn.threadId},'sobol.bind',strftime('%Y-%m-%dT%H:%M:%fZ','now'),${sequence},'accepted',NULL,${commandDigest})`;
    yield* sql`INSERT INTO sobol_bindings
      (work_order_id,generation,command_id,command_digest,thread_id,run_id,attempt_id,provider_instance_id,
       provider_thread_id,native_session_id,worker_id,credential_digest,criteria_digest,artifact_digest,
       fixture_url,max_model_attempts,allowed_commands,browser_url)
      VALUES (${intent.workOrderId},${intent.generation},${commandId},${commandDigest},${turn.threadId},${turn.runId},
       ${turn.attemptId},${intent.providerInstanceId},${turn.providerThreadId},${turn.sessionID},${intent.workerId},
       ${intent.credentialDigest},${intent.criteriaDigest},${intent.artifactDigest},${intent.fixtureUrl},${intent.maxModelAttempts},${JSON.stringify(intent.allowedCommands)},${intent.browserUrl ?? null})`;
    yield* retainNativeFacts(sql, intent.workOrderId);
    if (intent.visibleTranscript) yield* enrollVisibleTranscript(sql, intent, turn);
  });

export const admit = (
  sql: SqlClient.SqlClient,
  authorization: string | undefined,
  body: Record<string, unknown>,
) =>
  sql.withTransaction(
    Effect.gen(function* () {
      if (
        typeof body.workOrderId !== "string" ||
        typeof body.generation !== "number" ||
        !Number.isSafeInteger(body.generation) ||
        typeof body.sessionID !== "string"
      )
        return yield* Effect.fail("invalid_sobol_admission");
      if (body.kind === "plan.receipt") {
        // Historical receipts prove prior commits. Reading one never grants a new execution permit.
        const [principal] = yield* sql<{
          credential: string;
        }>`SELECT credential_digest AS credential FROM sobol_bindings WHERE work_order_id=${body.workOrderId} AND generation=${body.generation} AND native_session_id=${body.sessionID}`;
        if (!principal || !credentialMatches(authorization, principal.credential))
          return yield* Effect.fail("admission_denied");
        return yield* handlePlan(
          sql,
          { workOrderId: body.workOrderId, generation: body.generation },
          body,
        );
      }
      if (body.kind === "model.settle") {
        // A paused or just-finished run still owes accounting for an existing reservation.
        const [p] = yield* sql<{
          credential: string; workerId: string; fixtureUrl: string; maxModelAttempts: number;
        }>`SELECT credential_digest AS credential,worker_id AS workerId,fixture_url AS fixtureUrl,max_model_attempts AS maxModelAttempts
           FROM sobol_bindings WHERE work_order_id=${body.workOrderId} AND generation=${body.generation} AND native_session_id=${body.sessionID}`;
        if (!p || !credentialMatches(authorization, p.credential)) return yield* Effect.fail("admission_denied");
        const settled = yield* handleModelAdmission(sql, { ...p, workOrderId: body.workOrderId, generation: body.generation }, body);
        if (settled.allowed) yield* retainNativeFacts(sql, body.workOrderId);
        return settled;
      }
      const bound = parseInstanceId(body.workOrderId);
      if (bound) {
        const [host] = yield* sql<{branch:string}>`SELECT branch FROM sobol_org_branches WHERE namespace=${bound.namespace}`;
        if (!host) return yield* Effect.fail("admission_denied");
        yield* execute(sql,assertOfficeHostCanRun(host.branch));
      }
      const prompt = typeof body.turnPrompt === "string" ? body.turnPrompt : null;
      const [row] = yield* sql<{
        workerId: string;
        credentialDigest: string;
        fixtureUrl: string;
        maxModelAttempts: number;
        commands: string;
        threadId: string;
        runId: string;
        attemptId: string;
        bindingDigest: string;
        nativeSelection: string | null;
        providerInstanceId: string;
        browserUrl: string | null;
      }>`SELECT b.thread_id AS threadId,r.run_id AS runId,a.attempt_id AS attemptId,b.command_digest AS bindingDigest,
       b.worker_id AS workerId, b.credential_digest AS credentialDigest, b.fixture_url AS fixtureUrl,
       b.provider_instance_id AS providerInstanceId, json_extract(r.payload_json,'$.modelSelection.model') AS nativeSelection,
       b.max_model_attempts AS maxModelAttempts, b.allowed_commands AS commands,b.browser_url AS browserUrl
       FROM sobol_bindings b
       JOIN orchestration_v2_projection_threads t ON t.thread_id=b.thread_id
        AND t.deleted_at IS NULL AND t.archived_at IS NULL AND t.active_provider_thread_id=b.provider_thread_id
       JOIN orchestration_v2_projection_runs r ON r.thread_id=b.thread_id AND r.status='running'
       JOIN orchestration_v2_projection_run_attempts a ON a.attempt_id=json_extract(r.payload_json,'$.activeAttemptId') AND a.run_id=r.run_id
        AND a.provider_thread_id=b.provider_thread_id AND a.thread_id=b.thread_id AND a.status='running'
       JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id=b.provider_thread_id
        AND p.thread_id=b.thread_id AND p.status='active' AND p.owner_node_id IS NULL
        AND json_extract(p.payload_json,'$.providerInstanceId')=b.provider_instance_id
        AND json_extract(p.payload_json,'$.nativeThreadRef.strength')='strong'
        AND json_extract(p.payload_json,'$.nativeThreadRef.nativeId')=b.native_session_id
       WHERE b.work_order_id=${body.workOrderId} AND b.generation=${body.generation} AND b.native_session_id=${body.sessionID}
         AND ((b.run_id=r.run_id AND b.attempt_id=a.attempt_id AND (${prompt} IS NULL OR ${prompt}='msg_t3_turn_'||b.native_session_id||':'||a.attempt_id)) OR
           (${prompt}='msg_t3_turn_'||b.native_session_id||':'||a.attempt_id AND EXISTS (
             SELECT 1 FROM orchestration_command_receipts c WHERE c.command_id='sobol.continue:'||b.work_order_id||':'||a.attempt_id
             AND c.command_type='sobol.continue' AND c.aggregate_id=r.run_id AND c.status='accepted' AND c.sobol_command_digest=b.command_digest)))`;
      if (!row || !credentialMatches(authorization, row.credentialDigest))
        return yield* Effect.fail("admission_denied");
      const selection = activeModel(sql, body.workOrderId, row.nativeSelection, {
        workerId: row.workerId,
        generation: body.generation,
        providerInstanceId: row.providerInstanceId,
        credentialDigest: row.credentialDigest,
      });
      if (body.kind === "completion.claim") {
        const scope = { workOrderId: body.workOrderId, generation: body.generation, sessionID: body.sessionID };
        const canContinue = yield* Effect.isSuccess(selection);
        return yield* execute(sql, completionClaim(scope, row, body.stopMessageId, canContinue));
      }
      const expectedModel = yield* selection;
      const binding = {
        workOrderId: body.workOrderId,
        generation: body.generation,
        workerId: row.workerId,
      };
      if (body.kind === "model.reserve") {
        const reserved = yield* handleModelAdmission(
          sql,
          {
            ...binding,
            expectedModel,
            fixtureUrl: row.fixtureUrl,
            maxModelAttempts: row.maxModelAttempts,
          },
          body,
        );
        if (reserved.allowed) yield* retainNativeFacts(sql, binding.workOrderId);
        return reserved;
      }
      if (body.kind === "plan.capture" || body.kind === "plan.record") {
        const plan = yield* handlePlan(
          sql,
          { workOrderId: binding.workOrderId, generation: binding.generation },
          body,
        );
        if (body.kind === "plan.record" && plan.allowed) yield* retainNativeFacts(sql, binding.workOrderId);
        return plan;
      }
      if (
        (body.tool === "shell" || body.tool === "replaceLine") &&
        !(yield* shellPlanReady(sql, binding.workOrderId, binding.generation, body.contextKey))
      )
        return yield* Effect.fail("canonical_plan_required");
      if (body.kind !== undefined) return yield* Effect.fail("unsupported_action");
      if (body.tool === "replaceLine") {
        const edit=yield* Effect.try(()=>lineEdit(body.input, JSON.parse(row.commands)));
        const invocationId=body.invocationId;
        if (typeof invocationId!=="string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/.test(invocationId))
          return yield* Effect.fail("invalid_edit_invocation");
        // The common reservation keeps native tool counters, pause watermarks and
        // pre-existing event projections exact. The adjacent fact binds the complete edit.
        yield* sql`INSERT INTO sobol_tool_reservations(work_order_id,generation,invocation_id,action_digest)
            VALUES(${binding.workOrderId},${binding.generation},${invocationId},${lineReservation(edit.grant)})`;
        yield* sql`INSERT INTO sobol_scoped_line_edits(work_order_id,generation,invocation_id,source_digest,body)
            VALUES(${binding.workOrderId},${binding.generation},${invocationId},${edit.source},${JSON.stringify({...edit,invocationId})})`;
        yield* retainNativeFacts(sql,binding.workOrderId);
        return {allowed:true as const,...binding,invocationId,sourceDigest:edit.source,editDigest:edit.action};
      }
      const { invocationId, actionDigest } = yield* Effect.try(() =>
        validateTool(body, JSON.parse(row.commands), row.browserUrl),
      );
      // A committed reservation whose reply was lost cannot authorize a second start.
      yield* sql`INSERT INTO sobol_tool_reservations (work_order_id,generation,invocation_id,action_digest)
      VALUES (${binding.workOrderId},${binding.generation},${invocationId},${actionDigest})`;
      yield* retainNativeFacts(sql, binding.workOrderId);
      return { allowed: true as const, ...binding, invocationId };
    }),
  );

// Keep the original binding fact readable by the 123 reducer. Record the frozen profile in a second fact in the same native commit.
export const bindProfile = (
  sql: SqlClient.SqlClient,
  intent: SobolIntent,
  turn: SobolTurn,
  sequence: number,
) =>
  Effect.gen(function* () {
    const { planEnabled, completionEnabled, ...base } = intent;
    const scoped = yield* Effect.try(() => providerGrant(intent.providerInstanceId));
    if ((planEnabled === true) !== (scoped ? scoped.intent.planEnabled === true : process.env.SOBOL_PLAN_PROFILE === "1"))
      return yield* Effect.fail("plan_profile_mismatch");
    const requested = completionEnabled === true;
    const granted = scoped ? scoped.intent.completionEnabled === true : process.env.SOBOL_COMPLETION_PROFILE === "1";
    if ((requested && (!granted || !planEnabled || !intent.workOrderId.startsWith("s5."))) ||
        (scoped && requested !== granted)) return yield* Effect.fail("completion_profile_mismatch");
    const enrollment = enrollmentKey(intent.workOrderId, intent.generation);
    const [old] = yield* sql<{
      enabled: number;
      completion: number;
    }>`SELECT EXISTS(SELECT 1 FROM sobol_plan_profiles p WHERE p.work_order_id=b.work_order_id) AS enabled, EXISTS(SELECT 1 FROM orchestration_command_receipts WHERE command_id=${enrollment} AND command_type='sobol.completion.enable') AS completion FROM sobol_bindings b WHERE command_id=${"sobol.bind:" + intent.commandId}`;
    if (old && Boolean(old.enabled) !== (planEnabled === true))
      return yield* Effect.fail("immutable_plan_profile");
    if (old && Boolean(old.completion) !== requested)
      return yield* Effect.fail("immutable_completion_profile");
    yield* bindTurn(sql, base, turn, sequence);
    if (!old && requested) {
      const enrolled = enrollmentDigest(digest(JSON.stringify(base)), enrollment);
      yield* sql`INSERT INTO orchestration_command_receipts
        (command_id,aggregate_kind,aggregate_id,command_type,accepted_at,result_sequence,status,error,sobol_command_digest)
        VALUES(${enrollment},'thread',${turn.threadId},'sobol.completion.enable',strftime('%Y-%m-%dT%H:%M:%fZ','now'),${sequence},'accepted',NULL,${enrolled})`;
    }
    if (!old && planEnabled)
      yield* sql`INSERT INTO sobol_plan_profiles(work_order_id,generation,current_revision) VALUES (${intent.workOrderId},${intent.generation},0)`;
  });
