import {submitManagedReview} from "./officeManagedReview.ts";
import { verifyRepairResult } from "./healthRepair.ts";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { isRecord } from "./intent.ts";
import { recordOrgDecisionProgram, orgProgram } from "./orgTime.ts";
import { execute } from "./orgRuntime.ts";
import { prepareReview, pinReview } from "./reviewGit.ts";
import { canonical, fact, reviewCommandId, shaBytes, type ReviewFact } from "./reviewProof.ts";

const invalidReview = (cause:unknown) => cause instanceof Error ? cause : new Error("invalid_signed_review",{cause});

export function submitReview(
  sql: SqlClient.SqlClient,
  payload: unknown,
  dir?: string,
  trust?: string,
) {
  return Effect.tryPromise({try:() => prepareReview(payload, dir, trust),catch:invalidReview}).pipe(
    Effect.flatMap((record) => recordReview(sql, record, dir ?? process.env.SOBOL_ORG_GIT_DIR!)),
  );
}

function recordReview(sql: SqlClient.SqlClient, record: ReviewFact, dir: string) {
  return sql.withTransaction(
    Effect.gen(function* () {
      const { cmd, proof } = yield* Effect.try({try:() => fact(record),catch:invalidReview});
      const nativeId = reviewCommandId(cmd.request);
      const tie = shaBytes(canonical(record));
      const [prior] = yield* sql<{
        sobol_command_digest: string;
      }>`SELECT sobol_command_digest FROM orchestration_command_receipts
      WHERE command_id=${nativeId}`;
      const ack = {
        decision: proof.decision,
        receiptRef: "sha256:" + proof.proof,
        request: cmd.request,
      };
      if (prior) {
        if (prior.sobol_command_digest !== tie) return yield* Effect.fail("review_request_reused");
        yield* Effect.tryPromise({try:() => pinReview(dir, cmd, proof.proof),catch:invalidReview});
        const [stock]=yield* sql<{event_id:string}>`SELECT event_id FROM orchestration_events WHERE command_id=${nativeId} AND aggregate_kind=\'sobol-office-review\'`;
        return stock?{...ack,eventId:stock.event_id}:ack;
      }
      const managed=yield* execute(sql,submitManagedReview(record));
      if(managed){
        yield* Effect.tryPromise({try:()=>pinReview(dir,cmd,proof.proof),catch:invalidReview});
        return managed;
      }
      yield* execute(sql, verifyRepairResult(record));
      const duplicate =
        yield* sql`SELECT 1 FROM orchestration_events WHERE aggregate_kind='sobol' AND event_type='sobol.review.recorded'
        AND correlation_id=${record.workOrderId} AND json_extract(payload_json,'$.record.command.receiptOid')=${cmd.receiptOid} LIMIT 1`;
      if (duplicate.length) return yield* Effect.fail("signed_review_already_consumed");
      const rows = yield* sql<{
        thread_id: string;
        criteria_digest: string;
        current_revision: number;
        digest: string;
      }>`SELECT b.thread_id,b.criteria_digest,p.current_revision,v.digest FROM sobol_bindings b
       JOIN sobol_plan_profiles p USING(work_order_id,generation)
       JOIN sobol_plan_versions v ON b.work_order_id=v.work_order_id AND b.generation=v.generation AND p.current_revision=v.revision
       WHERE b.work_order_id=${record.workOrderId} AND b.generation=${cmd.generation}`;
      const p = rows[0];
      if (
        !p ||
        p.criteria_digest !== proof.criteria ||
        p.digest !== proof.plan ||
        p.current_revision !== cmd.expectedPlanRevision
      )
        return yield* Effect.fail("stale_review_tuple");
      const view = yield* execute(
        sql,
        orgProgram({ op: "view", branch: cmd.branch, root: cmd.order, scope: "subtree" }),
      );
      if (view.at !== cmd.expected || !Array.isArray(view.entities))
        return yield* Effect.fail("stale_organization_review");
      const entities = view.entities as unknown[];
      const byKey = new Map(entities.filter(isRecord).map((e) => [e.key, e]));
      const nearestOrder = (e: Record<string, unknown>) => {
        let row: Record<string, unknown> | undefined = e;
        for (let depth = 0; row && depth <= byKey.size; depth++) {
          if (row.kind === "order") return row.key;
          row = byKey.get(row.parent);
        }
        return null;
      };
      const samePlans =
        yield* sql`SELECT revision FROM sobol_plan_versions WHERE work_order_id=${record.workOrderId}
          AND generation=${cmd.generation} AND digest=${proof.plan} LIMIT 2`;
      // V1 signs a content digest. A later revision reusing that digest cannot be distinguished.
      if (samePlans.length !== 1) return yield* Effect.fail("ambiguous_plan_revision");
      for (const [key, kind, ref, oid] of [
        [cmd.order, "order", "input", cmd.inputOid],
        [cmd.result, "artifact", "artifact", cmd.artifactOid],
        [cmd.criteria, "criteria", "criteria", cmd.criteriaOid],
      ]) {
        const entity = entities.find((e) => isRecord(e) && e.key === key);
        if (
          !isRecord(entity) ||
          entity.kind !== kind ||
          !Array.isArray(entity.refs) ||
          (kind === "order" && entity.id !== record.workOrderId) ||
          nearestOrder(entity) !== cmd.order
        )
          return yield* Effect.fail("invalid_review_subject");
        const refs = entity.refs.filter((r) => isRecord(r) && r.kind === ref);
        if (refs.length !== 1 || refs[0].oid !== oid)
          return yield* Effect.fail("stale_review_references");
      }
      const graph = { branch: cmd.branch, expected: cmd.expected, request: cmd.request };
      const evidence = { kind: "evidence", oid: cmd.receiptOid };
      if (proof.decision === "accepted") {
        yield* execute(
          sql,
          recordOrgDecisionProgram(
            {
              ...graph,
              op: "accept",
              key: cmd.key,
              result: cmd.result,
              criteria: cmd.criteria,
              evidence,
            },
            proof.proof,
          ),
        );
      } else {
        const all = yield* execute(sql, orgProgram({ op: "view", branch: cmd.branch }));
        if (
          !Array.isArray(all.entities) ||
          all.entities.some((e) => isRecord(e) && e.key === cmd.key)
        )
          return yield* Effect.fail("review_decision_exists");
        yield* execute(
          sql,
          orgProgram({
            ...graph,
            op: "put",
            entity: {
              key: cmd.key,
              parent: cmd.order,
              kind: "decision",
              state: proof.decision,
              refs: [evidence],
              links: [
                { rel: "result", to: cmd.result },
                { rel: "criteria", to: cmd.criteria },
              ],
              text: "sha256:" + proof.proof,
            },
          }),
        );
      }
      yield* Effect.tryPromise({try:() => pinReview(dir, cmd, proof.proof),catch:invalidReview});
      const stored = yield* sql<{
        sequence: number;
        occurred_at: string;
      }>`INSERT INTO orchestration_events
      (event_id,aggregate_kind,stream_id,stream_version,event_type,occurred_at,command_id,correlation_id,actor_kind,payload_json,metadata_json,application_event_version)
      SELECT 'sobol:'||o.id||':'||(o.head+1),'sobol',o.id,o.head+1,'sobol.review.recorded',strftime('%Y-%m-%dT%H:%M:%fZ','now'),
      ${nativeId},b.work_order_id,'server',json_object('schemaVersion',1,'revision',b.semantic_revision+1,'record',json(${canonical(record)})),
      json_object('origin','live','principal',${proof.principal}),2 FROM sobol_bindings b CROSS JOIN sobol_organization o
      WHERE b.work_order_id=${record.workOrderId} AND b.generation=${cmd.generation} RETURNING sequence,occurred_at`;
      if (!stored[0]) return yield* Effect.fail("review_lost");
      yield* sql`INSERT INTO orchestration_command_receipts(command_id,aggregate_kind,aggregate_id,command_type,accepted_at,result_sequence,status,error,sobol_command_digest)
      VALUES(${nativeId},'thread',${p.thread_id},'sobol.review.submit',${stored[0].occurred_at},${stored[0].sequence},'accepted',NULL,${tie})`;
      return ack;
    }),
  );
}
