import * as ProviderAdapter from "@t3tools/provider-core/server/ProviderAdapter";
import * as Effect from "effect/Effect";

// The committed writer classifies this run independently of the optional prompt/handoff path.
// A projected managed input that loses its grant must never be treated as an ordinary dispatch.
export function sessionForIssuedTurn(
  session: ProviderAdapter.ProviderAdapterV2SessionRuntime,
  grant: NonNullable<ProviderAdapter.ProviderAdapterV2TurnInput["sobolPhysicalGrant"]>,
  turn: { readonly threadId: string; readonly runId: string; readonly attemptId: string; readonly sessionID: string | null },
): ProviderAdapter.ProviderAdapterV2SessionRuntime {
  Object.freeze(grant);
  type Start = ProviderAdapter.ProviderAdapterV2TurnInput;
  const check = (input: Pick<Start, "threadId" | "runId" | "attemptId" | "providerThread" | "sobolPhysicalGrant">) => {
    const native = input.providerThread.nativeThreadRef;
    return input.sobolPhysicalGrant === grant && input.threadId === turn.threadId &&
      input.runId === turn.runId && input.attemptId === turn.attemptId &&
      native?.strength === "strong" && native.nativeId != null && native.nativeId === turn.sessionID
      ? Effect.void
      : Effect.fail(new ProviderAdapter.ProviderAdapterTurnStartError({
          driver: session.driver, threadId: input.threadId, runId: input.runId,
          providerThreadId: input.providerThread.id, refusedBeforePrompt: true,
          cause: "The native provider dispatch no longer matches the issued work order.",
        }));
  };
  // Defer calling the driver until the guard succeeds, including synchronous driver setup.
  return {
    ...session,
    startTurn: (input) => check(input).pipe(Effect.andThen(() => session.startTurn(input))),
    ...(session.resumeTurn === undefined ? {} : {
      resumeTurn: (input: ProviderAdapter.ProviderAdapterV2ResumeTurnInput) =>
        check(input).pipe(Effect.andThen(() => session.resumeTurn!(input))),
    }),
    ...(session.compactThread === undefined ? {} : {
      compactThread: (input: Start) => check(input).pipe(Effect.andThen(() => session.compactThread!(input))),
    }),
  };
}
