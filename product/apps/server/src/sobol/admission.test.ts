import * as NodeSqliteClient from "@t3tools/shared/nodeSqliteClient";
import assert from "node:assert/strict";
import { test } from "node:test";
import { chmodSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import * as Effect from "effect/Effect";
import * as Context from "effect/Context";
import * as Layer from "effect/Layer";
import { HttpRouter, HttpClient, HttpClientRequest } from "effect/http";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as SobolHttp from "./http.ts";
import * as SqlClient from "effect/sql/SqlClient";
import { admit, assertOrdinaryNativeTurn, bindTurn } from "./admission.ts";
import { parseIntent, readIntent, readTurnIntent } from "./intent.ts";

import { token, intent, turn, body, setup } from "./admissionTestFixture.ts";

test("binds one exact attempt and never reissues a permit after a lost reply", () =>
  Effect.runPromise(
    Effect.gen(function* () {
      const sql = yield* setup;
      const bind = (updated = intent) => sql.withTransaction(bindTurn(sql, updated, turn, 8));
      const request = (delta = {}, secret = token) =>
        admit(sql, "Bearer " + secret, { ...body, ...delta });
      assert.ok(yield* Effect.isFailure(request()));
      yield* bind();
      yield* bind();
      assert.ok(yield* Effect.isFailure(bind({ ...intent, allowedCommands: ["node server.js"] })));
      assert.ok(
        yield* Effect.isFailure(
          sql.withTransaction(bindTurn(sql, intent, { ...turn, sessionID: "other" }, 8)),
        ),
      );
      for (const delta of [
        { sessionID: "stale" },
        { generation: 2 },
        { tool: "alias" },
        { input: { command: "node --version", workdir: "/" } },
        { input: { command: "echo forbidden" } },
      ]) {
        assert.ok(yield* Effect.isFailure(request(delta)));
      }
      assert.ok(yield* Effect.isFailure(request({}, "b".repeat(64))));
      // Switching the current provider thread fences the old mapping even if its native row is still active.
      yield* sql`UPDATE orchestration_v2_projection_threads SET active_provider_thread_id='replacement'`;
      assert.ok(yield* Effect.isFailure(request()));
      yield* sql`UPDATE orchestration_v2_projection_threads SET active_provider_thread_id='pt'`;
      assert.equal((yield* sql`SELECT * FROM sobol_tool_reservations`).length, 0);
      assert.deepStrictEqual(yield* request(), {
        allowed: true,
        workOrderId: "order",
        generation: 1,
        workerId: intent.workerId,
        invocationId: "call1",
      });
      assert.ok(yield* Effect.isFailure(request()));
      assert.ok(yield* Effect.isFailure(request({ invocationId: "new-id" })));
      yield* sql`UPDATE orchestration_v2_projection_runs SET status='interrupted'`;
      assert.ok(
        yield* Effect.isFailure(
          request({
            invocationId: "unused",
            input: { command: "node --help" },
          }),
        ),
      );
      assert.equal((yield* sql`SELECT * FROM sobol_tool_reservations`).length, 1);
      assert.equal((yield* sql`SELECT * FROM orchestration_command_receipts`).length, 1);
    }).pipe(Effect.provide(NodeSqliteClient.layer({ filename: ":memory:" }))),
  ));

test("private intent rejects shared or symbolic-link inputs", () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-intent-"));
  const path = join(dir, "intent");
  try {
    writeFileSync(path, JSON.stringify(intent), { mode: 0o600 });
    assert.deepStrictEqual(readIntent(path), intent);
    symlinkSync(path, join(dir, "link"));
    assert.throws(() => readIntent(join(dir, "link")));
    chmodSync(path, 0o644);
    assert.throws(() => readIntent(path));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("a lost reply stays spent after reopening the database", async () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-reopen-"));
  const filename = join(dir, "candidate.sqlite");
  try {
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* setup;
        yield* sql.withTransaction(bindTurn(sql, intent, turn, 42));
        yield* admit(sql, "Bearer " + token, body);
      }).pipe(Effect.provide(NodeSqliteClient.layer({ filename }))),
    );
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* SqlClient.SqlClient;
        yield* sql.withTransaction(bindTurn(sql, intent, turn, 42));
        assert.ok(yield* Effect.isFailure(admit(sql, "Bearer " + token, body)));
        assert.equal((yield* sql`SELECT * FROM sobol_tool_reservations`).length, 1);
      }).pipe(Effect.provide(NodeSqliteClient.layer({ filename }))),
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("T3 loopback listener admits shell and an independently scoped observation", () =>
  Effect.runPromise(
    Effect.gen(function* () {
      const sql = yield* setup;
      const browserUrl = "http://127.0.0.1:4180/";
      yield* sql.withTransaction(bindTurn(sql, parseIntent({ ...intent, browserUrl }), turn, 17));
      const services = yield* Layer.build(
        HttpRouter.serve(
          SobolHttp.layer.pipe(Layer.provide(Layer.succeed(SqlClient.SqlClient, sql))),
          { disableLogger: true, disableListenLog: true },
        ).pipe(Layer.provideMerge(NodeHttpServer.layerTest)),
      );
      const client = Context.get(services, HttpClient.HttpClient);
      const send = (payload: Record<string, unknown>, headers: Record<string, string> = {}) =>
        client.execute(
          HttpClientRequest.post("/api/sobol/v1/admit").pipe(
            HttpClientRequest.setHeaders({
              authorization: "Bearer " + token,
              ...headers,
            }),
            HttpClientRequest.bodyJsonUnsafe(payload),
          ),
        );
      const browser = {
        ...body,
        tool: "browser_screenshot",
        invocationId: "observation",
        input: { url: browserUrl },
      };
      assert.equal((yield* send(body, { origin: "https://example.invalid" })).status, 403);
      assert.equal(
        (yield* send({ ...browser, input: { url: "http://127.0.0.1:9999/" } })).status,
        403,
      );
      assert.equal((yield* send(body)).status, 200);
      const observed = yield* send(browser);
      assert.equal(observed.status, 200);
      assert.deepStrictEqual(yield* observed.json, {
        allowed: true,
        workOrderId: "order",
        generation: 1,
        workerId: intent.workerId,
        invocationId: "observation",
      });
      assert.equal((yield* send(browser)).status, 403);
      assert.equal((yield* sql`SELECT * FROM sobol_tool_reservations`).length, 2);
    }).pipe(Effect.scoped, Effect.provide(NodeSqliteClient.layer({ filename: ":memory:" }))),
  ));

test("a fresh native driver runs without a Sobol credential and a resumed organization thread retains its enrollment", () =>
  Effect.runPromise(
    Effect.gen(function* () {
      const sql = yield* setup;
      const fresh = { ...turn, threadId: "fresh", runId: "fresh-run", providerThreadId: "fresh-provider-thread", sessionID: "fresh-session" };
      assert.equal(readTurnIntent("standard-provider", {}), undefined);
      assert.throws(() => readTurnIntent("standard-provider", { SOBOL_A1_INTENT: "" }), /missing_sobol_intent/);
      yield* assertOrdinaryNativeTurn(sql, turn);
      yield* sql.withTransaction(bindTurn(sql, intent, turn, 8));
      yield* assertOrdinaryNativeTurn(sql, fresh);
      for (const identity of [
        { ...fresh, threadId: turn.threadId },
        { ...fresh, providerThreadId: turn.providerThreadId },
        { ...fresh, runId: turn.runId },
        { ...fresh, sessionID: turn.sessionID },
      ]) assert.ok(yield* Effect.isFailure(assertOrdinaryNativeTurn(sql, identity)));
      yield* assertOrdinaryNativeTurn(sql, { ...fresh, sessionID: turn.sessionID, providerInstanceId: "other-provider" });
    }).pipe(Effect.provide(NodeSqliteClient.layer({ filename: ":memory:" }))),
  ));
