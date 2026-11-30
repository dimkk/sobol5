import {chargeOfficeAttempt} from "./officeBudget.ts";
import {execute} from "./orgRuntime.ts";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";

import {
  validAttemptId,
  validDigest,
  validRequestKind,
  validUsage,
  validFixtureUrl,
} from "./fixturePolicyV1.ts";
import { fixtureModel, pricingProfile, supportedFixtureModel } from "./legacyEngineeringSelection.ts";
const denied = { allowed: false } as const;
type Binding = {
  workOrderId: string;
  generation: number;
  workerId: string;
  fixtureUrl: string;
  maxModelAttempts: number;
  expectedModel?: string;
};

// The native route authenticates the caller and checks its active binding before entering this
// handler in a SQLite transaction. A reserve ACK buys exactly one dispatch.
export const handleModelAdmission = (
  sql: SqlClient.SqlClient,
  binding: Binding,
  body: Record<string, unknown>,
) =>
  Effect.gen(function* () {
    const {
      attemptID,
      logicalID,
      sessionID,
      bodyDigest,
      requestKind,
      url,
      model,
    } = body;
    if (
      body.workOrderId !== binding.workOrderId ||
      body.generation !== binding.generation ||
      typeof sessionID !== "string" ||
      !sessionID ||
      !validAttemptId(attemptID) ||
      !validAttemptId(logicalID) ||
      !validDigest(bodyDigest) ||
      !validRequestKind(requestKind) ||
      !validFixtureUrl(url, binding.fixtureUrl) ||
      !supportedFixtureModel(model) ||
      (body.kind === "model.reserve" && model !== (binding.expectedModel ?? fixtureModel)) ||
      !Number.isSafeInteger(binding.maxModelAttempts) ||
      binding.maxModelAttempts < 1 ||
      binding.maxModelAttempts > 1000
    )
      return denied;

    const receipt = {
      allowed: true,
      attemptID,
      logicalID,
      bodyDigest,
      workOrderId: binding.workOrderId,
      generation: binding.generation,
      workerId: binding.workerId,
    };
    if (body.kind === "model.reserve") {
      // One atomic write across all generations and sessions funded by the work order. A lost ACK,
      // peer crash, timeout or incomplete response leaves an unknown attempt consuming its slot.
      const inserted = yield* sql`
      INSERT INTO sobol_model_attempts
        (attempt_id, work_order_id, generation, session_id, logical_id, request_kind,
         endpoint, model, body_digest, pricing_profile, state)
      SELECT ${attemptID}, ${binding.workOrderId}, ${binding.generation}, ${sessionID}, ${logicalID},
             ${requestKind}, ${url}, ${model}, ${bodyDigest}, ${pricingProfile(model)}, 'unknown'
      WHERE (SELECT COUNT(*) FROM sobol_model_attempts WHERE work_order_id = ${binding.workOrderId})
              < ${binding.maxModelAttempts}
      ON CONFLICT(attempt_id) DO NOTHING RETURNING attempt_id
    `;
      if(inserted.length)yield* execute(sql,chargeOfficeAttempt(binding.workOrderId,attemptID,"reserve"));
      return inserted.length === 1 ? receipt : denied;
    }
    if (body.kind !== "model.settle") return denied;
    const { inputTokens, outputTokens } = body;
    if (!validUsage(inputTokens) || !validUsage(outputTokens)) return denied;
    const settled = yield* sql`
    UPDATE sobol_model_attempts SET state = 'settled', input_tokens = ${inputTokens}, output_tokens = ${outputTokens}
    WHERE attempt_id = ${attemptID} AND logical_id = ${logicalID} AND request_kind = ${requestKind}
      AND body_digest = ${bodyDigest} AND session_id = ${sessionID} AND generation = ${binding.generation}
      AND work_order_id = ${binding.workOrderId} AND endpoint = ${url} AND model = ${model}
      AND (state = 'unknown' OR (input_tokens = ${inputTokens} AND output_tokens = ${outputTokens}))
    RETURNING attempt_id
  `;
    if(settled.length)yield* execute(sql,chargeOfficeAttempt(binding.workOrderId,attemptID,"settle",inputTokens,outputTokens));
    return settled.length === 1 ? receipt : denied;
  });
