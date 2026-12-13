import { useEffect, useState } from "react";
import type { EnvironmentId } from "@t3tools/contracts";
import type { OwnerOverview } from "@t3tools/contracts/sobol-office";
import type { Scope } from "./model";
import { deadlineLabel } from "./ownerActions";
import { ownerOverview } from "./native";

export type Brief = NonNullable<OwnerOverview["briefs"]>[number];

export function GoalBrief({ brief }: { brief: Brief }) {
  return (
    <dl className="whitespace-pre-wrap wrap-anywhere">
      <dt>Какой результат нужен</dt>
      <dd>{brief.description || "Не указано"}</dd>
      {brief.deadlineMs !== undefined && (
        <>
          <dt>Срок цели</dt>
          <dd>{deadlineLabel(brief.deadlineMs)}</dd>
        </>
      )}
      {!brief.criteria.length && (
        <>
          <dt>Критерии приёмки</dt>
          <dd>Нет данных</dd>
        </>
      )}
      {brief.criteria.map((criterion, index) => (
        <div key={index}>
          <dt>Критерий приёмки {brief.criteria.length > 1 ? index + 1 : ""}</dt>
          <dd>{criterion.description}</dd>
          <dt>Как проверить результат</dt>
          <dd>{criterion.verification}</dd>
        </div>
      ))}
    </dl>
  );
}

// A paged list can stay on an earlier cut. Only attach text read from the same branch and cut.
export function LiveGoalBrief({
  environmentId,
  scope,
  commitSeq,
  workOrderId,
}: {
  environmentId: EnvironmentId;
  scope: Scope;
  commitSeq: number;
  workOrderId: string;
}) {
  const [overview, setOverview] = useState<OwnerOverview | null>();
  useEffect(() => {
    let current = true;
    void ownerOverview(environmentId, scope).then(
      (response) => {
        if (current)
          setOverview(
            response.branchId === scope.branchId && response.commitSeq === commitSeq
              ? response
              : null,
          );
      },
      () => {
        if (current) setOverview(null);
      },
    );
    return () => {
      current = false;
    };
  }, [scope, environmentId, commitSeq]);
  if (overview === undefined) return <p role="status">Загружаем условия поручения…</p>;
  const brief = overview?.briefs?.find((item) => item.workOrderId === workOrderId);
  return brief ? <GoalBrief brief={brief} /> : <p>Текст поручения на этом срезе недоступен.</p>;
}
