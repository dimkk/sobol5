import { useEffect, useState } from "react";
import type { EnvironmentId } from "@t3tools/contracts";
import type { OwnerDirectory } from "@t3tools/contracts/sobol-office";
import { ArrowRightIcon, Building2Icon } from "lucide-react";
import { WorkspacePageContainer } from "../components/WorkspacePageContainer";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Action } from "./Action";
import { validId, type Call, type Location, type Receipt } from "./model";
import { ownerDirectory } from "./native";

export function Entrance({
  environmentId,
  canOperate,
  call,
  open,
  organization,
}: {
  environmentId: EnvironmentId;
  canOperate: boolean;
  call: Call;
  open: (organization: string | undefined, location: Location) => void;
  organization: string | undefined;
}) {
  const [org, setOrg] = useState(organization ?? "");
  const [branch, setBranch] = useState("");
  const [policy, setPolicy] = useState<number | null>(null);
  const [created, setCreated] = useState<Receipt | null>(null);
  const [directory, show] = useState<OwnerDirectory | null>(null);
  const [failed, setFailed] = useState(false);
  const completed = created?.status === "succeeded" ? created.requestId : null;
  const [formKey, nextForm] = useState(0);
  useEffect(() => {
    if (!canOperate) return;
    let active = true;
    void ownerDirectory(environmentId).then(
      (data) => {
        if (active) {
          show(data);
          setFailed(false);
        }
      },
      () => {
        if (active) setFailed(true);
      },
    );
    return () => {
      active = false;
    };
  }, [environmentId, canOperate, completed]);
  const advisor = directory?.advisorDefinitionRef;
  return (
    <main className="sobol-office">
      <WorkspacePageContainer width="wide">
        <header>
          <div className="flex items-center gap-2">
            <Building2Icon aria-hidden className="size-5 text-muted-foreground" />
            <h1>Соболь Office</h1>
          </div>
        </header>
        <div className="grid items-start gap-8 lg:grid-cols-2">
          <section>
            <h2>Открыть организацию</h2>
            {canOperate && !directory && !failed && <p role="status">Загружаем организации…</p>}
            {failed && (
              <p role="status">Каталог недоступен. Можно открыть организацию по её реквизитам.</p>
            )}
            {canOperate &&
              !failed &&
              directory &&
              (directory.branches.length ? (
                <ul className="divide-y divide-border">
                  {directory.branches.map((item) => (
                    <li
                      key={item.branchId}
                      className="flex min-w-0 items-center justify-between gap-3 py-2"
                    >
                      <div className="min-w-0">
                        <p className="font-medium wrap-anywhere">{item.name}</p>
                        <details>
                          <summary>Реквизиты</summary>
                          <small>Ветвь {item.branchId}</small>
                        </details>
                      </div>
                      <Button
                        variant="outline"
                        aria-label={"Открыть " + item.name}
                        onClick={() => open(item.organizationId, { branch: item.branchId })}
                      >
                        Открыть <ArrowRightIcon />
                      </Button>
                    </li>
                  ))}
                </ul>
              ) : completed ? (
                <p role="status">Обновляем список организаций…</p>
              ) : (
                <p className="text-muted-foreground">
                  Организаций пока нет. Создайте первую, задайте цель и выделите бюджет на работу.
                </p>
              ))}
            <details open={!canOperate || !!organization || failed}>
              <summary>Открыть по реквизитам</summary>
              <form
                className="grid gap-3"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (validId(org) && validId(branch)) open(org, { branch });
                }}
              >
                <label>
                  Организация
                  <Input
                    value={org}
                    onChange={(e) => setOrg(e.target.value)}
                    required
                    maxLength={192}
                  />
                </label>
                <label>
                  Ветвь
                  <Input
                    value={branch}
                    onChange={(e) => setBranch(e.target.value)}
                    required
                    maxLength={192}
                  />
                </label>
                <Button type="submit" disabled={!validId(org) || !validId(branch)}>
                  Открыть
                </Button>
              </form>
            </details>
          </section>
          {canOperate && directory && (
            <section>
              <h2>Создать организацию</h2>
              {created?.status !== "succeeded" && (
                <p className="text-muted-foreground">
                  Новая организация появится на паузе, без бюджета и разрешений на внешние действия.
                </p>
              )}
              {advisor && created?.status !== "succeeded" && (
                <p className="mt-2">
                  Укажите название. Определение советника и текущая политика уже выбраны.
                </p>
              )}
              <Action
                key={formKey}
                op="organization.create"
                scope={null}
                expected={{ policyRevision: policy ?? directory.policyRevision }}
                call={call}
                defaults={
                  advisor
                    ? { advisorDefinitionRef: { id: advisor.id, digest: advisor.digest } }
                    : undefined
                }
                onReceipt={setCreated}
              />
              {created?.status !== "succeeded" && (
                <label>
                  Ревизия политики
                  <Input
                    type="number"
                    min="0"
                    value={policy ?? directory.policyRevision}
                    onChange={(e) => setPolicy(Number(e.target.value))}
                  />
                </label>
              )}
              {created?.status === "succeeded" && created.resultRef && (
                <Button
                  onClick={() => {
                    const scope = created.resultRef!.scope;
                    open(scope.organizationId, { branch: scope.branchId });
                  }}
                >
                  Открыть созданную организацию
                </Button>
              )}
              {completed && !failed && (
                <Button
                  variant="ghost"
                  onClick={() => {
                    setCreated(null);
                    setPolicy(null);
                    nextForm((v) => v + 1);
                  }}
                >
                  Создать ещё одну
                </Button>
              )}
            </section>
          )}
        </div>
      </WorkspacePageContainer>
    </main>
  );
}
