import type { DatabaseSync } from "node:sqlite";
import { canonical, historicalOrgGraph, instanceId, runOrg } from "./orgTime.ts";
import { isRecord } from "./intent.ts";
import { type command, type signed, shaBytes } from "./reviewProof.ts";

const entityHash = (body: unknown) => shaBytes(canonical(body));

/** Match the signed native outcome to the exact graph mutation that committed with it. */
export function verifyReviewGraph(
  db: DatabaseSync,
  cmd: ReturnType<typeof command>,
  proof: ReturnType<typeof signed>,
): string | undefined {
  const fail = (): never => {
    throw new Error("review_graph_closure_mismatch");
  };
  const graph = runOrg(db, {}, historicalOrgGraph(cmd.branch, cmd.expected));
  const order = graph.nodes.get(cmd.order);
  const product = graph.nodes.get(cmd.result);
  const criteria = graph.nodes.get(cmd.criteria);
  if (!order || !product || !criteria) return fail();
  function matches(
    entity: NonNullable<typeof order>,
    kind: string,
    reference: string,
    oid: string,
  ) {
    const refs = entity.refs.filter((ref) => ref.kind === reference);
    let owner: typeof order | undefined = entity;
    while (owner && owner.kind !== "order")
      owner = owner.parent === null ? undefined : graph.nodes.get(owner.parent);
    return (
      entity.kind === kind && owner?.key === cmd.order && refs.length === 1 && refs[0]?.oid === oid
    );
  }
  if (
    graph.nodes.has(cmd.key) ||
    instanceId(graph.namespace, cmd.order) !== proof.workOrderId ||
    !matches(order, "order", "input", cmd.inputOid) ||
    !matches(product, "artifact", "artifact", cmd.artifactOid) ||
    !matches(criteria, "criteria", "criteria", cmd.criteriaOid)
  )
    return fail();

  const accepted = proof.decision === "accepted";
  const evidence = { kind: "evidence", oid: cmd.receiptOid };
  const binding = {
    format: "sobol.org.acceptance.v1",
    mode: "verified",
    result: product.origin,
    artifactVersion: entityHash(product),
    artifactRefs: product.refs,
    criteria: criteria.origin,
    criteriaVersion: entityHash(criteria),
    criteriaRefs: criteria.refs,
    evidence,
    verifiedReceipt: proof.proof,
  };
  const id = instanceId(graph.namespace, cmd.key);
  const entity = {
    key: cmd.key,
    origin: id,
    kind: accepted ? "acceptance" : "decision",
    parent: accepted ? product.parent : cmd.order,
    links: [
      { rel: "result", to: cmd.result },
      { rel: "criteria", to: cmd.criteria },
    ],
    refs: [evidence],
    state: accepted ? "verified-accepted" : proof.decision,
    text: accepted ? canonical(binding) : "sha256:" + proof.proof,
  };
  const version = entityHash(entity);
  const row = db
    .prepare(
      `SELECT e.subject,e.kind,e.value,v.body FROM sobol_org_events e
    LEFT JOIN sobol_org_versions v ON v.digest=e.value WHERE e.branch=? AND e.rev=?`,
    )
    .get(cmd.branch, cmd.expected + 1);
  if (
    !row ||
    row.subject !== cmd.key ||
    row.kind !== "put" ||
    row.value !== version ||
    row.body !== canonical(entity)
  )
    return fail();

  const graphCommand = { branch: cmd.branch, expected: cmd.expected, request: cmd.request };
  const { origin: _origin, ...put } = entity;
  const commandHash = accepted
    ? entityHash([
        {
          ...graphCommand,
          op: "accept",
          key: cmd.key,
          result: cmd.result,
          criteria: cmd.criteria,
          evidence,
        },
        "verified",
        proof.proof,
      ])
    : entityHash({ ...graphCommand, op: "put", entity: put });
  const ack = {
    branch: cmd.branch,
    at: cmd.expected + 1,
    key: cmd.key,
    id,
    digest: version,
    ...(accepted ? { decisionMode: "verified" } : {}),
  };
  const receipt = db
    .prepare("SELECT digest,reply FROM sobol_org_receipts WHERE request=?")
    .get(cmd.request);
  if (receipt?.digest !== commandHash || receipt.reply !== canonical(ack)) return fail();
  if (!accepted) return;
  const seal = db.prepare("SELECT body FROM sobol_org_approvals WHERE digest=?").get(version);
  if (seal?.body !== canonical(binding)) return fail();
  return version;
}

/** Owner decisions and imported portable history do not grant local verifier authority. */
export function verifyVerifiedSealSet(db: DatabaseSync, expected: ReadonlySet<string>) {
  if (!db.prepare("SELECT 1 FROM sqlite_schema WHERE name='sobol_org_approvals'").get()) {
    if (expected.size) throw new Error("missing_verified_review_schema");
    return;
  }
  for (const row of db.prepare("SELECT digest,body FROM sobol_org_approvals").iterate()) {
    const body: unknown = JSON.parse(String(row.body));
    if (
      !isRecord(body) ||
      body.format !== "sobol.org.acceptance.v1" ||
      (body.mode !== "owner" && body.mode !== "verified")
    )
      throw new Error("invalid_organization_approval");
    if (body.mode === "verified" && !expected.has(String(row.digest)))
      throw new Error("orphan_verified_review_seal");
  }
  for (const row of db
    .prepare(
      `SELECT digest FROM sobol_org_versions
    WHERE json_extract(body,'$.kind')='acceptance' AND json_extract(body,'$.state')='verified-accepted'`,
    )
    .iterate()) {
    if (!expected.has(String(row.digest))) throw new Error("orphan_verified_review_version");
  }
}
