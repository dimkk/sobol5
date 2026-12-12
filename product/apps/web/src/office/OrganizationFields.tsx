import type { OwnerDirectory, SobolInput } from "@t3tools/contracts/sobol-office";
import { ChevronDownIcon } from "lucide-react";
import { useId, useState } from "react";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { useMediaQuery } from "../hooks/useMediaQuery";

export type OrganizationDraft = SobolInput<"organization.create">["args"];

export function usesPreset(
  definition: OrganizationDraft["advisorDefinitionRef"],
  setup: OwnerDirectory,
) {
  return (
    !!setup.advisorDefinitionRef &&
    definition.id === setup.advisorDefinitionRef.id &&
    definition.digest === setup.advisorDefinitionRef.digest
  );
}

export function OrganizationFields({
  setup,
  draft,
  change,
  policy,
  setPolicy,
}: {
  setup: OwnerDirectory;
  draft: OrganizationDraft;
  change: (draft: OrganizationDraft) => void;
  policy: string;
  setPolicy: (revision: string) => void;
}) {
  const panel = useId();
  const compact = useMediaQuery("max-md");
  const [technical, showTechnical] = useState(false);
  const [disclosure, expand] = useState<boolean | null>(null);
  const preset = setup.advisorDefinitionRef;
  const definition = draft.advisorDefinitionRef;
  const usingDefault = usesPreset(definition, setup);
  const currentPolicy = policy === String(setup.policyRevision);
  const changed = !usingDefault || !currentPolicy;
  const expanded = !preset || (disclosure ?? (!compact || changed));
  const updateDefinition = (part: Partial<typeof definition>) =>
    change({ ...draft, advisorDefinitionRef: { ...definition, ...part } });
  return (
    <fieldset className="so-organization-fields">
      <legend>Параметры</legend>
      <div>
        <label>
          Название
          <input
            className="w-full"
            required
            value={draft.name}
            onChange={(event) => change({ ...draft, name: event.target.value })}
          />
        </label>
      </div>
      <p className="text-sm">
        {usingDefault
          ? "Выбран советник из этой установки."
          : preset
            ? "Вы указали другое определение советника."
            : "В установке нет стандартного советника. Укажите идентификатор и контрольную сумму из одного определения."}{" "}
        {currentPolicy ? "Действует текущая политика." : "Вы указали другую ревизию политики."}
      </p>
      {preset && (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-controls={panel}
          aria-expanded={expanded}
          onClick={() => expand(!expanded)}
        >
          <ChevronDownIcon className={expanded ? "rotate-180" : ""} />
          Советник и политика
        </Button>
      )}
      <div id={panel} hidden={!expanded}>
        <fieldset>
          <legend>Определение советника</legend>
          <div>
            <label>
              Идентификатор
              <input
                className="w-full"
                value={definition.id}
                maxLength={192}
                required
                autoComplete="off"
                onInvalid={() => expand(true)}
                onChange={(event) => updateDefinition({ id: event.target.value })}
              />
            </label>
          </div>
          <div>
            <label>
              SHA-256
              <input
                className="w-full"
                value={definition.digest}
                spellCheck={false}
                autoComplete="off"
                required
                pattern="sha256:[a-f0-9]{64}"
                title="sha256: и 64 шестнадцатеричных знака"
                onInvalid={() => expand(true)}
                onChange={(event) => updateDefinition({ digest: event.target.value })}
              />
            </label>
          </div>
        </fieldset>
        <label>
          Ревизия политики
          <Input
            type="number"
            min={0}
            required
            value={policy}
            onInvalid={() => expand(true)}
            onChange={(event) => setPolicy(event.target.value)}
          />
        </label>
        {preset && changed && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              updateDefinition(preset);
              setPolicy(String(setup.policyRevision));
            }}
          >
            Вернуть настройки установки
          </Button>
        )}
      </div>
      <div hidden={!expanded}>
        <Button
          type="button"
          size="sm"
          variant="link"
          aria-controls={panel + "-state"}
          aria-expanded={technical}
          onClick={() => showTechnical(!technical)}
        >
          Технические сведения
        </Button>
        <p id={panel + "-state"} hidden={!technical} className="text-xs text-muted-foreground">
          Начальное состояние · {draft.initialState}
        </p>
      </div>
    </fieldset>
  );
}
