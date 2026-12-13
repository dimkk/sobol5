import "../index.css";
import "./office.css";
import { expect, it, vi } from "vite-plus/test";
import {
  parseSobolOutput,
  type SobolOperation,
  type SobolInput,
} from "@t3tools/contracts/sobol-office";
import { render } from "../../test/render";
import { AcceptedTransfer, ComparisonDetails, comparisonNames, changeLabels } from "./Compare";
import { EntityTable } from "./EntityTable";
import { useState } from "react";
import { ReceiptView } from "./Action";
import type { Receipt, Scope } from "./model";

// These values use the frozen signed-review, artifact and event wire shapes.
const input = {
  coverage: {
    stateCoverage: "complete",
    nativeCoverage: "partial",
    history: {
      available: true,
      firstCommitSeq: 1,
      lastCommitSeq: 100,
      timeMapping: "partial",
      ordinalOnlyThroughCommitSeq: 40,
    },
    gaps: [
      {
        layer: "timestamps",
        reason: "Legacy events had no source timestamps.",
        sinceCommitSeq: 1,
        untilCommitSeq: 40,
      },
    ],
  },
  readPoint: {
    branchId: "branch-main",
    commitSeq: 100,
    branchRevision: 20,
  },
  order: {
    id: "order-demo",
    originId: "origin-order",
    title: "Проверить результат",
    assigneeId: "matryoshka-guardian",
    parentWorkOrderId: null,
    status: "blocked",
    priority: "normal",
    criteriaRef: {
      id: "criteria-demo",
      digest: "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      revision: 2,
    },
    planRef: null,
    resultRefs: [
      {
        id: "artifact-demo",
        digest: "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      },
    ],
    acceptanceState: "independently_accepted",
  },
  artifact: {
    id: "artifact-demo",
    digest: "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    name: "result.json",
    mediaType: "application/json",
    sizeBytes: 512,
    producerWorkOrderId: "order-demo",
    createdAt: "2026-11-30T11:00:00Z",
    acceptanceIds: ["acceptance-demo"],
    availability: "available",
    linkRef: "evidence-gateway-ref",
  },
  decision: {
    id: "acceptance-demo",
    reviewWorkOrderId: "review-demo",
    producerWorkOrderId: "order-demo",
    artifactRef: {
      id: "artifact-demo",
      digest: "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    },
    criteriaRef: {
      id: "criteria-demo",
      digest: "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      revision: 2,
    },
    evidenceRef: {
      id: "evidence-demo",
      digest: "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    },
    decision: "accepted",
    mode: "independent",
    reviewerIdentityRef: "principal-reviewer",
    independence: "verified",
    recordedAt: "2026-11-30T11:00:00Z",
    validForReadPoint: true,
  },
  event: {
    id: "event-95",
    commitSeq: 95,
    branchId: "branch-main",
    branchRevision: 20,
    transactionId: "00000000-0000-4000-8000-000000000095",
    transactionIndex: 0,
    transactionCount: 1,
    type: "native.observed",
    subjectId: "matryoshka-guardian",
    recordedAt: null,
    sourceOccurredAt: null,
    causationRequestId: null,
    observation: "legacy_import",
    changedRefs: [],
    payloadRef: null,
    audit: {
      actorRef: null,
      channel: "legacy_unknown",
      causationRequestId: null,
      operation: null,
      expected: null,
      actual: null,
      recordedAt: null,
    },
  },
  receipt: {
    schemaVersion: "sobol.office-mcp.v1",
    operationId: "00000000-0000-4000-8000-000000000002",
    requestId: "00000000-0000-4000-8000-000000000032",
    intentDigest: "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    status: "succeeded",
    commitSeq: 101,
    branchRevision: 21,
    resultRef: {
      kind: "publication",
      id: "scope-demo",
      scope: {
        organizationId: "org-demo",
        branchId: "branch-main",
        rootId: null,
        extent: "subtree",
      },
      commitSeq: 101,
      branchRevision: 21,
      digest: null,
    },
    error: null,
    nextAction: null,
    audit: {
      actorRef: "principal-owner",
      channel: "office",
      causationRequestId: "00000000-0000-4000-8000-000000000032",
      operation: "result.transfer",
      expected: {
        branchRevision: 20,
        policyRevision: 2,
        activationGeneration: 0,
      },
      actual: {
        branchRevision: 20,
        policyRevision: 2,
        activationGeneration: 0,
      },
      recordedAt: "2026-11-30T11:00:00Z",
    },
    phase: null,
  },
} as const;
const contractScope: Scope = {
  organizationId: "org-demo",
  branchId: "branch-main",
  rootId: null,
  extent: "subtree",
};
const targetScope = { ...contractScope, branchId: "branch-alt" };
const source = {
  scope: contractScope,
  readPoint: { mode: "at" as const, branchId: "branch-main", commitSeq: 100 },
};
const version = input.order.resultRefs[0];
const decisionDigest = "sha256:" + "c".repeat(64);
const expected = { branchRevision: 5, activationGeneration: 0, policyRevision: 1 };

for (const valid of [true, false])
  it(
    "resolves the frozen receipt without retyping its SHA and " +
      (valid ? "commits only after confirmation" : "refuses a stale verdict"),
    async () => {
      const receipt = vi.fn(),
        commands = vi.fn();
      const call = async <Op extends SobolOperation>(op: Op, request: SobolInput<Op>) => {
        if (op === "result.transfer") {
          commands(request);
          const write = request as SobolInput<"result.transfer">;
          return parseSobolOutput(op, {
            ...input.receipt,
            requestId: write.requestId,
            resultRef: { ...input.receipt.resultRef, scope: targetScope },
            audit: {
              ...input.receipt.audit,
              causationRequestId: write.requestId,
              expected: write.expected,
              actual: write.expected,
            },
          });
        }
        expect("scope" in request && request.scope).toEqual(contractScope);
        expect("readPoint" in request && request.readPoint).toEqual(source.readPoint);
        const base = { coverage: input.coverage, readPoint: input.readPoint };
        if (op === "artifact.get")
          return parseSobolOutput(op, { ...base, data: { artifact: input.artifact } });
        if (op === "events.read") {
          const ref = {
            id: input.decision.id,
            kind: "acceptance",
            scope: contractScope,
            commitSeq: 95,
            branchRevision: 20,
            digest: decisionDigest,
          };
          return parseSobolOutput(op, {
            ...base,
            data: {
              events: [
                {
                  ...input.event,
                  type: "acceptance.recorded",
                  subjectId: input.decision.id,
                  observation: "domain",
                  changedRefs: [ref],
                },
              ],
              headCommitSeq: 100,
              deliveredThroughCommitSeq: 100,
            },
            page: { nextCursor: null, hasMore: false, returned: 1 },
          });
        }
        if (op === "acceptance.get")
          return parseSobolOutput(op, {
            ...base,
            data: { decision: { ...input.decision, validForReadPoint: valid } },
          });
        throw Error("Unexpected operation " + op);
      };
      function TransferPanel() {
        const [saved, save] = useState<Receipt | null>(null);
        return (
          <>
            <AcceptedTransfer
              call={call}
              scope={targetScope}
              source={source}
              route={{ from: "Исходная", to: "Новая" }}
              order={{ ...input.order, resultRefs: [...input.order.resultRefs] }}
              artifact={version}
              expected={expected}
              onReceipt={(r) => {
                receipt(r);
                save(r);
              }}
            />
            {saved && <ReceiptView receipt={saved} />}
          </>
        );
      }
      await using ui = await render(<TransferPanel />);
      const decisions = ui.getByRole("combobox", { name: "Решение из журнала источника" });
      await expect.element(decisions).toHaveValue(input.decision.id);
      const selected = decisions.element() as HTMLSelectElement;
      expect(selected.selectedOptions[0]?.label).toBe("Решение на срезе 95 · …tance-demo");
      expect(ui.container.innerText).not.toContain(decisionDigest);
      await ui.getByText("Реквизиты решения").click();
      await expect
        .element(ui.getByRole("textbox", { name: "Отпечаток решения" }))
        .toHaveValue(decisionDigest);
      if (valid) {
        await ui
          .getByRole("textbox", { name: "Отпечаток решения" })
          .fill("sha256:" + "d".repeat(64));
        await ui.getByRole("button", { name: "Проверить решение" }).click();
        await expect
          .element(ui.getByRole("alert"))
          .toHaveTextContent(
            "Отпечаток отличается от записи в журнале. Выберите решение повторно.",
          );
        expect(commands).not.toHaveBeenCalled();
        await ui.getByRole("textbox", { name: "Отпечаток решения" }).fill(decisionDigest);
      }
      await ui.getByText("Реквизиты решения").click();
      await ui.getByRole("button", { name: "Проверить решение" }).click();
      if (!valid) {
        await expect
          .element(ui.getByRole("alert"))
          .toHaveTextContent(
            "Решение не подтверждает независимую приёмку выбранной версии результата и критериев.",
          );
        expect(commands).not.toHaveBeenCalled();
        return;
      }
      await expect.element(ui.getByText(/Независимая приёмка подтверждена/)).toBeVisible();
      expect(ui.container.innerText).not.toContain(input.decision.reviewerIdentityRef);
      await ui.getByText("Реквизиты приёмки").click();
      expect(ui.container.innerText).toContain(input.decision.reviewerIdentityRef);
      expect(ui.container.innerText).toContain(decisionDigest);
      await ui.getByText("Реквизиты приёмки").click();
      await ui.getByRole("button", { name: "Проверить команду" }).click();
      const confirm = ui.container.querySelector<HTMLElement>("section.so-confirm")!;
      expect(confirm.innerText).toContain(input.order.title);
      expect(confirm.innerText).toContain(input.artifact.name);
      expect(confirm.innerText).toContain("Из «Исходная» (срез 100) в «Новая»");
      expect(confirm.innerText).not.toContain("sha256:");
      await ui.getByText("Параметры", { exact: true }).click();
      expect(JSON.parse(confirm.querySelector("pre")!.innerText)).toEqual({
        source,
        artifactRef: version,
        criteriaRef: input.order.criteriaRef,
        acceptanceRef: { id: input.decision.id, digest: decisionDigest },
        targetParentId: null,
      });
      expect(commands).not.toHaveBeenCalled();
      await ui.getByRole("button", { name: "Подтвердить" }).click();
      await expect.poll(() => commands.mock.calls.length).toBe(1);
      expect(commands).toHaveBeenCalledWith({
        requestId: expect.any(String),
        scope: targetScope,
        expected,
        args: {
          source,
          artifactRef: version,
          criteriaRef: input.order.criteriaRef,
          acceptanceRef: { id: input.decision.id, digest: decisionDigest },
          targetParentId: null,
        },
      });
      await expect.poll(() => receipt.mock.calls.length).toBe(1);
      const status = ui.getByRole("status", { name: "Квитанция", exact: true });
      await expect.element(status).toBeVisible();
      expect(ui.container.querySelectorAll("section.so-receipt")).toHaveLength(1);
      const fields = status.element().querySelector("dl")!.innerText;
      expect(fields).toContain(input.receipt.operationId);
      expect(fields).toContain(input.receipt.intentDigest);
      await expect.element(ui.getByRole("button", { name: "Подтвердить" })).not.toBeInTheDocument();
    },
  );

it("reads the entire pinned source and excludes earlier rejected versions from the transfer picker", async () => {
  const { acceptedOrders, acceptedFiles } = await import("./transferRead");
  const original = { id: "old-result", digest: "sha256:" + "b".repeat(64) };
  const work = { ...input.order, resultRefs: [original, version] };
  const cursors: unknown[] = [];
  const call = async <Op extends SobolOperation>(op: Op, request: SobolInput<Op>) => {
    const base = { coverage: input.coverage, readPoint: input.readPoint };
    expect("readPoint" in request && request.readPoint).toEqual(source.readPoint);
    if (op === "workOrders.list") {
      const page = (request as SobolInput<"workOrders.list">).page;
      expect(page?.limit).toBe(200);
      cursors.push(page?.cursor);
      const next = !page?.cursor;
      return parseSobolOutput(op, {
        ...base,
        data: { items: next ? [{ ...work, acceptanceState: "rejected" }] : [work] },
        page: { returned: 1, hasMore: next, nextCursor: next ? "sealed" : null },
      });
    }
    if (op === "artifact.get") {
      const ref = (request as SobolInput<"artifact.get">).args.artifactRef;
      return parseSobolOutput(op, {
        ...base,
        data: {
          artifact: {
            ...input.artifact,
            ...ref,
            acceptanceIds: [ref.id === original.id ? "old-decision" : input.decision.id],
          },
        },
      });
    }
    if (op === "acceptance.get") {
      const id = (request as SobolInput<"acceptance.get">).args.acceptanceId;
      return parseSobolOutput(op, {
        ...base,
        data: {
          decision:
            id === "old-decision"
              ? { ...input.decision, id, decision: "rejected", artifactRef: original }
              : input.decision,
        },
      });
    }
    throw Error("Unexpected operation " + op);
  };
  const orders = await acceptedOrders(call, source);
  expect(cursors).toEqual([null, "sealed"]);
  expect(orders).toEqual([work]);
  expect(await acceptedFiles(call, source, orders[0]!, () => true)).toEqual([
    { ref: version, name: input.artifact.name },
  ]);
});

it("distinguishes criteria using the exact visible parent and falls back to a compact reference", async () => {
  const base = {
    originId: "origin",
    role: null,
    title: "Acceptance criteria",
    modelId: null,
    executionState: "paused" as const,
    runtimeId: null,
    nativeSessionId: null,
    stateEvidenceRef: null,
    activeWorkOrderId: null,
  };
  const order = {
    ...base,
    id: "order-one",
    parentId: null,
    kind: "order" as const,
    title: "Номер журнала",
  };
  const first = {
    ...base,
    id: "criterion-0123456789",
    parentId: order.id,
    kind: "criteria" as const,
  };
  const other = { ...first, id: "criterion-1234567890", parentId: "order-elsewhere" };
  const selected = vi.fn();
  await using view = await render(
    <EntityTable
      tableRows={[order, first, other]}
      level={1}
      setSelected={selected}
      selected={undefined}
    />,
  );
  const cells = Array.from(view.container.querySelectorAll("tbody td:first-child"));
  expect(cells.map((cell) => cell.querySelector("small")?.textContent)).toEqual([
    order.id,
    first.id,
    other.id,
  ]);
  expect(cells.map((cell) => cell.querySelector("button")?.textContent)).toEqual([
    order.title,
    first.title,
    other.title,
  ]);
  await view.getByRole("button", { name: /Критерии · Номер журнала/ }).click();
  expect(selected).toHaveBeenLastCalledWith(first.id);
  await view.getByRole("button", { name: /Критерии · …1234567890/ }).click();
  expect(selected).toHaveBeenLastCalledWith(other.id);
});

it("keeps a manual review usable when the event journal is not available", async () => {
  const receive = vi.fn();
  const call = async <Op extends SobolOperation>(op: Op, request: SobolInput<Op>) => {
    expect("scope" in request && request.scope).toEqual(contractScope);
    expect("readPoint" in request && request.readPoint).toEqual(source.readPoint);
    const base = { coverage: input.coverage, readPoint: input.readPoint };
    if (op === "artifact.get")
      return parseSobolOutput(op, { ...base, data: { artifact: input.artifact } });
    if (op === "events.read") throw Error("Журнал недоступен.");
    if (op === "acceptance.get")
      return parseSobolOutput(op, { ...base, data: { decision: input.decision } });
    throw Error("Unexpected operation " + op);
  };
  await using ui = await render(
    <AcceptedTransfer
      call={call}
      scope={targetScope}
      source={source}
      order={{ ...input.order, resultRefs: [...input.order.resultRefs] }}
      artifact={version}
      expected={expected}
      onReceipt={receive}
    />,
  );
  await expect.element(ui.getByText("Журнал недоступен.")).toBeVisible();
  const check = ui.getByRole("button", { name: "Проверить решение" });
  await expect.element(check).toBeDisabled();
  await ui.getByRole("textbox", { name: "Идентификатор решения" }).fill(input.decision.id);
  await ui.getByRole("textbox", { name: "Отпечаток решения" }).fill(decisionDigest);
  await check.click();
  await expect.element(ui.getByText(/Отпечаток введён вручную/)).toBeVisible();
  await expect.element(ui.getByRole("button", { name: "Проверить команду" })).toBeVisible();
  expect(receive).not.toHaveBeenCalled();
});

it("separates unavailable prices from zero and retains exact comparison evidence", async () => {
  const zero = {
    spent: null,
    reserved: null,
    tokens: 0,
    elapsedMs: 0,
    coverage: "partial" as const,
    measuredThroughCommitSeq: 9,
  };
  const local = {
    ...zero,
    spent: { currency: "XTS", minorUnits: 594 },
    reserved: { currency: "XTS", minorUnits: 0 },
    tokens: 483,
    elapsedMs: 19,
    measuredThroughCommitSeq: 11,
  };
  const context = {
    workloadRef: version,
    criteriaRef: null,
    modelRef: null,
    runtimeRef: null,
    strategyRef: null,
    coverage: "partial" as const,
  };
  const opposite = {
    ...zero,
    tokens: null,
    elapsedMs: null,
    coverage: "unavailable" as const,
    measuredThroughCommitSeq: 0,
  };
  const data = {
    commonAncestorReadPoint: { branchId: "home", commitSeq: 9, branchRevision: 1 },
    commonAncestorMetrics: zero,
    leftIncrementalMetrics: local,
    rightIncrementalMetrics: opposite,
    leftContext: context,
    rightContext: context,
    comparability: {
      status: "unknown" as const,
      reasons: [
        {
          dimension: "workload" as const,
          relation: "equal" as const,
          detail: "Workloads match.",
          evidenceRefs: [version],
        },
        {
          dimension: "criteria" as const,
          relation: "unknown" as const,
          detail: "No evidence.",
          evidenceRefs: [],
        },
      ],
    },
  };
  await using ui = await render(<ComparisonDetails data={data} />);
  await ui.getByText("Сопоставимость ресурсов и контекста").click();
  const visible = ui.container.innerText;
  expect(visible).toContain("Приращение показывает, что изменилось после общего среза 9.");
  expect(visible).toContain("Частичные данные · по срез 9 включительно");
  expect(visible).toContain("Состав работы · Совпадает");
  expect(visible).toContain("Критерии приёмки · Нет данных");
  expect(visible).toContain("Для вывода недостаточно данных");
  expect(visible).not.toContain("по срез 0");
  for (const word of [
    "elapsedMs",
    "partial",
    "reserved",
    "measuredThroughCommitSeq",
    "Workloads match.",
    version.digest,
  ])
    expect(visible).not.toContain(word);
  const values = Array.from(ui.container.querySelectorAll("details > div > div > dl"), (el) =>
    Array.from(el.querySelectorAll("dd"), (cell) => cell.innerText),
  );
  expect(values).toEqual([
    ["Нет данных", "Нет данных", "0", "0 мс"],
    ["594 мин. ед. XTS", "0 мин. ед. XTS", "483", "19 мс"],
    ["Нет данных", "Нет данных", "Нет данных", "Нет данных"],
  ]);
  await ui.getByText("Исходные показатели и реквизиты сравнения").click();
  for (const word of [
    "elapsedMs",
    "partial",
    "reserved",
    "measuredThroughCommitSeq",
    "Workloads match.",
    version.digest,
  ])
    expect(ui.container.innerText).toContain(word);
});

it("explains same visible status without attributing an unproven cause or guessing a parent", () => {
  const home = {
    id: "home",
    originId: "a",
    parentId: null,
    kind: "organization" as const,
    title: "Редакция",
    role: null,
    executionState: "paused" as const,
    modelId: null,
    runtimeId: null,
    stateEvidenceRef: null,
    nativeSessionId: null,
    activeWorkOrderId: null,
  };
  const account = {
    ...home,
    originId: "b",
    parentId: "home",
    kind: "budget" as const,
    id: "wallet",
    title: "budget",
  };
  const pair = comparisonNames([home, account]);
  const missing = comparisonNames([account]);
  expect(pair.get("wallet")?.name).toBe("Бюджет · Редакция");
  expect(missing.get("wallet")?.name).toBe("Бюджет · wallet");
  const row = {
    change: "changed" as const,
    dimensions: ["state", "results"],
    originId: "b",
    leftId: "wallet",
    rightId: "wallet",
  };
  expect(changeLabels(row, pair, pair)).toBe(
    "Результаты. Статус выполнения совпадает. Отличаются внутреннее состояние или условия запуска.",
  );
  const changed = comparisonNames([{ ...account, executionState: "running" }]);
  expect(changeLabels(row, pair, changed)).toBe("Состояние · Результаты");
  expect(changeLabels(row, pair, new Map())).toBe("Состояние · Результаты");
  for (const status of ["unknown", "unavailable"] as const) {
    const hidden = comparisonNames([{ ...account, executionState: status }]);
    expect(changeLabels(row, hidden, hidden)).toBe("Состояние · Результаты");
  }
  expect(changeLabels({ ...row, dimensions: ["cost"] }, pair, pair)).toBe("Расходы");
});

it("keeps the state heading together on desktop and compact tables", async () => {
  const entity = {
    id: "long",
    originId: "a",
    parentId: null,
    kind: "order" as const,
    title: "Длинное название задания ".repeat(20),
    role: null,
    executionState: "paused" as const,
    modelId: null,
    runtimeId: null,
    stateEvidenceRef: null,
    nativeSessionId: null,
    activeWorkOrderId: null,
  };
  await using ui = await render(
    <div className="sobol-office" style={{ width: 720 }}>
      <EntityTable tableRows={[entity]} level={1} selected={undefined} setSelected={() => {}} />
    </div>,
  );
  const heading = ui.getByRole("columnheader", { name: "Состояние" }).element();
  const range = document.createRange();
  range.selectNodeContents(heading);
  for (const width of ["720px", "1440px", "390px"]) {
    ui.container.querySelector<HTMLElement>(".sobol-office")!.style.width = width;
    expect(getComputedStyle(heading).whiteSpace).toBe("nowrap");
    expect(range.getClientRects()).toHaveLength(1);
  }
});
