import { nativeSelectionCatalog, nativeSelectionId, matchesNativeGrant } from "./nativeModelSelection.ts";
import type { ProviderInstanceId } from "@t3tools/contracts";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { test } from "node:test";
import * as Effect from "effect/Effect";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import { bindTurn, admit } from "./admission.ts";
import { intent, token, turn, body, setup } from "./admissionTestFixture.ts";
import { digest } from "./intent.ts";
import { instanceId } from "./orgTime.ts";
import { activeModel, organizationCommand } from "./orgRuntime.ts";
import { orgSchema } from "./orgSchema.ts";

test("native binding, tool permits and physical attempts obey branch fencing and a fresh model grant", () =>
  Effect.runPromise(
    Effect.gen(function* () {
      const sql = yield* setup;
      for (const statement of orgSchema) yield* sql.unsafe(statement);
      const command = (c: unknown) => organizationCommand(sql, c);
      const entity = {
        key: "work",
        kind: "order",
        parent: null,
        model: "inert",
        links: [],
        refs: [],
      };
      const base = yield* command({ op: "init", branch: "base" });
      yield* command({
        op: "put",
        branch: "base",
        request: "submit",
        expected: 0,
        entity,
      });
      const point = yield* command({
        op: "checkpoint",
        branch: "base",
        request: "empty-cut",
      });
      const other = yield* command({
        op: "fork",
        branch: "other",
        request: "fork",
        checkpoint: point.checkpoint,
      });
      yield* command({
        op: "put",
        branch: "other",
        expected: 0,
        request: "model",
        entity: { ...entity, model: "inert-alt" },
      });
      const original = instanceId(String(base.namespace), "work"),
        child = instanceId(String(other.namespace), "work");
      const authorized = "Bearer " + token;
      const sourceIntent = { ...intent, workOrderId: original };
      const sourceTurn = { ...turn, model: "sobol-fixture/inert" };
      const src = (data: Record<string, unknown>) =>
        admit(sql, authorized, { ...body, workOrderId: original, ...data });
      yield* sql`UPDATE orchestration_v2_projection_runs SET payload_json=json_set(payload_json,'$.modelSelection.model','sobol-fixture/inert')`;
      yield* sql.withTransaction(bindTurn(sql, sourceIntent, sourceTurn, 1));
      const input = {
        tool: undefined,
        input: undefined,
        kind: "model.reserve",
        attemptID: randomUUID(),
        logicalID: randomUUID(),
        bodyDigest: "e".repeat(64),
        requestKind: "primary",
        url: intent.fixtureUrl,
        model: "inert",
      };
      assert.ok((yield* src(input)).allowed);
      yield* command({
        op: "pause",
        branch: "base",
        request: "pause",
        root: "work",
      });
      assert.ok(yield* Effect.isFailure(src({ invocationId: "blocked" })));
      assert.ok(
        yield* Effect.isFailure(src({ ...input, attemptID: randomUUID() })),
      );
      assert.ok(
        (yield* src({
          ...input,
          kind: "model.settle",
          inputTokens: 1,
          outputTokens: 1,
        })).allowed,
      );
      assert.equal(
        (yield* sql`SELECT * FROM sobol_tool_reservations`).length,
        0,
      );
      assert.equal((yield* sql`SELECT * FROM sobol_model_attempts`).length, 1);
      const childIntent = {
        ...intent,
        workOrderId: child,
        commandId: "child-bind",
        threadId: "child-thread",
        credentialDigest: digest("b".repeat(64)),
        workerId: "f".repeat(64),
        maxModelAttempts: 1,
      };
      const childTurn = {
        ...turn,
        threadId: "child-thread",
        runId: "child-run",
        attemptId: "child-attempt",
        providerThreadId: "child-pt",
        sessionID: "child-session",
        model: "sobol-fixture/inert-alt",
      };
      const childCall = (
        data: Record<string, unknown>,
        principal = "Bearer " + "b".repeat(64),
      ) =>
        admit(sql, principal, {
          ...body,
          workOrderId: child,
          sessionID: childTurn.sessionID,
          ...data,
        });
      assert.ok(yield* Effect.isFailure(childCall(input)));
      assert.ok(
        yield* Effect.isFailure(
          sql.withTransaction(
            bindTurn(
              sql,
              childIntent,
              { ...childTurn, model: "sobol-fixture/inert" },
              2,
            ),
          ),
        ),
      );
      yield* sql`INSERT INTO orchestration_v2_projection_threads VALUES ('child-thread','child-pt',NULL,NULL)`;
      yield* sql`INSERT INTO orchestration_v2_projection_runs VALUES ('child-run','child-thread','running','{"activeAttemptId":"child-attempt","modelSelection":{"model":"sobol-fixture/inert-alt"}}')`;
      yield* sql`INSERT INTO orchestration_v2_projection_run_attempts VALUES ('child-attempt','child-run','child-pt','child-thread','running')`;
      yield* sql`INSERT INTO orchestration_v2_projection_provider_threads VALUES ('child-pt','child-thread','active',NULL,'{"providerInstanceId":"opencode","nativeThreadRef":{"nativeId":"child-session","strength":"strong"}}')`;
      yield* sql.withTransaction(bindTurn(sql, childIntent, childTurn, 2));
      assert.ok(yield* Effect.isFailure(childCall(input, authorized)));
      assert.equal(
        (yield* childCall({ ...input, attemptID: randomUUID() })).allowed,
        false,
      );
      const alt = { ...input, model: "inert-alt", attemptID: randomUUID() };
      assert.ok((yield* childCall(alt)).allowed);
      assert.equal(
        (yield* childCall({ ...alt, attemptID: randomUUID() })).allowed,
        false,
      );
      assert.ok(
        (yield* childCall({
          ...alt,
          kind: "model.settle",
          inputTokens: 2,
          outputTokens: 1,
        })).allowed,
      );
      yield* command({
        op: "resume",
        branch: "base",
        request: "resume",
        root: "work",
      });
      assert.ok((yield* src({ invocationId: "resumed" })).allowed);
      assert.ok(
        yield* Effect.isFailure(
          activeModel(
            sql,
            instanceId(String(base.namespace), "missing"),
            "sobol-fixture/inert",
          ),
        ),
      );
      assert.ok(
        yield* Effect.isFailure(
          activeModel(sql, "s5.malformed", "sobol-fixture/inert"),
        ),
      );
      const counts =
        yield* sql`SELECT model,COUNT(*) AS total FROM sobol_model_attempts GROUP BY model ORDER BY model`;
      assert.deepEqual(
        counts.map((x) => [x.model, x.total]),
        [
          ["inert", 1],
          ["inert-alt", 1],
        ],
      );
    }).pipe(Effect.provide(NodeSqlite.layer({ filename: ":memory:" }))),
  ));

test("native catalog and launch authority use the exact instance and model", () => {
  const slug = "new-vendor/custom/model:2027";
  const provider = {
    instanceId: "localLab" as ProviderInstanceId, enabled: true, installed: true, status: "ready" as const,
    auth: { status: "authenticated" as const }, models: [{ slug, name: "Custom", isCustom: true, capabilities: null }],
  };
  const other = { ...provider, instanceId: "cloudLab" as ProviderInstanceId };
  const catalog = nativeSelectionCatalog([provider, other]);
  const one = { instanceId: provider.instanceId, model: slug };
  const two = { instanceId: other.instanceId, model: slug };
  const id = nativeSelectionId(one);
  assert.deepEqual(catalog.get(id), one);
  assert.notEqual(id, nativeSelectionId(two));
  assert.equal(matchesNativeGrant(id, one, undefined), false);
  assert.equal(matchesNativeGrant(id, one, two), false);
  assert.equal(matchesNativeGrant(id, { ...one, model: "client-chosen" }, one), false);
  assert.equal(matchesNativeGrant(id, one, one), true);
  assert.equal(nativeSelectionCatalog([{ ...provider, modelsRetained: true }]).size, 0);
  assert.equal(nativeSelectionCatalog([{ ...provider, enabled: false }]).size, 0);
  assert.equal(nativeSelectionCatalog([{ ...provider, auth: {status: "unauthenticated"} }]).size, 0);
});
