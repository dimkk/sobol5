import {
  createEnvironmentRpcCommand,
  runAtomCommand,
  squashAtomCommandFailure,
} from "@t3tools/client-runtime/state/runtime";
import { WS_METHODS, type EnvironmentId } from "@t3tools/contracts";
import { useAtomValue } from "@effect/atom-react";
import {
  parseSobolOutput,
  type SobolOperation,
  type SobolInput,
} from "@t3tools/contracts/sobol-office";
import { connectionAtomRuntime } from "../connection/runtime";
import { appAtomRegistry } from "../rpc/atomRegistry";
import type { Call } from "./model";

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
