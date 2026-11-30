import { verifyCompletionClaims } from "./completion.ts";
import { verifyRepairEnrollments } from "./healthRepair.ts";
import { verifyAgreements } from "./agreement.ts";
import { verifyPortableReviews } from "./reviewReattest.ts";
import { verifyReviewGraph, verifyVerifiedSealSet } from "./reviewClosure.ts";
import { canonical as canonicalReview, fact as reviewFact, reviewCommandId, shaBytes } from "./reviewProof.ts";
import { createPublicKey } from "node:crypto";
import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { pathToFileURL } from "node:url";
import { canonicalPlan } from "./planFormat.ts";
import { digest } from "./intent.ts";
import { fieldsV1, replay, type SemanticRow } from "./semanticHistory.ts";

/** Open a single consistent, read-only view even when the T3 writer is appending. */
export function verifyFile(filename: string, trustedVerifierFingerprints?: ReadonlySet<string>) {
  const db = new DatabaseSync(filename, { readOnly: true });
  try {
    db.exec("PRAGMA query_only=ON; BEGIN");
    const head = db.prepare("SELECT id,head FROM sobol_organization WHERE singleton=1").get();
    if (typeof head?.id !== "string" || typeof head.head !== "number")
      throw new Error("missing_sobol_head");
    const rows = db
      .prepare(
        `SELECT stream_id,stream_version,event_type,correlation_id,payload_json,metadata_json
      FROM orchestration_events WHERE aggregate_kind='sobol' AND stream_id=? ORDER BY stream_version`,
      )
      .iterate(head.id);
    const subjects = replay(rows as unknown as Iterable<SemanticRow>, head.id, head.head);
    const expected = { bindings: 0, tools: 0, attempts: 0 };
    for (const subject of subjects.values()) {
      expected.bindings++;
      expected.tools += subject.tools.size;
      expected.attempts += subject.attempts.size;
    }
    const editions = new Map<string,string>();
    for (const subject of subjects.values())
      for (const edit of subject.lineEdits?.values() ?? [])
        editions.set(JSON.stringify([subject.binding.work_order_id,subject.binding.generation,edit.invocationId]),JSON.stringify(edit));
    if (db.prepare("SELECT 1 FROM sqlite_schema WHERE name='sobol_scoped_line_edits'").get()) {
      for (const row of db.prepare("SELECT * FROM sobol_scoped_line_edits").iterate()) {
        const id=JSON.stringify([row.work_order_id,row.generation,row.invocation_id]);
        const stored=editions.get(id);
        if (typeof row.body!=="string" || stored!==row.body || JSON.parse(row.body).source!==row.source_digest)
          throw new Error("scoped_edit_projection_mismatch");
        editions.delete(id);
      }
    }
    if (editions.size) throw new Error("missing_scoped_edit_projection");
    const seen = { bindings: 0, tools: 0, attempts: 0 };
    for (const row of db
      .prepare(`SELECT ${fieldsV1.binding.join(",")},semantic_revision FROM sobol_bindings`)
      .iterate()) {
      const { semantic_revision, ...record } = row;
      const subject = subjects.get(String(row.work_order_id));
      if (
        !subject ||
        semantic_revision !== subject.revision ||
        JSON.stringify(record) !== JSON.stringify(subject.binding)
      )
        throw new Error("binding_projection_mismatch");
      seen.bindings++;
    }
    for (const row of db
      .prepare(`SELECT ${fieldsV1.tool.join(",")} FROM sobol_tool_reservations`)
      .iterate()) {
      const previous = subjects
        .get(String(row.work_order_id))
        ?.tools.get(String(row.invocation_id));
      if (JSON.stringify(previous) !== JSON.stringify(row))
        throw new Error("tool_projection_mismatch");
      seen.tools++;
    }
    for (const row of db
      .prepare(`SELECT ${fieldsV1.attempt.join(",")} FROM sobol_model_attempts`)
      .iterate()) {
      const previous = subjects
        .get(String(row.work_order_id))
        ?.attempts.get(String(row.attempt_id));
      if (JSON.stringify(previous) !== JSON.stringify(row))
        throw new Error("attempt_projection_mismatch");
      seen.attempts++;
    }
    if (
      seen.bindings !== expected.bindings ||
      seen.tools !== expected.tools ||
      seen.attempts !== expected.attempts
    )
      throw new Error("missing_projection_row");
    const profiles = [...subjects.values()].filter((subject) => subject.plans !== undefined);
    if (db.prepare("SELECT 1 FROM sqlite_schema WHERE name='sobol_plan_profiles'").get()) {
      const remaining = new Map(profiles.map((s) => [s.binding.work_order_id, s]));
      // Check the reverse edges as well. A receipt restored without its command/version must never certify a commit.
      const extra = db
        .prepare(
          `SELECT
        EXISTS(SELECT 1 FROM orchestration_command_receipts r WHERE r.command_type='sobol.plan.record'
          AND NOT EXISTS(SELECT 1 FROM sobol_plan_versions v WHERE v.native_command_id=r.command_id)) AS receipt,
        EXISTS(SELECT 1 FROM sobol_plan_versions v WHERE NOT EXISTS(SELECT 1 FROM sobol_plan_profiles p
          WHERE p.work_order_id=v.work_order_id AND p.generation=v.generation)) AS version,
        EXISTS(SELECT 1 FROM sobol_plan_blobs b WHERE NOT EXISTS(SELECT 1 FROM sobol_plan_versions v WHERE v.digest=b.digest)) AS blob,
        EXISTS(SELECT 1 FROM sobol_plan_contexts c WHERE NOT EXISTS(SELECT 1 FROM sobol_plan_profiles p
          WHERE p.work_order_id=c.work_order_id AND p.generation=c.generation AND c.expected_revision BETWEEN 0 AND p.current_revision)) AS context`,
        )
        .get();
      if (!extra || Object.values(extra).some((value) => value !== 0))
        throw new Error("orphan_plan_projection");
      for (const p of db
        .prepare("SELECT work_order_id,generation,current_revision FROM sobol_plan_profiles")
        .iterate()) {
        const order = String(p.work_order_id);
        const subject = remaining.get(order);
        const plans = subject?.plans;
        if (
          !subject ||
          !plans ||
          p.generation !== subject.binding.generation ||
          p.current_revision !== plans.size
        )
          throw new Error("plan_profile_mismatch");
        const rows = db
          .prepare(
            `SELECT v.revision,v.context_key,v.invocation_id,v.expected_revision,v.digest,v.native_command_id,v.command_digest,b.body,r.sobol_command_digest AS receipt,r.result_sequence AS receipt_sequence,e.sequence AS event_sequence,r.command_type,r.status,r.aggregate_kind,r.aggregate_id,c.expected_revision AS context_revision
          FROM sobol_plan_versions v LEFT JOIN sobol_plan_blobs b ON b.digest=v.digest LEFT JOIN orchestration_command_receipts r ON r.command_id=v.native_command_id LEFT JOIN orchestration_events e ON e.command_id=v.native_command_id AND e.aggregate_kind='sobol' AND e.event_type='sobol.plan.committed' AND e.correlation_id=v.work_order_id AND json_extract(e.payload_json,'$.record.commandId')=v.native_command_id LEFT JOIN sobol_plan_contexts c ON c.work_order_id=v.work_order_id AND c.generation=v.generation AND c.context_key=v.context_key WHERE v.work_order_id=? AND v.generation=? ORDER BY revision`,
          )
          .all(order, subject.binding.generation);
        if (rows.length !== plans.size) throw new Error("missing_plan_version");
        for (const row of rows) {
          const fact = plans.get(Number(row.revision));
          if (
            !fact ||
            typeof row.body !== "string" ||
            digest(row.body) !== fact.digest ||
            canonicalPlan(JSON.parse(row.body)) !== row.body ||
            row.digest !== fact.digest ||
            row.native_command_id !== fact.commandId ||
            row.command_digest !== fact.commandDigest ||
            row.receipt !== fact.commandDigest ||
            typeof row.event_sequence !== "number" ||
            row.receipt_sequence !== row.event_sequence ||
            row.command_type !== "sobol.plan.record" ||
            row.status !== "accepted" ||
            row.aggregate_kind !== "thread" ||
            row.aggregate_id !== subject.binding.thread_id ||
            row.context_revision !== fact.expectedRevision ||
            row.context_key !== fact.contextKey ||
            row.invocation_id !== fact.invocationId ||
            row.expected_revision !== fact.expectedRevision
          )
            throw new Error("plan_closure_mismatch");
        }
        remaining.delete(order);
      }
      if (remaining.size) throw new Error("missing_plan_profile");
    } else if (profiles.length) throw new Error("missing_plan_schema");
    // Every signed outcome must have its exact native command receipt, in both directions.
    const outcomes = db.prepare(`SELECT e.sequence,e.command_id,e.payload_json,b.thread_id,r.aggregate_kind,r.aggregate_id,r.command_type,r.status,
      r.result_sequence,r.sobol_command_digest FROM orchestration_events e LEFT JOIN orchestration_command_receipts r ON r.command_id=e.command_id
      LEFT JOIN sobol_bindings b ON b.work_order_id=e.correlation_id WHERE e.aggregate_kind='sobol' AND e.event_type='sobol.review.recorded'`).all();
    let trusted = trustedVerifierFingerprints;
    if (outcomes.length && !trusted) {
      const path = process.env.SOBOL_VERIFIER_PUBLIC_KEY;
      if (!path) throw new Error("untrusted_review_verifier");
      trusted = new Set([shaBytes(createPublicKey(readFileSync(path)).export({type:"spki",format:"der"}))]);
    }
    const ids = new Set<string>();
    const verifiedSeals = new Set<string>();
    for (const item of outcomes) {
      const record:unknown = JSON.parse(String(item.payload_json)).record;
      const {cmd,proof}=reviewFact(record);
      if (!trusted?.has(proof.principal.slice("verifier:".length))) throw new Error("untrusted_review_verifier");
      const id=reviewCommandId(cmd.request);
      if (ids.has(id) || item.command_id!==id || item.result_sequence!==item.sequence || item.status!=="accepted"
          || item.aggregate_kind!=="thread" || item.aggregate_id!==item.thread_id || item.command_type!=="sobol.review.submit"
          || item.sobol_command_digest!==shaBytes(canonicalReview(record)))
        throw new Error("review_receipt_mismatch");
      const seal = verifyReviewGraph(db, cmd, proof);
      if (seal !== undefined) {
        if (verifiedSeals.has(seal)) throw new Error("duplicate_verified_review_seal");
        verifiedSeals.add(seal);
      }
      ids.add(id);
    }
    verifyPortableReviews(db, verifiedSeals, trusted);
    verifyVerifiedSealSet(db, verifiedSeals);
    verifyAgreements(db);
    verifyCompletionClaims(db);
    verifyRepairEnrollments(db);
    const reviews = db.prepare("SELECT command_id FROM orchestration_command_receipts WHERE command_type='sobol.review.submit'").all();
    if (reviews.length!==ids.size || reviews.some(r=>!ids.has(String(r.command_id)))) throw new Error("orphan_review_receipt");
    db.exec("COMMIT");
    return {
      schemaVersion: 1,
      organization: head.id,
      ordinal: head.head,
      ...seen,
    };
  } finally {
    db.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (process.argv.length !== 3) throw new Error("usage: node verifyHistory.ts <sqlite-file>");
  console.log(JSON.stringify(verifyFile(process.argv[2]!)));
}
