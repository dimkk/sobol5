import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { summary, type ReviewFact } from "./reviewProof.ts";
import { digest } from "./intent.ts";
import {
  canonicalPlan,
  planCommandDigest,
  planCommandId,
  planIdentifier as id,
} from "./planFormat.ts";
type Scope = { workOrderId: string; generation: number };
const refused = { allowed: false } as const;
const conflict = (revision: number) =>
  ({ allowed: false, error: "stale_plan", planRevision: revision }) as const;
export const handlePlan = (sql: SqlClient.SqlClient, scope: Scope, body: Record<string, unknown>) =>
  Effect.gen(function* () {
    const { workOrderId, generation } = scope;
    const { contextKey, invocationId, expectedRevision } = body;
    if (!id(contextKey)) return refused;
    const [profile] = yield* sql<{
      current_revision: number;
      criteria_digest: string;
      artifact_digest: string;
    }>`SELECT p.current_revision,b.criteria_digest,b.artifact_digest
      FROM sobol_plan_profiles p JOIN sobol_bindings b USING(work_order_id,generation)
      WHERE p.work_order_id=${workOrderId} AND p.generation=${generation}`;
    if (!profile) return refused;
    if (body.kind === "plan.capture") {
      yield* sql`INSERT INTO sobol_plan_contexts(work_order_id,generation,context_key,expected_revision)
        SELECT ${workOrderId},${generation},${contextKey},${profile.current_revision} WHERE NOT EXISTS(
          SELECT 1 FROM sobol_plan_contexts WHERE work_order_id=${workOrderId} AND generation=${generation} AND context_key=${contextKey})`;
      const [capture] = yield* sql<{
        expected_revision: number;
        digest: string | null;
        body: string | null;
      }>`SELECT c.expected_revision,v.digest,b.body FROM sobol_plan_contexts c
        LEFT JOIN sobol_plan_versions v ON v.work_order_id=c.work_order_id AND v.generation=c.generation AND v.revision=c.expected_revision
        LEFT JOIN sobol_plan_blobs b ON b.digest=v.digest
        WHERE c.work_order_id=${workOrderId} AND c.generation=${generation} AND c.context_key=${contextKey}`;
      if (
        !capture ||
        (capture.expected_revision > 0 &&
          (!capture.body ||
            !capture.digest ||
            digest(capture.body) !== capture.digest ||
            canonicalPlan(JSON.parse(capture.body)) !== capture.body))
      )
        return refused;
      const [review] = yield* sql<{record:string}>`SELECT json_extract(payload_json,'$.record') AS record FROM orchestration_events
        WHERE aggregate_kind='sobol' AND event_type='sobol.review.recorded' AND correlation_id=${workOrderId}
        AND json_extract(payload_json,'$.record.command.generation')=${generation} ORDER BY sequence DESC LIMIT 1`;
      const lastReview = review ? yield* Effect.try(() => summary(JSON.parse(review.record) as ReviewFact)) : null;
      return {
        allowed: true,
        ...scope,
        contextKey,
        ...(lastReview ? { lastReview } : {}),
        planRevision: capture.expected_revision,
        planRef: capture.digest ? "sha256:" + capture.digest : null,
        plan: capture.body ? JSON.parse(capture.body) : null,
        criteriaRef: "sha256:" + profile.criteria_digest,
        artifactRef: "sha256:" + profile.artifact_digest,
      };
    }
    if (
      (body.kind !== "plan.record" && body.kind !== "plan.receipt") ||
      !id(invocationId) ||
      typeof expectedRevision !== "number" ||
      !Number.isSafeInteger(expectedRevision) ||
      expectedRevision < 0
    )
      return refused;
    const blob = yield* Effect.try(() => canonicalPlan(body.plan));
    const hash = digest(blob);
    if (hash !== body.digest) return refused;
    const commandDigest = planCommandDigest(
      workOrderId,
      generation,
      contextKey,
      invocationId,
      expectedRevision,
      hash,
    );
    const commandId = planCommandId(workOrderId, generation, invocationId);
    const ack = (revision: number) => ({
      allowed: true,
      ...scope,
      contextKey,
      invocationId,
      expectedRevision,
      planRevision: revision,
      planRef: "sha256:" + hash,
      digest: hash,
    });
    const [prior] = yield* sql<{
      revision: number;
      command_digest: string;
      receipt_digest: string;
      blob: string;
    }>`SELECT v.revision,v.command_digest,r.sobol_command_digest AS receipt_digest,p.body AS blob
       FROM sobol_plan_versions v
       JOIN sobol_plan_blobs p ON p.digest=v.digest
       JOIN orchestration_command_receipts r ON r.command_id=v.native_command_id AND r.status='accepted' AND r.command_type='sobol.plan.record'
       JOIN orchestration_events e ON e.sequence=r.result_sequence AND e.command_id=v.native_command_id AND e.event_type='sobol.plan.committed'
       WHERE v.native_command_id=${commandId}`;
    if (prior)
      return prior.command_digest === commandDigest &&
        prior.receipt_digest === commandDigest &&
        prior.blob === blob &&
        prior.revision === expectedRevision + 1
        ? ack(prior.revision)
        : refused;
    if (body.kind === "plan.receipt")
      return { allowed: false, error: "receipt_not_found" } as const;
    const [capture] = yield* sql<{
      expected_revision: number;
    }>`SELECT expected_revision FROM sobol_plan_contexts WHERE work_order_id=${workOrderId} AND generation=${generation} AND context_key=${contextKey}`;
    if (!capture) return refused;
    if (
      capture.expected_revision !== expectedRevision ||
      expectedRevision !== profile.current_revision
    )
      return conflict(profile.current_revision);
    const changed =
      yield* sql`UPDATE sobol_plan_profiles SET current_revision=current_revision+1 WHERE work_order_id=${workOrderId} AND generation=${generation} AND current_revision=${expectedRevision} RETURNING current_revision`;
    if (changed.length !== 1) return yield* Effect.fail("plan_cas_conflict");
    yield* sql`INSERT INTO sobol_plan_blobs(digest,body) SELECT ${hash},${blob} WHERE NOT EXISTS(SELECT 1 FROM sobol_plan_blobs WHERE digest=${hash})`;
    const [stored] = yield* sql<{
      body: string;
    }>`SELECT body FROM sobol_plan_blobs WHERE digest=${hash}`;
    if (stored?.body !== blob) return yield* Effect.fail("invalid_plan_closure");
    const revision = expectedRevision + 1;
    yield* sql`INSERT INTO sobol_plan_versions(work_order_id,generation,revision,expected_revision,context_key,invocation_id,digest,native_command_id,command_digest)
      VALUES (${workOrderId},${generation},${revision},${expectedRevision},${contextKey},${invocationId},${hash},${commandId},${commandDigest})`;
    const receipt =
      yield* sql`INSERT INTO orchestration_command_receipts(command_id,aggregate_kind,aggregate_id,command_type,accepted_at,result_sequence,status,error,sobol_command_digest)
    SELECT ${commandId},'thread',b.thread_id,'sobol.plan.record',e.occurred_at,e.sequence,'accepted',NULL,${commandDigest}
    FROM sobol_bindings b JOIN orchestration_events e ON e.command_id=${commandId} AND e.aggregate_kind='sobol'
    WHERE b.work_order_id=${workOrderId} AND b.generation=${generation} RETURNING command_id`;
    if (receipt.length !== 1) return yield* Effect.fail("missing_plan_receipt");
    return ack(revision);
  });

export const shellPlanReady = (
  sql: SqlClient.SqlClient,
  order: string,
  generation: number,
  key: unknown,
) =>
  Effect.gen(function* () {
    const [row] = yield* sql<{
      ready: number;
    }>`SELECT p.current_revision>0 AND (c.expected_revision=p.current_revision OR v.context_key=c.context_key) AS ready
      FROM sobol_plan_profiles p
      LEFT JOIN sobol_plan_contexts c ON c.work_order_id=p.work_order_id AND c.generation=p.generation AND c.context_key=${typeof key === "string" ? key : ""}
      LEFT JOIN sobol_plan_versions v ON v.work_order_id=p.work_order_id AND v.generation=p.generation AND v.revision=p.current_revision
      WHERE p.work_order_id=${order} AND p.generation=${generation}`;
    return !row || row.ready === 1;
  });
