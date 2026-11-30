import * as ByteSize from "effect/ByteSize";
import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { HttpRouter, HttpServerRequest, HttpServerResponse } from "effect/http";
import * as HttpIncomingMessage from "effect/http/HttpIncomingMessage";
import { admitWorkerCapture } from "./officeWorkerCapture.ts";
import { admitManagedTool } from "./officeNativeTool.ts";
import { admitManagedPlan } from "./officeNativePlan.ts";
import { admit } from "./admission.ts";
import { admitNativePhysical } from "./officePhysicalAdmission.ts";
import { isRecord } from "./intent.ts";

const denied = () =>
  HttpServerResponse.jsonUnsafe(
    { allowed: false },
    { status: 403, headers: { "cache-control": "no-store" } },
  );
export const layer = HttpRouter.add(
  "POST",
  "/api/sobol/v1/admit",
  Effect.gen(function* () {
    const request = yield* HttpServerRequest.HttpServerRequest;
    const source: unknown = request.source;
    const socket = isRecord(source) ? source.socket : null;
    const peer = isRecord(socket) ? socket.remoteAddress : null;
    if (
      (peer !== "127.0.0.1" && peer !== "::1" && peer !== "::ffff:127.0.0.1") ||
      ["origin", "forwarded", "x-forwarded-for", "x-forwarded-host"].some(
        (name) => request.headers[name] !== undefined,
      ) ||
      !/^Bearer [0-9a-f]{64}$/.test(request.headers.authorization ?? "") ||
      Number(request.headers["content-length"] ?? "0") > 64 * 1024
    )
      return denied();
    const sql = yield* SqlClient.SqlClient;
    return yield* request.json.pipe(
      Effect.provideService(HttpIncomingMessage.MaxBodySize, ByteSize.bytes(64 * 1024)),
      Effect.flatMap((body) =>
        isRecord(body)
          ? body.kind === "office.model.reserve" || body.kind === "office.model.settle"
            ? admitNativePhysical(sql, request.headers.authorization!, body)
            : ["office.plan.capture","office.plan.record","office.plan.receipt"].includes(String(body.kind))
              ? admitManagedPlan(sql,request.headers.authorization!,body)
              : body.kind==="office.worker.report" || body.kind==="office.worker.screenshot"
                ? admitWorkerCapture(sql,request.headers.authorization!,body)
                : body.kind==="office.tool.check" || body.kind==="office.tool.reserve"
                  ? admitManagedTool(sql,request.headers.authorization!,body)
                  : admit(sql, request.headers.authorization, body)
          : Effect.fail("invalid_sobol_admission"),
      ),
      Effect.map((reply) =>
        reply.allowed
          ? HttpServerResponse.jsonUnsafe(reply, { headers: { "cache-control": "no-store" } })
          : "error" in reply
            ? HttpServerResponse.jsonUnsafe(reply, {
                status: reply.error === "tool_forbidden" ? 403 : reply.error === "stale_plan" ? 409 : 404,
                headers: { "cache-control": "no-store" },
              })
            : denied(),
      ),
      Effect.catchCause(() => Effect.succeed(denied())),
    );
  }),
);
