// A parent can finalize its existing allocations only when each actual child
// has a current signed result. This command writes one ordinary graph decision.
import { createHash } from "node:crypto";
import type { DatabaseSync } from "node:sqlite";
import { isRecord } from "./intent.ts";
import { fact } from "./reviewProof.ts";
import { reconcileGrants } from "./grantSettlement.ts";
import {
  canonical,
  historicalOrgGraph,
  instanceId,
  acceptedBinding,
  type AcceptedOrgBinding,
  recordParentAgreement,
  runOrg,
  type OrgQuery,
  type OrgRow,
} from "./orgTime.ts";

type Program<T> = Generator<OrgQuery, T, OrgRow[]>;
const hash = (v: unknown) =>
  createHash("sha256").update(canonical(v)).digest("hex");
function requireAgreement<T>(v: T): asserts v {
  if (!v) throw Error("incomplete_or_stale_parent_agreement");
}

function* decision(
  c: Record<string, unknown>,
  cutoff: number,
): Program<Record<string, unknown>> {
  const { branch, order, expected, decisions } = c;
  requireAgreement(
    typeof branch === "string" &&
      typeof order === "string" &&
      typeof expected === "number" &&
      isRecord(decisions),
  );
  const g = yield* historicalOrgGraph(branch, expected);
  const parent = g.nodes.get(order);
  requireAgreement(parent?.kind === "order");
  const parentId = instanceId(g.namespace, order);
  const allocations = yield* reconcileGrants(g, parentId);
  const root = allocations.find((r) => r.work_order === parentId);
  const kids = allocations.filter((r) => r.parent_order === parentId);
  requireAgreement(
    root && kids.length > 0 && kids.length === Object.keys(decisions).length,
  );
  const details = [],
    links = [],
    refs = new Map<string, { kind: string; oid: string }>();
  for (const key of Object.keys(decisions).sort()) {
    const child = g.nodes.get(key),
      childId = instanceId(g.namespace, key);
    const alloc = kids.find((r) => r.work_order === childId);
    const selected: unknown = decisions[key];
    requireAgreement(
      child?.kind === "order" && alloc && typeof selected === "string",
    );
    const [outcome]: OrgRow[] = yield {
      sql: `SELECT sequence,payload_json,metadata_json FROM orchestration_events WHERE aggregate_kind='sobol'
        AND event_type='sobol.review.recorded' AND correlation_id=? AND sequence<=? ORDER BY sequence DESC LIMIT 1`,
      params: [childId, cutoff],
    };
    requireAgreement(outcome);
    const { cmd, proof }: ReturnType<typeof fact> = fact(
      JSON.parse(String(outcome.payload_json)).record,
    );
    requireAgreement(
      cmd.branch === branch &&
        cmd.order === key &&
        cmd.key === selected &&
        proof.workOrderId === childId &&
        proof.decision === "accepted" &&
        JSON.parse(String(outcome.metadata_json)).principal === proof.principal,
    );
    const input = child.refs.filter((r) => r.kind === "input");
    const [latestPlan]: OrgRow[] = yield {
      sql: `SELECT v.revision,v.digest FROM sobol_plan_versions v
      JOIN orchestration_command_receipts r ON r.command_id=v.native_command_id
      WHERE v.work_order_id=? AND v.generation=? AND r.result_sequence<=? ORDER BY v.revision DESC LIMIT 1`,
      params: [childId, cmd.generation, cutoff],
    };
    requireAgreement(
      input.length === 1 &&
        input[0]?.oid === cmd.inputOid &&
        latestPlan?.revision === cmd.expectedPlanRevision &&
        latestPlan.digest === proof.plan,
    );
    const verified: AcceptedOrgBinding = yield* acceptedBinding(
      g,
      cmd.result,
      selected,
    );
    requireAgreement(
      verified.proof.mode === "verified" &&
        verified.proof.verifiedReceipt === proof.proof &&
        verified.criteria.key === cmd.criteria &&
        verified.item.refs.some(
          (r) => r.kind === "artifact" && r.oid === cmd.artifactOid,
        ) &&
        verified.criteria.refs.some(
          (r) => r.kind === "criteria" && r.oid === cmd.criteriaOid,
        ),
    );
    function nearest(key: string) {
      let n = g.nodes.get(key);
      while (n && n.kind !== "order")
        n = n.parent === null ? undefined : g.nodes.get(n.parent);
      return n?.key;
    }
    requireAgreement(
      nearest(cmd.result) === key &&
        nearest(cmd.criteria) === key &&
        nearest(selected) === key,
    );
    for (const [kind, oid] of [
      ["artifact", cmd.artifactOid],
      ["criteria", cmd.criteriaOid],
      ["evidence", cmd.receiptOid],
      ["input", cmd.inputOid],
    ] as const)
      refs.set(kind + ":" + oid, { kind, oid });
    links.push({ rel: "requires-accepted", to: selected });
    details.push({
      order: key,
      workOrderId: childId,
      decision: selected,
      result: cmd.result,
      sequence: outcome.sequence,
      receipt: proof.proof,
      principal: proof.principal,
      units: alloc.units,
      charged: Number(alloc.units) - Number(alloc.returned),
      returned: alloc.returned,
    });
  }
  return {
    key: "d." + hash(["parent-agreement", parentId]).slice(0, 38),
    kind: "decision",
    state: "agreed",
    parent: order,
    links,
    refs: [...refs.values()],
    text: canonical({
      format: "sobol.parent-agreement.v1",
      cutoff,
      command: c,
      children: details,
      units: root.units,
      returned: root.returned,
      charged: Number(root.units) - Number(root.returned),
    }),
  };
}

export function* agree(
  c: Record<string, unknown>,
): Program<Record<string, unknown>> {
  const [row] = yield {
    sql: "SELECT MAX(sequence) AS sequence FROM orchestration_events",
    params: [],
  };
  requireAgreement(row && Number.isSafeInteger(row.sequence));
  const agreed = yield* decision(c, Number(row.sequence));
  return yield* recordParentAgreement(
    String(c.branch),
    Number(c.expected),
    agreed,
  );
}

export function verifyAgreements(db: DatabaseSync) {
  const table = (name: string) =>
    !!db.prepare("SELECT 1 FROM sqlite_schema WHERE name=?").get(name);
  const registry = table("sobol_delegation_receipts");
  if (!table("sobol_org_events")) {
    requireAgreement(
      !registry ||
        !db
          .prepare(
            "SELECT 1 FROM sobol_delegation_receipts WHERE json_type(reply,'$.agreement') IS NOT NULL LIMIT 1",
          )
          .get(),
    );
    return;
  }
  const rows = db
    .prepare(
      `SELECT e.branch,e.rev,e.subject,e.value,v.body FROM sobol_org_events e JOIN sobol_org_versions v
      ON e.kind='put' AND e.value=v.digest WHERE e.subject GLOB 'd.*' AND json_extract(v.body,'$.state')='agreed'`,
    )
    .all();
  if (!registry) {
    requireAgreement(rows.length === 0);
    return;
  }
  const seen = new Set<string>();
  for (const row of rows) {
    const stored = JSON.parse(String(row.body)),
      body = JSON.parse(stored.text);
    const c = body.command;
    requireAgreement(
      c.op === "delegation.agree" &&
        c.branch === row.branch &&
        c.expected === Number(row.rev) - 1 &&
        typeof c.request === "string",
    );
    const expected = runOrg(db, null, decision(c, body.cutoff));
    const graph = runOrg(db, null, historicalOrgGraph(c.branch, c.expected));
    requireAgreement(
      canonical({
        ...expected,
        origin: instanceId(graph.namespace, String(expected.key)),
      }) === row.body,
    );
    const receipt = db
      .prepare(
        "SELECT digest,reply FROM sobol_delegation_receipts WHERE request=?",
      )
      .get(c.request);
    requireAgreement(receipt?.digest === hash(c));
    const reply = JSON.parse(String(receipt.reply));
    requireAgreement(
      hash(stored) === row.value &&
        reply.agreementDigest === row.value &&
        reply.agreement === row.subject &&
        reply.at === row.rev &&
        reply.order === c.order &&
        reply.branch === c.branch,
    );
    seen.add(c.request);
  }
  const receipts = db
    .prepare(
      "SELECT request FROM sobol_delegation_receipts WHERE json_type(reply,'$.agreement') IS NOT NULL",
    )
    .all();
  requireAgreement(
    receipts.length === seen.size &&
      receipts.every((r) => seen.has(String(r.request))),
  );
}
