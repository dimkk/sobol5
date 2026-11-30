import {
  PRIMARY_LOCAL_ENVIRONMENT_ID,
  SobolOwnerCommand,
} from "@t3tools/contracts";
import * as Effect from "effect/Effect";
import * as Option from "effect/Option";
import * as Schema from "effect/Schema";
import * as DesktopBackendPool from "../../backend/DesktopBackendPool.ts";
import * as DesktopLocalEnvironmentAuth from "../../backend/DesktopLocalEnvironmentAuth.ts";
import { SOBOL_ORGANIZATION_CHANNEL } from "../channels.ts";
import { makeIpcMethod } from "../DesktopIpc.ts";
import {
  localOrganizationOrigin,
  postOwnerOperation,
} from "./sobolOwnerTransport.ts";

export const sobolOrganization = makeIpcMethod({
  channel: SOBOL_ORGANIZATION_CHANNEL,
  payload: SobolOwnerCommand,
  result: Schema.Record(Schema.String, Schema.Json),
  handler: Effect.fn("desktop.ipc.sobolOrganization")(function* (command) {
    const pool = yield* DesktopBackendPool.DesktopBackendPool;
    const primary = (yield* pool.list).find(
      (b) => b.id === PRIMARY_LOCAL_ENVIRONMENT_ID,
    );
    const config = primary ? yield* primary.currentConfig : Option.none();
    if (Option.isNone(config))
      return yield* Effect.fail(new Error("Local T3 unavailable"));
    const target = yield* Effect.try(() =>
      localOrganizationOrigin(config.value.httpBaseUrl),
    );
    const auth = yield* DesktopLocalEnvironmentAuth.DesktopLocalEnvironmentAuth;
    const bearer = yield* auth.getBearerToken;
    return yield* Effect.tryPromise(() =>
      postOwnerOperation(target, bearer, command),
    );
  }),
});
