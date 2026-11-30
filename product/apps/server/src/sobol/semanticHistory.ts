import { decodeLineFact, lineGrantPrefix, lineReservation, type LineEditFact } from "./scopedLineEdit.ts";
import { fact as reviewFact, type ReviewFact } from "./reviewProof.ts";
import { planIdentifier, planCommandDigest, planCommandId } from "./planFormat.ts";
import { digest, parseIntent } from "./intent.ts";
import {
  validAttemptId,
  validDigest,
  validRequestKind,
  validUsage,
  validFixtureUrl,
} from "./fixturePolicyV1.ts";
import { pricingProfile, supportedFixtureModel } from "./legacyEngineeringSelection.ts";
import * as Schema from "effect/Schema";

// Keep version 1 stable: migration 123 uses these fixed field lists to encode rows.
const bindingFields = {
  work_order_id: Schema.String,
  generation: Schema.Number,
  command_id: Schema.String,
  command_digest: Schema.String,
  thread_id: Schema.String,
  run_id: Schema.String,
  attempt_id: Schema.String,
  provider_instance_id: Schema.String,
  provider_thread_id: Schema.String,
  native_session_id: Schema.String,
  worker_id: Schema.String,
  credential_digest: Schema.String,
  criteria_digest: Schema.String,
  artifact_digest: Schema.String,
  fixture_url: Schema.String,
  max_model_attempts: Schema.Number,
  allowed_commands: Schema.String,
  browser_url: Schema.NullOr(Schema.String),
};
const toolFields = {
  work_order_id: Schema.String,
  generation: Schema.Number,
  invocation_id: Schema.String,
  action_digest: Schema.String,
};
const attemptFields = {
  attempt_id: Schema.String,
  work_order_id: Schema.String,
  generation: Schema.Number,
  session_id: Schema.String,
  logical_id: Schema.String,
  request_kind: Schema.String,
  endpoint: Schema.String,
  model: Schema.String,
  body_digest: Schema.String,
  pricing_profile: Schema.Literals(["local-inert-v1", "local-open-weight-v1"]),
  state: Schema.Literals(["unknown", "settled"]),
  input_tokens: Schema.NullOr(Schema.Number),
  output_tokens: Schema.NullOr(Schema.Number),
};
export const fieldsV1 = {
  binding: Object.keys(bindingFields),
  tool: Object.keys(toolFields),
  attempt: Object.keys(attemptFields),
};
const Binding = Schema.Struct(bindingFields);
const Tool = Schema.Struct(toolFields);
const Attempt = Schema.Struct(attemptFields);
const decodeBinding = Schema.decodeUnknownSync(Binding);
const decodeTool = Schema.decodeUnknownSync(Tool);
const decodeAttempt = Schema.decodeUnknownSync(Attempt);
export type Binding = typeof Binding.Type;
export type Tool = typeof Tool.Type;
export type Attempt = typeof Attempt.Type;
export type Subject = {
  revision: number;
  plans?: Map<number, PlanFact>;
  review?: ReviewFact;
  binding: Binding;
  tools: Map<string, Tool>;
  attempts: Map<string, Attempt>;
  lineEdits?: Map<string,LineEditFact>;
};
const planFields = {
  workOrderId: Schema.String,
  generation: Schema.Number,
  contextKey: Schema.String,
  invocationId: Schema.String,
  expectedRevision: Schema.Number,
  planRevision: Schema.Number,
  digest: Schema.String,
  commandId: Schema.String,
  commandDigest: Schema.String,
};
const PlanFact = Schema.Struct(planFields);
type PlanFact = typeof PlanFact.Type;
const decodePlan = Schema.decodeUnknownSync(PlanFact);
const decodeProfile = Schema.decodeUnknownSync(
  Schema.Struct({ workOrderId: Schema.String, generation: Schema.Number }),
);
export interface SemanticRow {
  stream_id: string;
  stream_version: number;
  event_type: string;
  correlation_id: string;
  payload_json: string;
  metadata_json: string;
}
const Envelope = Schema.Struct({
  schemaVersion: Schema.Literal(1),
  revision: Schema.Number,
  record: Schema.Unknown,
});
const decodeEnvelope = Schema.decodeUnknownSync(Envelope);
const decodeProvenance = Schema.decodeUnknownSync(
  Schema.Struct({
    origin: Schema.Literals(["a1-snapshot", "live"]),
    principal: Schema.String,
  }),
);
export function replay(rows: Iterable<SemanticRow>, org: string, expectedHead: number) {
  const subjects = new Map<string, Subject>();
  let ordinal = 0;
  let seenLive = false;
  const attemptIds = new Set<string>();
  for (const row of rows) {
    if (row.stream_id !== org || row.stream_version !== ++ordinal)
      throw new Error("semantic_ordinal_gap");
    const { revision, record } = decodeEnvelope(JSON.parse(row.payload_json));
    const { origin, principal } = decodeProvenance(JSON.parse(row.metadata_json));
    if (origin === "a1-snapshot" && seenLive) throw new Error("late_legacy_snapshot");
    if (origin === "live") seenLive = true;
    const subject = subjects.get(row.correlation_id);
    if (revision !== (subject?.revision ?? 0) + 1) throw new Error("semantic_revision_gap");
    if (row.event_type === "sobol.order.bound") {
      const binding = decodeBinding(record);
      const intent = parseIntent({
        workOrderId: binding.work_order_id,
        commandId: binding.command_id.slice("sobol.bind:".length),
        threadId: binding.thread_id,
        providerInstanceId: binding.provider_instance_id,
        generation: binding.generation,
        workerId: binding.worker_id,
        credentialDigest: binding.credential_digest,
        criteriaDigest: binding.criteria_digest,
        artifactDigest: binding.artifact_digest,
        fixtureUrl: binding.fixture_url,
        maxModelAttempts: binding.max_model_attempts,
        allowedCommands: JSON.parse(binding.allowed_commands),
        ...(binding.browser_url === null ? {} : { browserUrl: binding.browser_url }),
      });
      if (
        !binding.command_id.startsWith("sobol.bind:") ||
        digest(JSON.stringify(intent)) !== binding.command_digest ||
        !binding.native_session_id ||
        !binding.attempt_id ||
        !binding.run_id ||
        !binding.provider_thread_id
      )
        throw new Error("binding_identity_changed");
      if (
        subject ||
        row.correlation_id !== binding.work_order_id ||
        principal !== (origin === "live" ? "local-owner-intent" : "upgrade-123")
      )
        throw new Error("invalid_binding_fact");
      subjects.set(binding.work_order_id, {
        revision,
        binding,
        tools: new Map(),
        attempts: new Map(),
      });
      continue;
    }
    if (row.event_type === "sobol.plan.enabled") {
      const profile = decodeProfile(record);
      if (
        !subject ||
        subject.plans ||
        subject.revision !== 1 ||
        profile.workOrderId !== row.correlation_id ||
        profile.generation !== subject.binding.generation ||
        origin !== "live" ||
        principal !== "local-owner-intent"
      )
        throw new Error("invalid_plan_profile_fact");
      subject.plans = new Map();
      subject.revision = revision;
      continue;
    }
    if (row.event_type === "sobol.review.recorded") {
      const {cmd,proof} = reviewFact(record);
      const plans = subject?.plans;
      if (!subject || !plans || origin !== "live" || principal !== proof.principal || row.correlation_id !== proof.workOrderId ||
          subject.binding.generation !== proof.generation || subject.binding.criteria_digest !== proof.criteria ||
          plans.size !== cmd.expectedPlanRevision || plans.get(plans.size)?.digest !== proof.plan)
        throw new Error("invalid_review_fact");
      subject.review = record as ReviewFact;
      subject.revision = revision;
      continue;
    }
    if (
      !subject ||
      principal !== (origin === "live" ? "worker:" + subject.binding.worker_id : "upgrade-123")
    )
      throw new Error("unbound_semantic_fact");
    if (row.event_type === "sobol.plan.committed") {
      const p = decodePlan(record);
      const plans = subject.plans;
      if (
        !plans ||
        [...plans.values()].some(
          (previous) =>
            previous.invocationId === p.invocationId || previous.contextKey === p.contextKey,
        ) ||
        origin !== "live" ||
        p.workOrderId !== row.correlation_id ||
        p.generation !== subject.binding.generation ||
        p.expectedRevision !== plans.size ||
        p.planRevision !== plans.size + 1 ||
        !validDigest(p.digest) ||
        !planIdentifier(p.contextKey) ||
        !planIdentifier(p.invocationId) ||
        p.commandId !== planCommandId(p.workOrderId, p.generation, p.invocationId) ||
        p.commandDigest !==
          planCommandDigest(
            p.workOrderId,
            p.generation,
            p.contextKey,
            p.invocationId,
            p.expectedRevision,
            p.digest,
          )
      )
        throw new Error("invalid_plan_commit_fact");
      plans.set(p.planRevision, p);
    } else if (row.event_type === "sobol.line-edit.reserved") {
      if (origin!=="live") throw new Error("invalid_scoped_edit_origin");
      const edit=decodeLineFact(record, JSON.parse(subject.binding.allowed_commands));
      const reservation=subject.tools.get(edit.invocationId);
      const edits=subject.lineEdits ??= new Map();
      if (reservation?.action_digest!==lineReservation(edit.grant) || edits.has(edit.invocationId) ||
          [...edits.values()].some(prior=>prior.source===edit.source)) throw new Error("invalid_scoped_edit_reservation");
      edits.set(edit.invocationId,edit);
    } else if (row.event_type === "sobol.tool.reserved") {
      const tool = decodeTool(record);
      const actions = (JSON.parse(subject.binding.allowed_commands) as string[]).map((command) =>
        digest(JSON.stringify(["shell", command])),
      );
      if (subject.plans?.size === 0 && actions.includes(tool.action_digest))
        throw new Error("shell_before_plan");
      if (subject.binding.browser_url !== null)
        actions.push(digest(JSON.stringify(["browser_screenshot", subject.binding.browser_url])));
      if (
        !actions.includes(tool.action_digest) ||
        !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/.test(tool.invocation_id) ||
        [...subject.tools.values()].some((t) => t.action_digest === tool.action_digest)
      )
        throw new Error("invalid_tool_scope");
      if (
        tool.work_order_id !== row.correlation_id ||
        tool.generation !== subject.binding.generation ||
        subject.tools.has(tool.invocation_id)
      )
        throw new Error("invalid_tool_fact");
      subject.tools.set(tool.invocation_id, tool);
    } else if (
      row.event_type === "sobol.model.reserved" ||
      row.event_type === "sobol.model.settled" ||
      row.event_type === "sobol.model.imported"
    ) {
      const attempt = decodeAttempt(record);
      if (
        !validAttemptId(attempt.attempt_id) ||
        !validAttemptId(attempt.logical_id) ||
        !validDigest(attempt.body_digest) ||
        !validRequestKind(attempt.request_kind) ||
        attempt.pricing_profile !== pricingProfile(attempt.model) ||
        !validFixtureUrl(attempt.endpoint, subject.binding.fixture_url) ||
        (!supportedFixtureModel(attempt.model) || (attempt.model === "inert-alt" && !attempt.work_order_id.startsWith("s5."))) ||
        attempt.work_order_id !== row.correlation_id ||
        attempt.generation !== subject.binding.generation ||
        attempt.session_id !== subject.binding.native_session_id ||
        (attempt.state === "unknown"
          ? attempt.input_tokens !== null || attempt.output_tokens !== null
          : !validUsage(attempt.input_tokens) || !validUsage(attempt.output_tokens))
      )
        throw new Error("invalid_attempt_fact");
      const previous = subject.attempts.get(attempt.attempt_id);
      if (row.event_type === "sobol.model.settled") {
        if (!previous || previous.state !== "unknown" || attempt.state !== "settled")
          throw new Error("invalid_settlement");
        const reset = {
          ...attempt,
          state: previous.state,
          input_tokens: previous.input_tokens,
          output_tokens: previous.output_tokens,
        };
        if (JSON.stringify(reset) !== JSON.stringify(previous))
          throw new Error("attempt_identity_changed");
      } else if (
        previous ||
        attemptIds.has(attempt.attempt_id) ||
        subject.attempts.size >= subject.binding.max_model_attempts ||
        (row.event_type === "sobol.model.imported"
          ? origin !== "a1-snapshot"
          : attempt.state !== "unknown")
      )
        throw new Error("invalid_reservation");
      attemptIds.add(attempt.attempt_id);
      subject.attempts.set(attempt.attempt_id, attempt);
    } else throw new Error("unsupported_semantic_fact");
    subject.revision = revision;
  }
  for (const subject of subjects.values()) {
    const grants=(JSON.parse(subject.binding.allowed_commands) as string[]).filter(g=>g.startsWith(lineGrantPrefix));
    const reservations=new Set(grants.map(lineReservation));
    for (const tool of subject.tools.values()) {
      if (reservations.has(tool.action_digest) && !subject.lineEdits?.has(tool.invocation_id))
        throw new Error("incomplete_scoped_edit_history");
    }
  }
  if (expectedHead !== ordinal) throw new Error("unverified_semantic_tail");
  return subjects;
}
