import {
  createEnvironmentRpcCommand,
  followStreamInEnvironment,
  runAtomCommand,
  squashAtomCommandFailure,
} from "@t3tools/client-runtime/state/runtime";
import { WS_METHODS, type EnvironmentId } from "@t3tools/contracts";
import { useAtomValue } from "@effect/atom-react";
import {
  parseSobolOutput,
  parseSobolStreamMessage,
  type SobolOperation,
  type SobolInput,
} from "@t3tools/contracts/sobol-office";
import { connectionAtomRuntime } from "../connection/runtime";
import { appAtomRegistry } from "../rpc/atomRegistry";
import type { Call, Scope } from "./model";
import type { FeedCursor, Observe } from "./watch";
import { subscribeDynamic } from "@t3tools/client-runtime/rpc";
import * as Effect from "effect/Effect";
import * as Stream from "effect/Stream";
import { Atom } from "effect/reactivity";

const query = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "sobol:office:query",
  tag: WS_METHODS.sobolOfficeQuery,
});
const command = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "sobol:office:command",
  tag: WS_METHODS.sobolOfficeCommand,
});
export function useOfficePermissions(environmentId: EnvironmentId | null) {
  const read = useAtomValue(query.permissionAtom(environmentId));
  const operate = useAtomValue(command.permissionAtom(environmentId));
  return { read, operate };
}
export function officeClient(environmentId: EnvironmentId): Call {
  return async <Op extends SobolOperation>(operation: Op, input: SobolInput<Op>) => {
    const result = await runAtomCommand(
      appAtomRegistry,
      "requestId" in input ? command : query,
      { environmentId, input: { operation, input } },
      { reportFailure: false },
    );
    if (result._tag !== "Success") throw squashAtomCommandFailure(result);
    return parseSobolOutput(operation, result.value);
  };
}

export function officeObserver(environmentId: EnvironmentId, scope: Scope): Observe {
  return (cursor, signal, disconnected) => {
    const check = (wire: unknown) => {
      try {
        const frame = parseSobolStreamMessage(wire);
        const applied: FeedCursor = cursor();
        if (
          frame.kind === "resnapshot_required" ||
          frame.serverEpoch !== applied.serverEpoch ||
          frame.bindingEpoch !== applied.bindingEpoch ||
          frame.grantEpoch !== applied.grantEpoch
        ) {
          signal({ kind: "resnapshot" });
          return;
        }
        if (frame.kind === "heartbeat") return;
        const target = frame.scope;
        if (
          target.organizationId !== scope.organizationId ||
          target.branchId !== scope.branchId ||
          target.rootId !== scope.rootId ||
          target.extent !== scope.extent ||
          frame.readPoint.branchId !== scope.branchId ||
          frame.events.some((e) => e.commitSeq > frame.deliveredThroughCommitSeq)
        ) {
          signal({
            kind: "incompatible",
            detail: "Поток не соответствует выбранной области или фиксации",
          });
          return;
        }
        signal({ kind: "committed", through: frame.deliveredThroughCommitSeq });
      } catch (error) {
        signal({ kind: "incompatible", detail: String(error) });
      }
    };
    const stream = followStreamInEnvironment(
      environmentId,
      subscribeDynamic(WS_METHODS.sobolOfficeObserve, () =>
        Effect.sync(() => ({ scope, ...cursor() })),
      ),
    ).pipe(Stream.tap((wire) => Effect.sync(() => check(wire))));
    const atom = connectionAtomRuntime.atom(stream).pipe(Atom.setIdleTTL(0));
    return appAtomRegistry.subscribe(
      atom,
      (result) => {
        if (result._tag === "Failure") disconnected(squashAtomCommandFailure(result));
      },
      { immediate: true },
    );
  };
}
