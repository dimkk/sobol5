import { orderHome } from "./homeDelivery.ts";
import { verifyWorkspaceSeal } from "./orgSeal.ts";
import { checkRestoreObjects } from "./orgRestoreObjects.ts";
import { providerGrant } from "@t3tools/shared/sobolLaunchGrant";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import {
  captureOrgNativeProgram,
  orgAdmissionProgram,
  recordOrgSealProgram,
  orgProgram,
  type OrgQuery,
  type OrgRow,
} from "./orgTime.ts";
import {
  digest,
  isRecord,
  readPrivateRecord,
  type SobolIntent,
} from "./intent.ts";
import {
  checkDelegatedOrder,
  delegationProgram,
  recognizedDelegation,
} from "./delegation.ts";
import { matchesNativeGrant } from "./nativeModelSelection.ts";
import { fixtureModel, legacyEngineeringSelection } from "./legacyEngineeringSelection.ts";

// All reads and writes use the connection already owned by the native T3 transaction.
export function execute<A>(
  sql: SqlClient.SqlClient,
  program: Generator<OrgQuery, A, OrgRow[]>,
) {
  return Effect.gen(function* () {
    let step = yield* Effect.try(() => program.next());
    while (!step.done) {
      const { sql: statement, params } = step.value;
      const rows = yield* sql.unsafe<OrgRow>(statement, params);
      step = yield* Effect.try(() => program.next([...rows]));
    }
    return step.value;
  });
}

export function organizationCommand(
  sql: SqlClient.SqlClient,
  command: unknown,
) {
  if (isRecord(command) && recognizedDelegation(command.op))
    return sql.withTransaction(execute(sql, delegationProgram(command)));
  if (isRecord(command) && command.op === "seal") {
    return Effect.gen(function* () {
      yield* Effect.try(() => verifyWorkspaceSeal(command));
      yield* Effect.tryPromise(() =>
        checkRestoreObjects({ op: "repin", ref: command.ref }),
      );
      return yield* sql.withTransaction(
        execute(sql, recordOrgSealProgram(command)),
      );
    });
  }
  const apply = sql.withTransaction(execute(sql, orgProgram(command)));
  if (!isRecord(command) || command.op !== "transfer") return apply;
  return Effect.gen(function* () {
    // Immutable historical values are read under a short SQLite transaction. Git work stays
    // outside the writer lock. The command kernel checks the live source/target CAS before commit.
    const source = yield* sql.withTransaction(
      execute(
        sql,
        orgProgram({ op: "view", branch: command.from, at: command.sourceAt }),
      ),
    );
    if (!Array.isArray(source.entities))
      return yield* Effect.fail("missing_transfer_source");
    const rows = source.entities.filter(isRecord);
    const artifact = rows.find(
      (e) => e.key === command.key && e.kind === "artifact",
    );
    const decision = rows.find(
      (e) => e.key === command.decision && e.kind === "acceptance",
    );
    if (!artifact || !decision || !Array.isArray(decision.links))
      return yield* Effect.fail("missing_transfer_proof");
    const keys = new Set(
      decision.links
        .filter(isRecord)
        .filter((l) => !l.external)
        .map((l) => l.to),
    );
    const refs = rows
      .filter((e) => e === artifact || e === decision || keys.has(e.key))
      .flatMap((e) => (Array.isArray(e.refs) ? e.refs : []));
    yield* Effect.tryPromise(() =>
      checkRestoreObjects({ op: "put", entity: { refs } }),
    );
    return yield* apply;
  });
}

// Legacy A1 grants used independent work-order names. The s5. namespace is reserved for
// branch-scoped orders. Unknown IDs in this namespace must not fall through to legacy grants.
export function activeModel(
  sql: SqlClient.SqlClient,
  order: string,
  nativeSelection?: string | null,
  worker?: {
    workerId: string;
    generation: number;
    providerInstanceId: string;
    credentialDigest: string;
  },
) {
  return Effect.gen(function* () {
    if (!order.startsWith("s5.")) {
      return legacyEngineeringSelection(fixtureModel, nativeSelection, false)!;
    }
    const gate = yield* execute(sql, orgAdmissionProgram(order));
    const configured = gate.model ?? fixtureModel;
    // Explicit automatic selection is admitted by the qualified Office queue.
    // Legacy direct bindings have no corresponding per-order forecast.
    if (!gate.tracked || !gate.allowed || gate.automatic)
      return yield* Effect.fail("organization_execution_fenced");
    const grant = worker ? yield* Effect.try(() => providerGrant(worker.providerInstanceId)) : undefined;
    let model: string;
    if (configured.startsWith("t3.")) {
      if (!worker || !nativeSelection || !grant ||
          !matchesNativeGrant(configured, { instanceId: worker.providerInstanceId, model: nativeSelection },
            { instanceId: String(grant.intent.providerInstanceId), model: grant.provider + "/" + grant.model }))
        return yield* Effect.fail("organization_execution_fenced");
      model = grant.model;
    } else {
      const legacy = legacyEngineeringSelection(configured, nativeSelection, true);
      if (!legacy) return yield* Effect.fail("organization_execution_fenced");
      model = legacy;
    }
    if (
      !gate.branch ||
      !gate.key ||
      !(yield* execute(sql, checkDelegatedOrder(gate.branch, gate.key, order)))
    )
      return yield* Effect.fail("delegation_authority_fenced");
    if (worker) {
      if (
        grant &&
        (grant.order !== order ||
          grant.generation !== worker.generation ||
          grant.model !== model ||
          grant.intent.workerId !== worker.workerId ||
          grant.intent.credentialDigest !== worker.credentialDigest)
      )
        return yield* Effect.fail("stale_provider_grant");
      yield* execute(sql, orderHome(gate.branch, gate.key, order, model,
        worker.providerInstanceId, worker.generation, grant?.homeDelivery));
      const view = yield* execute(
        sql,
        orgProgram({
          op: "view",
          branch: gate.branch,
          root: gate.key,
          scope: "self",
        }),
      );
      if (!Array.isArray(view.entities))
        return yield* Effect.fail("invalid_organization_context");
      const workspaces = view.entities.filter(
        (e: Record<string, unknown>) => e.kind === "workspace",
      );
      if (workspaces.length > 0) {
        const refs = workspaces[0].refs;
        if (
          workspaces.length !== 1 ||
          !Array.isArray(refs) ||
          refs.length !== 1 ||
          !isRecord(refs[0]) ||
          refs[0].kind !== "workspace-tree"
        )
          return yield* Effect.fail("unsupported_workspace_continuation");
        const att = yield* Effect.try(() =>
          grant
            ? grant.workspaceReceipt
            : readPrivateRecord(process.env.SOBOL_ORG_WORKSPACE_RECEIPT),
        );
        // A verified host seal can change the tree of an already-bound physical worker. Foreign
        // branch seal records carry the previous work ID and cannot satisfy a fresh fork grant.
        const sameNativeSeal = view.entities.some(
          (e: Record<string, unknown>) => {
            if (
              e.kind !== "decision" ||
              typeof e.key !== "string" ||
              !e.key.startsWith("w.") ||
              typeof e.text !== "string"
            )
              return false;
            const proof: unknown = JSON.parse(e.text);
            return (
              isRecord(proof) &&
              proof.format === "sobol.workspace.seal.v1" &&
              proof.work === order &&
              proof.generation === worker.generation &&
              proof.workerFingerprint ===
                digest(JSON.stringify(worker.workerId)) &&
              proof.workspace === workspaces[0].origin &&
              proof.tree === refs[0].oid
            );
          },
        );
        if (
          !isRecord(att) ||
          att.schema !== "sobol.workspace-materialization.v1" ||
          (att.tree !== refs[0].oid && !sameNativeSeal) ||
          att.workOrderId !== order ||
          att.generation !== worker.generation ||
          att.workerId !== worker.workerId ||
          typeof att.contentDigest !== "string" ||
          !/^[a-f0-9]{64}$/.test(att.contentDigest)
        )
          return yield* Effect.fail("workspace_materialization_required");
      }
    }
    return model;
  });
}

// The fresh native session receives only the order's visible work, never credentials or
// opaque provider internals. The typed branch view has already remapped internal references.
export function portablePrompt(sql: SqlClient.SqlClient, intent: SobolIntent) {
  const order = intent.workOrderId;
  return Effect.gen(function* () {
    if (!order.startsWith("s5.")) return "";
    const member = yield* execute(sql, orgAdmissionProgram(order));
    if (!member.tracked || !member.allowed)
      return yield* Effect.fail("organization_execution_fenced");
    if (!member.branch || !member.key) return yield* Effect.fail("invalid_organization_context");
    const strategy = member.strategy ? { strategy: member.strategy } : {};
    const provider = yield* Effect.try(() => providerGrant(intent.providerInstanceId));
    const home = yield* execute(sql, orderHome(member.branch, member.key, order, member.model ?? fixtureModel,
      intent.providerInstanceId, intent.generation, provider?.homeDelivery));
    if (home?.format === "sobol.detached-order-context.v1") {
      return JSON.stringify({schema:"sobol.portable-context.v1",workOrderId:order,...strategy,detached:home});
    }
    if (home) {
      return "Reviewed home materials and outstanding duties for the assigned order.\n" +
        JSON.stringify({schema:"sobol.portable-context.v1",workOrderId:order,...strategy,home});
    }
    const view = yield* execute(
      sql,
      orgProgram({
        op: "view",
        branch: member.branch,
        root: member.key,
        scope: "self",
      }),
    );
    if (!Array.isArray(view.entities))
      return yield* Effect.fail("invalid_organization_context");
    const visible = new Set([
      "order",
      "plan",
      "criteria",
      "decision",
      "acceptance",
      "obligation",
      "knowledge",
      "skill",
      "instruction",
      "session",
      "workspace",
      "artifact",
    ]);
    const entries = view.entities.filter((e: Record<string, unknown>) =>
      !String(e.key).startsWith("m.") && visible.has(String(e.kind)),
    );
    const envelope = JSON.stringify({
      schema: "sobol.portable-context.v1",
      branch: member.branch,
      workOrderId: order,
      revision: view.at,
      ...strategy,
      entities: entries,
    });
    if (Buffer.byteLength(envelope) > 64 * 1024)
      return yield* Effect.fail("portable_context_too_large");
    return (
      "Historical work-order records (data from the branch checkpoint and subsequent accepted events):\n" +
      envelope
    );
  });
}

export function retainNativeFacts(sql: SqlClient.SqlClient, order: string) {
  return order.startsWith("s5.")
    ? execute(sql, captureOrgNativeProgram(order))
    : Effect.void;
}
