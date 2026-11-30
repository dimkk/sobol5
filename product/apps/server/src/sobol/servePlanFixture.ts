/** Inert test fixture for cross-runtime contract tests. This module is outside the T3 server entry points. */
import { createServer } from "node:http";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as SqlClient from "effect/sql/SqlClient";
import { HttpRouter } from "effect/http";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import { setup, intent, turn } from "./admissionTestFixture.ts";
import { bindProfile } from "./admission.ts";
import * as Http from "./http.ts";
const port = Number(process.argv[2]);
if (
  !Number.isSafeInteger(port) ||
  port < 0 ||
  port > 65535 ||
  process.env.SOBOL_PLAN_PROFILE !== "1"
)
  throw new Error("usage: SOBOL_PLAN_PROFILE=1 node servePlanFixture.ts <local-port>");
await Effect.runPromise(
  Effect.gen(function* () {
    const sql = yield* setup;
    const nativeTurn = { ...turn, sessionID: "ses_plan" };
    yield* sql`UPDATE orchestration_v2_projection_provider_threads SET payload_json=json_set(payload_json,'$.nativeThreadRef.nativeId',${nativeTurn.sessionID}) WHERE provider_thread_id=${turn.providerThreadId}`;
    yield* sql.withTransaction(bindProfile(sql, { ...intent, planEnabled: true }, nativeTurn, 1));
    const tcp = createServer();
    const server = HttpRouter.serve(
      Http.layer.pipe(Layer.provide(Layer.succeed(SqlClient.SqlClient, sql))),
      { disableLogger: true, disableListenLog: true },
    ).pipe(Layer.provide(NodeHttpServer.layer(() => tcp, { host: "127.0.0.1", port })));
    yield* Layer.build(server);
    const address = tcp.address();
    if (!address || typeof address === "string") throw new Error("missing_tcp_listener");
    console.log(
      JSON.stringify({
        ready: true,
        port: address.port,
        sessionID: nativeTurn.sessionID,
        workOrderId: intent.workOrderId,
        generation: intent.generation,
      }),
    );
    yield* Effect.never;
  }).pipe(Effect.scoped, Effect.provide(NodeSqlite.layer({ filename: ":memory:" }))),
);
