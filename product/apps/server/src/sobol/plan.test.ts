import assert from "node:assert/strict";
import { test } from "node:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import * as NodeSqliteClient from "@t3tools/shared/nodeSqliteClient";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as Context from "effect/Context";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as SqlClient from "effect/sql/SqlClient";
import { HttpRouter, HttpClient, HttpClientRequest } from "effect/http";
import { admit, bindProfile } from "./admission.ts";
import { body, intent, setup, token, turn } from "./admissionTestFixture.ts";
import { layer as http } from "./http.ts";
import { canonicalPlan } from "./planFormat.ts";
import { verifyFile } from "./verifyHistory.ts";
import { digest } from "./intent.ts";

const scope = {
  workOrderId: intent.workOrderId,
  generation: intent.generation,
  sessionID: turn.sessionID,
};
const capture = (key: string) => ({
  ...scope,
  kind: "plan.capture",
  contextKey: key,
});
const record = (key: string, revision: number, invocation: string, text = "Build the fixture") => {
  const plan = { steps: [{ text, verify: "Read the test result" }] };
  return {
    ...scope,
    kind: "plan.record",
    contextKey: key,
    expectedRevision: revision,
    invocationId: invocation,
    plan,
    digest: digest(canonicalPlan(plan)),
  };
};
const planIntent = { ...intent, planEnabled: true as const };

test("native plan API binds audience, captures a stable revision, serializes CAS and reconciles a lost acknowledgement", async () => {
  const prev = process.env.SOBOL_PLAN_PROFILE;
  const dir = mkdtempSync(join(tmpdir(), "sobol-plan-"));
  const filename = join(dir, "state.sqlite");
  const op = record("assistant-a", 0, "proposal-a");
  let winner = op;
  try {
    process.env.SOBOL_PLAN_PROFILE = "1";
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* setup;
        assert.ok(yield* Effect.isFailure(sql.withTransaction(bindProfile(sql, intent, turn, 21))));
        yield* sql.withTransaction(bindProfile(sql, planIntent, turn, 21));
        yield* sql.withTransaction(bindProfile(sql, planIntent, turn, 21));
        const services = yield* Layer.build(
          HttpRouter.serve(http.pipe(Layer.provide(Layer.succeed(SqlClient.SqlClient, sql))), {
            disableLogger: true,
            disableListenLog: true,
          }).pipe(Layer.provideMerge(NodeHttpServer.layerTest)),
        );
        const client = Context.get(services, HttpClient.HttpClient);
        const post = (data: Record<string, unknown>, secret = token) =>
          client.execute(
            HttpClientRequest.post("/api/sobol/v1/admit").pipe(
              HttpClientRequest.setHeaders({
                authorization: "Bearer " + secret,
              }),
              HttpClientRequest.bodyJsonUnsafe(data),
            ),
          );
        const keyB = "assistant-b";
        const proposalB = record(keyB, 0, "proposal-b", "Inspect the fixture");
        assert.equal((yield* post(capture("wrong"), "b".repeat(64))).status, 403);
        assert.equal((yield* post({ ...capture("wrong"), generation: 2 })).status, 403);
        assert.equal((yield* post({ ...op, kind: "plan.receipt" })).status, 404);
        assert.equal((yield* post(op)).status, 403);
        for (const key of [op.contextKey, keyB]) {
          const res = yield* post(capture(key));
          assert.equal(res.status, 200);
          assert.deepEqual(yield* res.json, {
            allowed: true,
            workOrderId: "order",
            generation: 1,
            contextKey: key,
            planRevision: 0,
            planRef: null,
            plan: null,
            criteriaRef: "sha256:" + intent.criteriaDigest,
            artifactRef: "sha256:" + intent.artifactDigest,
          });
        }
        assert.equal((yield* post({ ...body, contextKey: op.contextKey })).status, 403);
        assert.equal((yield* post({ ...op, digest: "0".repeat(64) })).status, 403);
        const responses = yield* Effect.all([post(op), post(proposalB)], {
          concurrency: "unbounded",
        });
        assert.deepEqual(responses.map((r) => r.status).sort(), [200, 409]);
        const winIndex = responses[0].status === 200 ? 0 : 1;
        winner = winIndex === 0 ? op : proposalB;
        const loser = winIndex === 0 ? proposalB : op;
        assert.deepEqual(yield* responses[1 - winIndex]!.json, {
          allowed: false,
          error: "stale_plan",
          planRevision: 1,
        });
        const ack = yield* responses[winIndex]!.json;
        assert.deepEqual(ack, {
          allowed: true,
          workOrderId: "order",
          generation: 1,
          contextKey: winner.contextKey,
          invocationId: winner.invocationId,
          expectedRevision: 0,
          planRevision: 1,
          planRef: "sha256:" + winner.digest,
          digest: winner.digest,
        });
        assert.deepEqual(yield* (yield* post(winner)).json, ack);
        assert.deepEqual(yield* (yield* post({ ...winner, kind: "plan.receipt" })).json, ack);
        assert.equal(
          (yield* post(record(winner.contextKey, 0, winner.invocationId, "Changed"))).status,
          403,
        );
        assert.equal((yield* post({ ...body, contextKey: loser.contextKey })).status, 403);
        assert.equal((yield* post({ ...body, contextKey: winner.contextKey })).status, 200);
        assert.deepEqual(yield* (yield* post(capture(loser.contextKey))).json, {
          allowed: true,
          workOrderId: "order",
          generation: 1,
          contextKey: loser.contextKey,
          planRevision: 0,
          planRef: null,
          plan: null,
          criteriaRef: "sha256:" + intent.criteriaDigest,
          artifactRef: "sha256:" + intent.artifactDigest,
        });
        const next = yield* post(capture("next"));
        assert.deepEqual(yield* next.json, {
          allowed: true,
          workOrderId: "order",
          generation: 1,
          contextKey: "next",
          planRevision: 1,
          planRef: "sha256:" + winner.digest,
          plan: winner.plan,
          criteriaRef: "sha256:" + intent.criteriaDigest,
          artifactRef: "sha256:" + intent.artifactDigest,
        });
        const patch = record("next", 1, "proposal-c", "Revise fixture");
        yield* sql`CREATE TEMP TRIGGER fail_receipt BEFORE INSERT ON orchestration_command_receipts WHEN NEW.command_type='sobol.plan.record' BEGIN SELECT RAISE(IGNORE); END`;
        assert.equal((yield* post(patch)).status, 403);
        assert.equal((yield* post({ ...patch, kind: "plan.receipt" })).status, 404);
        assert.equal((yield* sql`SELECT * FROM sobol_plan_versions`).length, 1);
        assert.equal((yield* sql`SELECT * FROM sobol_plan_blobs`).length, 1);
        yield* sql`DROP TRIGGER fail_receipt`;
        assert.equal((yield* post(patch)).status, 200);
        assert.equal(
          (yield* post({
            ...body,
            invocationId: "second-shell",
            input: { command: "node --help" },
            contextKey: winner.contextKey,
          })).status,
          403,
        );
        assert.equal((yield* sql`SELECT * FROM sobol_tool_reservations`).length, 1);
        assert.equal(
          (yield* sql`SELECT * FROM orchestration_events WHERE event_type='sobol.plan.committed'`)
            .length,
          2,
        );
        yield* sql`UPDATE orchestration_v2_projection_runs SET status='interrupted'`;
        assert.equal((yield* post(capture("late"))).status, 403);
        assert.equal((yield* post(winner)).status, 403);
        assert.deepEqual(yield* (yield* post({ ...winner, kind: "plan.receipt" })).json, ack);
      }).pipe(Effect.scoped, Effect.provide(NodeSqliteClient.layer({ filename }))),
    );
    assert.equal(verifyFile(filename).ordinal, 5);
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* SqlClient.SqlClient;
        const reply = yield* admit(sql, "Bearer " + token, {
          ...winner,
          kind: "plan.receipt",
        });
        assert.ok(reply.allowed && "planRevision" in reply && reply.planRevision === 1);
        assert.ok(yield* Effect.isFailure(sql`DELETE FROM sobol_plan_contexts`));
        assert.ok(
          yield* Effect.isFailure(
            sql`INSERT OR REPLACE INTO sobol_plan_blobs(digest,body) VALUES(${winner.digest},'bad')`,
          ),
        );
        assert.ok(
          yield* Effect.isFailure(
            sql`DELETE FROM orchestration_command_receipts WHERE command_type='sobol.plan.record'`,
          ),
        );
        delete process.env.SOBOL_PLAN_PROFILE;
        assert.ok(yield* Effect.isFailure(sql.withTransaction(bindProfile(sql, intent, turn, 21))));
      }).pipe(Effect.provide(NodeSqliteClient.layer({ filename }))),
    );
    for (const mutation of [
      "INSERT INTO orchestration_command_receipts SELECT 'sobol.plan:extra',aggregate_kind,aggregate_id,command_type,accepted_at,result_sequence,status,error,sobol_command_digest FROM orchestration_command_receipts WHERE command_type='sobol.plan.record' LIMIT 1",
      "INSERT INTO sobol_plan_blobs VALUES ('unused','{}')",
    ]) {
      const copy = join(dir, "orphan.sqlite");
      const original = new DatabaseSync(filename);
      try {
        original.prepare("VACUUM INTO ?").run(copy);
      } finally {
        original.close();
      }
      const bad = new DatabaseSync(copy);
      try {
        bad.exec(mutation);
      } finally {
        bad.close();
      }
      assert.throws(() => verifyFile(copy), /orphan_plan_projection/);
      rmSync(copy);
    }
    const corrupt = new DatabaseSync(filename);
    try {
      corrupt.exec(
        "DROP TRIGGER sobol_plan_blobs_no_UPDATE; UPDATE sobol_plan_blobs SET body='{}'",
      );
    } finally {
      corrupt.close();
    }
    assert.throws(() => verifyFile(filename), /plan_closure_mismatch/);
  } finally {
    if (prev === undefined) delete process.env.SOBOL_PLAN_PROFILE;
    else process.env.SOBOL_PLAN_PROFILE = prev;
    rmSync(dir, { recursive: true, force: true });
  }
});

test("canonical plan hashes use fixed fields, preserve text and enforce the model-facing bounds", () => {
  const good = { steps: [{ verify: "inspect", text: " keep\nspacing " }] };
  assert.equal(canonicalPlan(good), '{"steps":[{"text":" keep\\nspacing ","verify":"inspect"}]}');
  for (const plan of [
    null,
    { steps: [] },
    { steps: Array(13).fill(good.steps[0]) },
    { ...good, principal: "worker" },
    { steps: [{ ...good.steps[0], expectedRevision: 4 }] },
    { steps: [{ text: " ", verify: "ok" }] },
    { steps: [{ text: "x".repeat(351), verify: "ok" }] },
    { steps: [{ text: "x\0y", verify: "ok" }] },
  ])
    assert.throws(() => canonicalPlan(plan));
});
