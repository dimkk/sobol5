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
  type OwnerDirectory,
  type OwnerOverview,
  type OwnerProfileIntent,
} from "@t3tools/contracts/sobol-office";
import { connectionAtomRuntime } from "../connection/runtime";
import { newProjectId } from "../lib/utils";
import { findProjectByPath } from "@t3tools/client-runtime/state/projects";
import { projectEnvironment } from "../state/projects";
import { readProjects, waitForProject } from "../state/entities";
import { appAtomRegistry } from "../rpc/atomRegistry";
import {
  readStagedInput,
  type StageIntent,
  type AllowanceIntent,
  type RevocationIntent,
} from "./ownerActions";
import type { Call, Scope } from "./model";
import { pageSignal, type FeedCursor, type Observe } from "./watch";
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
          frame.events.some(
            (e) => e.branchId !== scope.branchId || e.commitSeq > frame.deliveredThroughCommitSeq,
          )
        ) {
          signal({
            kind: "incompatible",
            detail: "Поток не соответствует выбранной области или фиксации",
          });
          return;
        }
        signal(
          pageSignal(
            frame.deliveredThroughCommitSeq,
            frame.readPoint.commitSeq,
            frame.coverage.history,
          ),
        );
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

async function ownerRead(
  environmentId: EnvironmentId,
  operation: "owner.list" | "owner.overview",
  input: { scope: Scope } | Record<string, never>,
) {
  const result = await runAtomCommand(
    appAtomRegistry,
    query,
    { environmentId, input: { operation, input } },
    { reportFailure: false },
  );
  if (result._tag !== "Success") throw squashAtomCommandFailure(result);
  if (!result.value || typeof result.value !== "object" || "error" in result.value) {
    throw Error("Сводка владельца недоступна с текущими правами.");
  }
  return result.value;
}

export async function ownerDirectory(environmentId: EnvironmentId): Promise<OwnerDirectory> {
  const data = (await ownerRead(environmentId, "owner.list", {})) as OwnerDirectory;
  if (!Array.isArray(data.branches) || !Number.isSafeInteger(data.policyRevision)) {
    throw Error("Каталог организаций не соответствует версии Office.");
  }
  return data;
}

export async function ownerOverview(
  environmentId: EnvironmentId,
  scope: Scope,
): Promise<OwnerOverview> {
  if (scope.rootId !== null || scope.extent !== "subtree") throw Error("Выберите всю организацию.");
  const data = (await ownerRead(environmentId, "owner.overview", { scope })) as OwnerOverview;
  if (
    data.branchId !== scope.branchId ||
    !Number.isSafeInteger(data.commitSeq) ||
    ![
      data.accounts,
      data.profiles,
      data.goals,
      data.windows,
      data.trace,
      data.exams,
      data.signals,
    ].every(Array.isArray)
  ) {
    throw Error("Сводка относится к другой ветви или версии Office.");
  }
  return data;
}

export async function createTimedGoal(
  environmentId: EnvironmentId,
  input: SobolInput<"workOrder.create"> & { deadlineMs: number },
) {
  const result = await runAtomCommand(
    appAtomRegistry,
    command,
    { environmentId, input: { operation: "owner.goal", input } },
    { reportFailure: false },
  );
  if (result._tag !== "Success") throw squashAtomCommandFailure(result);
  const receipt = parseSobolOutput("workOrder.create", result.value);
  if (receipt.requestId !== input.requestId || receipt.audit.operation !== "workOrder.create") {
    throw Error("Получен ответ на другой запрос.");
  }
  return receipt;
}

export async function setOwnerProfile(environmentId: EnvironmentId, input: OwnerProfileIntent) {
  const result = await runAtomCommand(
    appAtomRegistry,
    command,
    { environmentId, input: { operation: "owner.profile", input } },
    { reportFailure: false },
  );
  if (result._tag !== "Success") throw squashAtomCommandFailure(result);
  const receipt = parseSobolOutput("branch.configure", result.value);
  if (receipt.requestId !== input.requestId) throw Error("Получен ответ на другой запрос.");
  return receipt;
}

export type FirstFunding = {
  scope: Scope;
  requestId: string;
  expected: OwnerProfileIntent["expected"];
  amount: {
    money: null | { currency: "XTS"; minorUnits: number };
    tokens: number;
    wallTimeMs: number;
  };
  tariff: { inputTokenMinorUnits: number; outputTokenMinorUnits: number };
};

export async function fundOrganization(environmentId: EnvironmentId, input: FirstFunding) {
  const result = await runAtomCommand(
    appAtomRegistry,
    command,
    { environmentId, input: { operation: "owner.fund", input } },
    { reportFailure: false },
  );
  if (result._tag !== "Success") throw squashAtomCommandFailure(result);
  const data = result.value as { budgetId: string; branchRevision: number; commitSeq: number };
  if (
    !data ||
    typeof data.budgetId !== "string" ||
    !Number.isSafeInteger(data.branchRevision) ||
    !Number.isSafeInteger(data.commitSeq)
  )
    throw Error("Нет подтверждения создания бюджета. Сверьте счета до следующей операции.");
  return data;
}

export async function stageGoal(environmentId: EnvironmentId, input: StageIntent) {
  const result = await runAtomCommand(
    appAtomRegistry,
    command,
    { environmentId, input: { operation: "owner.stage", input } },
    { reportFailure: false },
  );
  if (result._tag !== "Success") throw squashAtomCommandFailure(result);
  return readStagedInput(input, result.value);
}

export async function registerOfficeProject(
  environmentId: EnvironmentId,
  scope: Scope,
  workspaceRoot: string,
  title: string,
) {
  const before = await ownerOverview(environmentId, scope);
  if (before.projectReady) return;
  if (before.projectReady !== false || !workspaceRoot || before.workspaceRoot !== workspaceRoot)
    throw Error("Папка установки изменилась. Обновите сводку и проверьте путь.");
  const projects = readProjects().filter((project) => project.environmentId === environmentId);
  const existing = findProjectByPath(projects, workspaceRoot);
  if (existing)
    throw Error(
      "Проект уже зарегистрирован в T3. Проверьте, что он не в архиве, и обновите сводку.",
    );
  const projectId = newProjectId();
  const result = await runAtomCommand(
    appAtomRegistry,
    projectEnvironment.create,
    {
      environmentId,
      input: {
        projectId,
        title,
        workspaceRoot,
        createWorkspaceRootIfMissing: false,
        defaultModelSelection: null,
      },
    },
    { reportFailure: false },
  );
  if (result._tag !== "Success") throw squashAtomCommandFailure(result);
  await waitForProject({ environmentId, projectId });
  const after = await ownerOverview(environmentId, scope);
  if (!after.projectReady || (after.workspaceRoot && after.workspaceRoot !== workspaceRoot))
    throw Error("Проект добавлен, но связь с рабочей папкой не подтверждена. Обновите сводку.");
}

export async function grantAllowance(environmentId: EnvironmentId, input: AllowanceIntent) {
  const result = await runAtomCommand(
    appAtomRegistry,
    command,
    { environmentId, input: { operation: "owner.allowance", input } },
    { reportFailure: false },
  );
  if (result._tag !== "Success") throw squashAtomCommandFailure(result);
  return result.value;
}

export async function revokeAllowance(environmentId: EnvironmentId, input: RevocationIntent) {
  const result = await runAtomCommand(
    appAtomRegistry,
    command,
    { environmentId, input: { operation: "owner.revoke", input } },
    { reportFailure: false },
  );
  if (result._tag !== "Success") throw squashAtomCommandFailure(result);
  return result.value;
}
