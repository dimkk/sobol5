import { useState } from "react";
import type { SobolOperation } from "@t3tools/contracts/sobol-office";
import { label } from "./OwnerLabels";
import { Action } from "./Action";
import { Funding } from "./Funding";
import type { Branch, Capabilities } from "./read";
import type { Call, Expected, Receipt, Scope } from "./model";

export function BranchControls({
  call,
  scope,
  branch,
  capabilities,
  expected,
  onReceipt,
}: {
  call: Call;
  scope: Scope;
  branch: Branch;
  capabilities: Capabilities;
  expected: Expected;
  onReceipt: (r: Receipt) => void;
}) {
  const operations = capabilities.availableOperations;
  const [action, choose] = useState<SobolOperation | null>(null);
  const [model, selectModel] = useState("");
  const [configureModel, setConfigureModel] = useState(true);
  const [strategyId, setStrategyId] = useState("");
  const [strategyDigest, setStrategyDigest] = useState("");
  const allowedModel = capabilities.allowedModelIds.includes(model)
    ? model
    : capabilities.allowedModelIds[0];
  const choices: [SobolOperation, string, boolean][] = [
    [
      "branch.configure",
      "Настроить ветвь",
      branch.parentBranchId !== null &&
        branch.activationGeneration === 0 &&
        branch.executionState === "paused" &&
        scope.rootId === null &&
        scope.extent === "subtree",
    ],
    ["budget.allocate", "Выделить бюджет", true],
    ["scope.resume", "Возобновить исполнение", branch.executionState === "paused"],
    ["scope.pause", "Приостановить исполнение", branch.executionState !== "paused"],
  ];
  return (
    <section>
      <h2>Исполнение ветви</h2>
      <p>
        {branch.name} · {label(branch.executionState)} · поколение {branch.activationGeneration}
      </p>
      <div className="so-toolbar">
        {choices
          .filter(([op]) =>
            op === "budget.allocate" ? branch.parentBranchId !== null : operations.includes(op),
          )
          .map(([op, label, enabled]) => (
            <button
              key={op}
              disabled={!enabled}
              aria-pressed={op === action}
              onClick={() => choose(op)}
            >
              {label}
            </button>
          ))}
      </div>
      {action === "branch.configure" && (
        <fieldset>
          <legend>Модель и инструкция</legend>
          {allowedModel && (
            <>
              <label>
                <input
                  type="checkbox"
                  checked={configureModel}
                  onChange={(e) => setConfigureModel(e.target.checked)}
                />
                Изменить модель
              </label>
              {configureModel && (
                <label>
                  Разрешённая модель
                  <select value={allowedModel} onChange={(e) => selectModel(e.target.value)}>
                    {capabilities.allowedModelIds.map((id) => (
                      <option key={id}>{id}</option>
                    ))}
                  </select>
                </label>
              )}
            </>
          )}
          <label>
            Идентификатор инструкции или навыка
            <input value={strategyId} onChange={(e) => setStrategyId(e.target.value)} />
          </label>
          <label>
            SHA-256 инструкции или навыка
            <input value={strategyDigest} onChange={(e) => setStrategyDigest(e.target.value)} />
          </label>
        </fieldset>
      )}
      {action === "budget.allocate" && (
        <Funding
          call={call}
          target={scope}
          targetExpected={expected}
          parentBranchId={branch.parentBranchId}
          onReceipt={onReceipt}
        />
      )}
      {action &&
        action !== "budget.allocate" &&
        (action !== "branch.configure" ||
          (((configureModel && !!allowedModel) || !!strategyId) &&
            !!strategyId === !!strategyDigest)) &&
        choices.some(([op, , enabled]) => op === action && enabled) &&
        operations.includes(action) && (
          <Action
            receiptInParent
            key={[
              scope.branchId,
              action,
              action === "branch.configure"
                ? [configureModel, allowedModel, strategyId, strategyDigest].join("/")
                : "",
            ].join("/")}
            op={action}
            call={call}
            scope={scope}
            expected={expected}
            preparedArgsOnly={action === "branch.configure"}
            locked={
              action === "branch.configure"
                ? {
                    targetBranchId: scope.branchId,
                    ...(configureModel && allowedModel ? { modelId: allowedModel } : {}),
                    ...(strategyId
                      ? { strategyRef: { id: strategyId, digest: strategyDigest } }
                      : {}),
                  }
                : undefined
            }
            onReceipt={onReceipt}
          />
        )}
    </section>
  );
}
