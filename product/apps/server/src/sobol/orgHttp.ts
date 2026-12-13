import {provisionEffectPermit} from "./officeEffectPermit.ts";
import {provisionBootstrap} from "./officeBootstrapPermit.ts";
import { stageOfficeInput } from "./officeStageInput.ts";
import * as Context from "effect/Context";
import {ProviderRegistry} from "../provider/ProviderRegistry.ts";
import {nativeSelectionCatalog} from "./nativeModelSelection.ts";
import {provisionDelegation} from "./officeDelegation.ts";
import {ownerCutover} from "./officeHostAuthority.ts";
import {OfficeFault} from "./officeAuthority.ts";
import {openOfficeBudget} from "./officeBudget.ts";
import { submitReattestation } from "./reviewReattest.ts";
import * as ByteSize from "effect/ByteSize";
import * as Effect from "effect/Effect";
import * as SqlClient from "effect/sql/SqlClient";
import { HttpRouter, HttpServerRequest, HttpServerResponse } from "effect/http";
import * as HttpIncomingMessage from "effect/http/HttpIncomingMessage";
import { AuthAccessWriteScope } from "@t3tools/contracts";
import * as EnvironmentAuth from "../auth/EnvironmentAuth.ts";
import { importInstallationAssets } from "./officeInstallationAssets.ts";
import { isRecord } from "./intent.ts";
import { execute, organizationCommand } from "./orgRuntime.ts";
import { provisionProgram } from "./officeProvision.ts";
import { submitReview } from "./review.ts";
import { checkRestoreObjects } from "./orgRestoreObjects.ts";

const reply = (status: number, body: unknown) =>
  HttpServerResponse.jsonUnsafe(body, {
    status,
    headers: { "cache-control": "no-store" },
  });
const forbidden = () => reply(403, { error: "owner_authorization_required" });
const limit = 16 * 1024 * 1024;

export const layer = HttpRouter.add(
  "POST",
  "/api/sobol/v1/organization",
  Effect.gen(function* () {
    const request = yield* HttpServerRequest.HttpServerRequest;
    const socket = isRecord(request.source) ? request.source.socket : undefined;
    const peer = isRecord(socket) ? socket.remoteAddress : null;
    if (
      (peer !== "127.0.0.1" && peer !== "::1" && peer !== "::ffff:127.0.0.1") ||
      ["origin", "forwarded", "x-forwarded-for", "x-forwarded-host"].some(
        (k) => request.headers[k] !== undefined,
      ) ||
      !request.headers.authorization?.startsWith("Bearer ")
    )
      return forbidden();
    const auth = yield* EnvironmentAuth.EnvironmentAuth;
    const session = yield* auth
      .authenticateHttpRequest(request)
      .pipe(Effect.option);
    if (
      session._tag !== "Some" ||
      !session.value.scopes.includes(AuthAccessWriteScope) ||
      ![
        "desktop-bootstrap",
        EnvironmentAuth.INTERNAL_ADMINISTRATIVE_BOOTSTRAP_SUBJECT,
      ].includes(session.value.subject)
    )
      return forbidden();
    if (Number(request.headers["content-length"] ?? 0) > limit)
      return reply(413, { error: "command_too_large" });
    const sql = yield* SqlClient.SqlClient;
    const sessionId=session.value.sessionId;
    return yield* request.json.pipe(
      Effect.provideService(
        HttpIncomingMessage.MaxBodySize,
        ByteSize.bytes(limit),
      ),
      Effect.flatMap((body) => Effect.gen(function*(){ return yield* (
        isRecord(body) && body.op==="control.importAssets"
          ? importInstallationAssets(sql,sessionId,body)
          : isRecord(body) && body.op==="control.stageInput"
          ? stageOfficeInput(sql,sessionId,body)
          : isRecord(body) && typeof body.op==="string" && ["cutover.target","cutover.status","cutover.retire","cutover.activate","control.effectEvidence"].includes(body.op)
          ? sql.withTransaction(execute(sql,ownerCutover(sessionId,body)))
          : isRecord(body) && body.op==="control.delegationProfile"
          ? sql.withTransaction(execute(sql,provisionDelegation(sessionId,body)))
          : isRecord(body) && (body.op==="control.approveEffectDecision" || body.op==="control.revokeEffectDecision")
          ? sql.withTransaction(execute(sql,provisionEffectPermit(sessionId,body)))
          : isRecord(body) && (body.op==="control.approveBootstrap" || body.op==="control.revokeBootstrap")
          ? sql.withTransaction(execute(sql,provisionBootstrap(sessionId,body)))
          : isRecord(body) && body.op==="control.fund"
          ? sql.withTransaction(execute(sql,openOfficeBudget(sessionId,body)))
          : isRecord(body) && (body.op === "control.grant" || body.op === "control.revoke")
          ? Effect.gen(function*(){
              const needsCatalog=body.op==="control.grant"&&Array.isArray(body.permissions)&&body.permissions.some(p=>typeof p==="string"&&p.startsWith("sobol:model:select:"));
              const providers=needsCatalog?yield* Effect.withFiber(f=>Context.getOrUndefined(f.context,ProviderRegistry)?.getProviders??Effect.succeed([])):[];
              return yield* sql.withTransaction(execute(sql,provisionProgram(sessionId,body,new Set(nativeSelectionCatalog(providers).keys()))));
            })
          : isRecord(body) && body.op === "review.reattest"
          ? submitReattestation(sql, body)
          : isRecord(body) && body.op === "review.submit"
          ? submitReview(sql, body)
          : Effect.tryPromise(() => checkRestoreObjects(body)).pipe(
          Effect.andThen(organizationCommand(sql, body)),
        )
      )})),
      Effect.map((value) => reply(200, value)),
      Effect.catch(error => {
        const cause=error instanceof OfficeFault ? error :
          typeof error==="object" && error!==null && "cause" in error && error.cause instanceof OfficeFault ? error.cause : null;
        return Effect.succeed(reply(cause?.code==="FORBIDDEN"?403:409,{error:cause?.code??"organization_command_rejected"}));
      }),
    );
  }),
);
