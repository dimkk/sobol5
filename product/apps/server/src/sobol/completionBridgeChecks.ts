import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { createServer } from "node:http";
import { join } from "node:path";
import { promisify } from "node:util";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import { HttpRouter } from "effect/http";
import * as SqlClient from "effect/sql/SqlClient";
import { layer as admissionHttp } from "./http.ts";

type Mode = "no-review" | "repair" | "accepted";

export function exerciseCompletionReceiver(
  source: SqlClient.SqlClient, directory: string, mode: Mode, workOrderId: string, token: string,
  review: { receiptRef: string; artifactRef: string } | undefined = undefined,
) {
  return Effect.gen(function* () {
    const checkout = process.env.SOBOL_TEST_REVIEW_OPENCODE;
    if (!checkout) return;
    // Each receiver gets a consistent, isolated T3 copy. Normal review assertions keep their own claim history.
    const snapshot = join(directory, "before-native-idle-" + mode + ".sqlite");
    yield* source.unsafe("VACUUM INTO ?", [snapshot]);
    yield* Effect.gen(function* () {
      const sql = yield* SqlClient.SqlClient;
      const tcp = createServer();
      yield* Layer.build(
        HttpRouter.serve(admissionHttp.pipe(Layer.provide(Layer.succeed(SqlClient.SqlClient, sql))), {
          disableLogger: true, disableListenLog: true,
        }).pipe(Layer.provide(NodeHttpServer.layer(() => tcp, { host: "127.0.0.1", port: 0 }))),
      );
      const address = tcp.address();
      assert.ok(address && typeof address === "object");
      const claims = () => sql`SELECT request FROM sobol_org_receipts WHERE json_type(reply,'$.stopMessageId')='text' AND json_type(reply,'$.reviewSequence')='integer'`;
      const before = yield* claims();
      const child = yield* Effect.tryPromise(() => promisify(execFile)("bun", [
        "test", "test/session-runner.test.ts", "-t", "joins a signed T3 result at the native idle boundary",
      ], {
        cwd: join(checkout, "packages", "core"),
        timeout: 90_000,
        env: {
          ...process.env, SOBOL_WORK_ORDER_ID: workOrderId, SOBOL_WORKER_TOKEN: token, SOBOL_GENERATION: "1",
          SOBOL_T3_ADMIT_URL: "http://127.0.0.1:" + address.port + "/api/sobol/v1/admit",
          SOBOL_COMPLETION_PROFILE: "1", SOBOL_PLAN_PROFILE: "1", SOBOL_TEST_IDLE_MODE: mode,
          SOBOL_TEST_IDLE_RECEIPT: review?.receiptRef, SOBOL_TEST_IDLE_ARTIFACT: review?.artifactRef,
        },
      }));
      assert.match(child.stderr, /1 pass/);
      const after = yield* claims();
      assert.equal(after.length, before.length + Number(mode === "repair"));
      if (mode === "repair") {
        const native = yield* sql`SELECT command_id FROM orchestration_command_receipts WHERE command_type='sobol.completion.claim'`;
        assert.equal(native.length, 1);
        assert.equal(native[0]!.command_id, after[0]!.request);
      }
    }).pipe(Effect.scoped, Effect.provide(NodeSqlite.layer({ filename: snapshot })));
  });
}
