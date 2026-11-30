import { createPublicKey } from "node:crypto";
import { readFileSync } from "node:fs";
import type { DatabaseSync } from "node:sqlite";
import {
  canonical,
  historicalOrgGraph,
  instanceId,
  type Graph,
  type OrgQuery,
  type OrgRow,
} from "./orgTime.ts";
import { remainingDelegatedAttempts } from "./delegation.ts";
import {
  shaBytes,
  fact,
  summary,
  reviewCommandId,
  type ReviewFact,
} from "./reviewProof.ts";

type Scope = { workOrderId: string; generation: number; sessionID: string };
type Turn = {
  threadId: string;
  runId: string;
  attemptId: string;
  bindingDigest: string;
  maxModelAttempts: number;
};
type Program<T> = Generator<OrgQuery, T, OrgRow[]>;
// Slash is outside the owner request-ID alphabet, including specialized workspace seals.
const prefix = "sobol.completion/";
const hash = (value: unknown) => shaBytes(canonical(value));
export const enrollmentKey = (order: string, generation: number) =>
  "sobol.completion.enable:" + hash([order, generation]);
export const enrollmentDigest = (bindingDigest: string, enrollment: string) =>
  hash([enrollment, bindingDigest]);
function check(value: unknown): asserts value {
  if (!value) throw Error("completion_receipt_mismatch");
}
type Signed = ReturnType<typeof fact>;
const basis = ({ cmd, proof }: Signed) =>
  prefix +
  hash([
    proof.workOrderId,
    cmd.generation,
    proof.input,
    proof.plan,
    cmd.expectedPlanRevision,
    proof.criteria,
    proof.artifact,
  ]);

function inOrder(graph: Graph, key: string, order: string) {
  let e = graph.nodes.get(key);
  while (e && e.kind !== "order")
    e = e.parent === null ? undefined : graph.nodes.get(e.parent);
  return e?.key === order;
}

function* unchanged(s: Signed): Program<Graph | undefined> {
  const { cmd, proof } = s;
  const g = yield* historicalOrgGraph(cmd.branch);
  if (
    instanceId(g.namespace, cmd.order) !== proof.workOrderId ||
    g.at < cmd.expected + 1
  )
    return;
  const observed = yield* historicalOrgGraph(cmd.branch, cmd.expected + 1);
  for (const key of [cmd.order, cmd.result, cmd.criteria, cmd.key]) {
    const now = g.nodes.get(key),
      reviewed = observed.nodes.get(key);
    if (
      !now ||
      !reviewed ||
      canonical(now) !== canonical(reviewed) ||
      !inOrder(g, key, cmd.order)
    )
      return;
  }
  return g;
}

export function* completionClaim(
  scope: Scope,
  turn: Turn,
  stopMessageId: unknown,
  canContinue: boolean,
): Program<
  | { allowed: false }
  | (Scope & {
      allowed: true;
      disposition: string;
      reason: string;
      repair?: ReturnType<typeof summary>;
    })
> {
  const { workOrderId: order, generation } = scope;
  const reply = (disposition: string, reason: string) => ({
    allowed: true as const,
    ...scope,
    disposition,
    reason,
  });
  if (
    !order.startsWith("s5.") ||
    typeof stopMessageId !== "string" ||
    !/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,254}$/.test(stopMessageId)
  )
    return { allowed: false };
  const enrollment = enrollmentKey(order, generation);
  const [permission] = yield {
    sql: `SELECT 1 FROM orchestration_command_receipts WHERE command_id=? AND
    command_type='sobol.completion.enable' AND status='accepted' AND aggregate_kind='thread' AND aggregate_id=? AND sobol_command_digest=?`,
    params: [
      enrollment,
      turn.threadId,
      enrollmentDigest(turn.bindingDigest, enrollment),
    ],
  };
  if (!permission) return { allowed: false };
  const [event] = yield {
    sql: `SELECT e.sequence, e.command_id, e.payload_json, e.metadata_json,
    r.sobol_command_digest AS digest,r.aggregate_id,r.aggregate_kind,r.command_type,r.result_sequence,r.status
    FROM orchestration_events e LEFT JOIN orchestration_command_receipts r ON r.command_id=e.command_id
    WHERE e.aggregate_kind='sobol' AND e.event_type='sobol.review.recorded' AND e.correlation_id=?
    ORDER BY e.sequence DESC LIMIT 1`,
    params: [order],
  };
  if (!event) return reply("partial", "no-signed-review");
  const record: ReviewFact = JSON.parse(String(event.payload_json)).record;
  const signed = fact(record),
    { cmd, proof } = signed;
  check(
    event.command_id === reviewCommandId(cmd.request) &&
      event.digest === hash(record) &&
      event.result_sequence === event.sequence &&
      event.aggregate_kind === "thread" &&
      event.command_type === "sobol.review.submit" &&
      event.aggregate_id === turn.threadId &&
      event.status === "accepted" &&
      JSON.parse(String(event.metadata_json)).principal === proof.principal &&
      proof.workOrderId === order,
  );
  const trust = process.env.SOBOL_VERIFIER_PUBLIC_KEY;
  if (
    !trust ||
    proof.principal !==
      "verifier:" +
        shaBytes(
          createPublicKey(readFileSync(trust)).export({
            type: "spki",
            format: "der",
          }),
        )
  ) {
    return reply("partial", "verifier-unavailable");
  }
  const [plan] = yield {
    sql: `SELECT v.digest,p.current_revision,b.criteria_digest FROM sobol_plan_profiles p
    JOIN sobol_bindings b USING(work_order_id,generation) JOIN sobol_plan_versions v
    ON v.work_order_id=p.work_order_id AND v.generation=p.generation AND v.revision=p.current_revision
    WHERE p.work_order_id=? AND p.generation=?`,
    params: [order, generation],
  };
  if (
    cmd.generation !== generation ||
    plan?.digest !== proof.plan ||
    plan.current_revision !== cmd.expectedPlanRevision ||
    plan.criteria_digest !== proof.criteria
  )
    return reply("partial", "stale-plan-or-criteria");
  const graph = yield* unchanged(signed);
  if (!graph) return reply("partial", "stale-review-subject");
  if (proof.decision === "accepted")
    return reply("accepted", "signed-acceptance");
  if (!canContinue) return reply("partial", "execution-fenced");
  if (proof.decision !== "repair") return reply("partial", "blocked-review");
  if (
    [...graph.nodes.values()].some(
      (e) =>
        e.kind === "lease" &&
        ["expired", "revoked", "ungranted"].includes(e.state ?? "") &&
        inOrder(graph, e.key, cmd.order),
    )
  )
    return reply("partial", "lease-unavailable");
  const [usage] = yield {
    sql: `SELECT COUNT(*) AS total,COUNT(*) FILTER (WHERE state='unknown') AS pending
    FROM sobol_model_attempts WHERE work_order_id=?`,
    params: [order],
  };
  if (!usage || Number(usage.pending) > 0)
    return reply("partial", "unsettled-attempt");
  if (Number(usage.total) >= turn.maxModelAttempts)
    return reply("partial", "budget-exhausted");
  const delegated = yield* remainingDelegatedAttempts(order);
  if (delegated !== undefined && delegated < 1)
    return reply("partial", "delegated-budget-exhausted");
  const id = basis(signed),
    observed = summary(record);
  const capture = {
    ...scope,
    stopMessageId,
    threadId: turn.threadId,
    runId: turn.runId,
    attemptId: turn.attemptId,
    bindingDigest: turn.bindingDigest,
    reviewSequence: event.sequence,
    receiptRef: observed.receiptRef,
  };
  const body = canonical(capture),
    stamp = shaBytes(body);
  const [old] = yield {
    sql: "SELECT digest,reply FROM sobol_org_receipts WHERE request=?",
    params: [id],
  };
  const [ack] = yield {
    sql: `SELECT command_type,aggregate_kind,aggregate_id,result_sequence,status,sobol_command_digest AS digest
    FROM orchestration_command_receipts WHERE command_id=?`,
    params: [id],
  };
  if (old || ack) {
    check(
      old &&
        ack &&
        old.digest === shaBytes(String(old.reply)) &&
        ack.digest === old.digest &&
        ack.command_type === "sobol.completion.claim" &&
        ack.aggregate_kind === "thread" &&
        ack.aggregate_id === turn.threadId &&
        ack.status === "accepted",
    );
    if (old.reply !== body) return reply("partial", "already-claimed");
    check(ack.result_sequence === event.sequence);
  } else {
    yield {
      sql: "INSERT INTO sobol_org_receipts(request,digest,reply) VALUES(?,?,?)",
      params: [id, stamp, body],
    };
    yield {
      sql: `INSERT INTO orchestration_command_receipts(command_id,aggregate_kind,aggregate_id,command_type,accepted_at,result_sequence,status,error,sobol_command_digest)
      VALUES(?,'thread',?,'sobol.completion.claim',strftime('%Y-%m-%dT%H:%M:%fZ','now'),?,'accepted',NULL,?)`,
      params: [id, turn.threadId, Number(event.sequence), stamp],
    };
  }
  return { ...reply("repair", "signed-repair"), repair: observed };
}

export function verifyCompletionClaims(db: DatabaseSync) {
  const tables = db
    .prepare("SELECT 1 FROM sqlite_schema WHERE name='sobol_org_receipts'")
    .get();
  const native = db
    .prepare(
      `SELECT command_id,aggregate_kind,aggregate_id,result_sequence,status,sobol_command_digest AS digest
    FROM orchestration_command_receipts WHERE command_type='sobol.completion.claim'`,
    )
    .all();
  if (!tables) {
    check(!native.length);
    return;
  }
  const rows = db
    .prepare(
      "SELECT request,digest,reply FROM sobol_org_receipts WHERE request GLOB 'sobol.completion/*'",
    )
    .all();
  const claims = new Map(native.map((row) => [row.command_id, row]));
  check(claims.size === rows.length);
  for (const row of rows) {
    const payload = JSON.parse(String(row.reply)),
      r = claims.get(row.request);
    check(
      r &&
        shaBytes(String(row.reply)) === row.digest &&
        r.digest === row.digest &&
        r.aggregate_kind === "thread" &&
        r.aggregate_id === payload.threadId &&
        r.status === "accepted" &&
        typeof r.result_sequence === "number" && Number.isSafeInteger(r.result_sequence) &&
        r.result_sequence === payload.reviewSequence,
    );
    const e = db
      .prepare(
        "SELECT payload_json FROM orchestration_events WHERE sequence=? AND event_type='sobol.review.recorded' AND correlation_id=?",
      )
      .get(r.result_sequence, payload.workOrderId);
    const binding = db
      .prepare(
        "SELECT thread_id,native_session_id,command_digest,run_id,attempt_id FROM sobol_bindings WHERE work_order_id=? AND generation=?",
      )
      .get(payload.workOrderId, payload.generation);
    check(
      e &&
        binding &&
        binding.native_session_id === payload.sessionID &&
        binding.thread_id === payload.threadId &&
        binding.command_digest === payload.bindingDigest,
    );
    const enrollment = enrollmentKey(payload.workOrderId, payload.generation);
    const permission = db
      .prepare(
        "SELECT aggregate_id,sobol_command_digest,status FROM orchestration_command_receipts WHERE command_id=? AND command_type='sobol.completion.enable'",
      )
      .get(enrollment);
    check(
      permission &&
        permission.aggregate_id === payload.threadId &&
        permission.status === "accepted" &&
        permission.sobol_command_digest ===
          enrollmentDigest(payload.bindingDigest, enrollment),
    );
    check(
      typeof payload.stopMessageId === "string" &&
        /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,254}$/.test(payload.stopMessageId) &&
        canonical(payload) === row.reply,
    );
    if (
      binding.run_id !== payload.runId ||
      binding.attempt_id !== payload.attemptId
    ) {
      const continuation = db
        .prepare(
          "SELECT aggregate_id,sobol_command_digest,status FROM orchestration_command_receipts WHERE command_id=? AND command_type='sobol.continue'",
        )
        .get("sobol.continue:" + payload.workOrderId + ":" + payload.attemptId);
      check(
        continuation &&
          continuation.aggregate_id === payload.runId &&
          continuation.sobol_command_digest === payload.bindingDigest &&
          continuation.status === "accepted",
      );
    }
    const signed = fact(JSON.parse(String(e.payload_json)).record);
    check(
      signed.proof.decision === "repair" &&
        row.request === basis(signed) &&
        signed.proof.generation === payload.generation &&
        payload.receiptRef === "sha256:" + signed.proof.proof,
    );
  }
}
