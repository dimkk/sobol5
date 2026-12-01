// Destination verifier for portable signed results. A local receipt on an isolated
// branch restores only result-transfer authority; no execution or funds are granted.
import { installedVerifierKeys } from "./reviewVerifierKeys.ts";
import { verifyManagedReattestation } from "./officeImportedReview.ts";
// The native audit runs synchronously against the installed public trust file.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { readFileSync } from "node:fs";
import type { DatabaseSync } from "node:sqlite";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import { isRecord } from "./intent.ts";
import { canonicalPlan } from "./planFormat.ts";
import {
  canonical as graphCanonical,
  historicalOrgGraph,
  instanceId,
  parseInstanceId,
  portableDecisionScope,
  runOrg,
  type OrgQuery,
  type OrgRow,
} from "./orgTime.ts";
import { execute } from "./orgRuntime.ts";
import { publishNative } from "./officeNativeHistory.ts";
import { pinReview, prepareReview, readReviewBlob } from "./reviewGit.ts";
import {
  canonical as signedCanonical,
  fact,
  shaBytes,
  type ReviewFact,
} from "./reviewProof.ts";

const prefix = "sobol.reattest:";
const kind = "sobol.portable-review-reattest.v1";
const hash = /^[a-f0-9]{64}$/;
function check<T>(x: T): asserts x {
  if (!x) throw new Error("invalid_portable_review_authority");
}
const uid = (v: unknown) => shaBytes(graphCanonical(v));
type Program<T> = Generator<OrgQuery, T, OrgRow[]>;
async function prepare(raw: unknown, dir?: string, trust?: string) {
  check(
    isRecord(raw) &&
      raw.op === "review.reattest" &&
      typeof raw.checkpoint === "string" &&
      hash.test(raw.checkpoint),
  );
  const { op: _op, checkpoint, sourceReceiptOid, ...rest } = raw;
  const verified = await prepareReview(
    { ...rest, op: "review.submit" },
    dir,
    trust,
  );
  const { cmd, proof } = fact(verified);
  check(proof.decision === "accepted" && dir);
  await pinReview(dir, cmd, proof.proof);
  if (sourceReceiptOid === undefined) return { checkpoint, record: verified };
  check(typeof sourceReceiptOid==="string" && /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(sourceReceiptOid) && sourceReceiptOid!==cmd.receiptOid);
  const bytes=await readReviewBlob(dir,sourceReceiptOid,65536);
  const sourceReceipt:unknown=JSON.parse(bytes.toString());
  check(bytes.equals(Buffer.from(signedCanonical(sourceReceipt))));
  return { checkpoint, record: verified, sourceReceiptOid, sourceReceipt };
}
export type ReattestationEnvelope = { checkpoint: string; record: ReviewFact; sourceReceiptOid?:string;sourceReceipt?:unknown };
type Envelope=ReattestationEnvelope;

function* subject(
  envelope: Envelope,
): Program<{ version: string; text: string; reply: Record<string, unknown> }> {
  const { cmd, proof } = fact(envelope.record);
  check(hash.test(envelope.checkpoint) && proof.decision === "accepted");
  const graph = yield* historicalOrgGraph(cmd.branch, cmd.expected);
  check(graph.imported?.checkpoint === envelope.checkpoint);
  const [base] = yield {
    sql: "SELECT body FROM sobol_org_imports WHERE digest=?",
    params: [envelope.checkpoint],
  };
  check(typeof base?.body === "string");
  const snapshot: unknown = JSON.parse(base.body);
  check(
    isRecord(snapshot) &&
      snapshot.format === "sobol.org.snapshot.v1" &&
      (snapshot.nativeCoverage === "observed" || (envelope.sourceReceiptOid!==undefined && snapshot.nativeCoverage === "unavailable")) &&
      snapshot.digest === envelope.checkpoint &&
      typeof snapshot.sourceId === "string" &&
      Array.isArray(snapshot.entities),
  );
  const { digest: _digest, ...raw } = snapshot;
  check(uid(raw) === envelope.checkpoint);
  if(envelope.sourceReceiptOid!==undefined){
    const {decision}=yield* verifyManagedReattestation(graph,snapshot,envelope);
    const version=uid(decision);
    return {version,text:decision.text!,reply:{format:kind,branch:cmd.branch,namespace:graph.namespace,at:cmd.expected,
      key:cmd.key,digest:version,checkpoint:envelope.checkpoint,principal:proof.principal,proof:proof.proof,result:"verified"}};
  }
  // A re-export changes the checkpoint owner. The original signed run, decision and
  // native plan retain the namespace in which the verifier actually saw the work.
  const signingOrder = parseInstanceId(proof.workOrderId);
  check(signingOrder?.key === cmd.order);
  const signingNamespace = signingOrder.namespace;
  const decision = graph.nodes.get(cmd.key),
    order = graph.nodes.get(cmd.order),
    item = graph.nodes.get(cmd.result),
    criterion = graph.nodes.get(cmd.criteria);
  check(
    decision?.kind === "acceptance" &&
      decision.state === "verified-accepted" &&
      decision.text &&
      item?.kind === "artifact" &&
      criterion?.kind === "criteria" &&
      order?.kind === "order" &&
      typeof order.origin === "string" && parseInstanceId(order.origin)?.key === cmd.order,
  );
  const exported = new Map(
    snapshot.entities.map((e) => {
      check(isRecord(e) && typeof e.key === "string");
      return [e.key, e] as const;
    }),
  );
  const original = exported.get(cmd.key);
  check(
    original &&
      original.origin === instanceId(signingNamespace, cmd.key) &&
      uid(original) === uid(decision),
  );
  for (const [e, ref, oid] of [
    [order, "input", cmd.inputOid],
    [item, "artifact", cmd.artifactOid],
    [criterion, "criteria", cmd.criteriaOid],
  ] as const) {
    const src = exported.get(e.key);
    check(src && uid(src) === uid(e));
    const refs = e.refs.filter((x) => x.kind === ref);
    check(refs.length === 1 && refs[0]?.oid === oid);
    let owner: typeof e | undefined = e;
    while (owner && owner.kind !== "order")
      owner = owner.parent === null ? undefined : graph.nodes.get(owner.parent);
    check(owner?.key === cmd.order);
  }
  const planKey =
    "n." +
    uid([
      signingNamespace,
      cmd.order,
      "native-plan",
      [cmd.generation, cmd.expectedPlanRevision],
    ]).slice(0, 38);
  const plan = exported.get(planKey);
  check(
    plan &&
      plan.kind === "plan" &&
      plan.parent === cmd.order &&
      plan.origin === instanceId(signingNamespace, planKey) &&
      plan.state === "committed" &&
      typeof plan.text === "string",
  );
  const descriptor: unknown = JSON.parse(plan.text);
  check(
    isRecord(descriptor) &&
      // Older plan observations predate immutable order origins. They can establish
    // the original placement directly or through a signed founding order.
    (descriptor.orderOrigin === undefined
      ? snapshot.sourceId === signingNamespace || order.origin === proof.workOrderId
      : descriptor.orderOrigin === order.origin) &&
    descriptor.revision === cmd.expectedPlanRevision &&
      descriptor.sha256 === proof.plan &&
      shaBytes(canonicalPlan(descriptor.plan)) === proof.plan,
  );
  const evidence = { kind: "evidence", oid: cmd.receiptOid };
  const binding = {
    format: "sobol.org.acceptance.v1",
    mode: "verified",
    result: item.origin,
    artifactVersion: uid(item),
    artifactRefs: item.refs,
    criteria: criterion.origin,
    criteriaVersion: uid(criterion),
    criteriaRefs: criterion.refs,
    evidence,
    verifiedReceipt: proof.proof,
  };
  check(
    decision.text === graphCanonical(binding) &&
      graphCanonical(decision.refs) === graphCanonical([evidence]) &&
      decision.parent === item.parent &&
      graphCanonical(decision.links) ===
        graphCanonical([
          { rel: "result", to: item.key },
          { rel: "criteria", to: criterion.key },
        ]),
  );
  const version = uid(decision);
  const reply = {
    format: kind,
    branch: cmd.branch,
    namespace: graph.namespace,
    at: cmd.expected,
    key: cmd.key,
    digest: version,
    checkpoint: envelope.checkpoint,
    principal: proof.principal,
    proof: proof.proof,
    result: "verified",
  };
  return { version, text: decision.text, reply };
}
function* publishedReview(branch:string,request:string,stamp:string):Program<number>{
  const [cut]=yield {
    sql:`SELECT seq FROM sobol_control_commits WHERE branch=? AND principal='native-writer'
      AND request=? AND digest=? AND operation='native.observe'`,
    params:[branch,request,"sha256:"+stamp],
  };
  check(cut && Number.isSafeInteger(cut.seq) && Number(cut.seq)>0);
  return Number(cut.seq);
}
function* attest(envelope: Envelope): Program<Record<string, unknown>> {
  const { cmd } = fact(envelope.record);
  const request = prefix + shaBytes(cmd.request);
  const stamp = uid(envelope);
  const [prior] = yield {
    sql: "SELECT digest,reply FROM sobol_org_receipts WHERE request=?",
    params: [request],
  };
  const s = yield* subject(envelope);
  const payload = signedCanonical({ ...s.reply, envelope });
  if (prior) {
    check(prior.digest === stamp && prior.reply === payload);
    return envelope.sourceReceiptOid ? {...s.reply,commitSeq:yield* publishedReview(cmd.branch,request,stamp)} : s.reply;
  }
  const current = yield* historicalOrgGraph(cmd.branch);
  check(current.at === cmd.expected);
  if(envelope.sourceReceiptOid)yield* publishNative(cmd.branch);
  const [known] = yield {
    sql: "SELECT body FROM sobol_org_approvals WHERE digest=?",
    params: [s.version],
  };
  if (known) check(known.body === s.text);
  else
    yield {
      sql: "INSERT INTO sobol_org_approvals(digest,body) VALUES (?,?)",
      params: [s.version, s.text],
    };
  yield {
    sql: "INSERT INTO sobol_org_receipts(request,digest,reply) VALUES(?,?,?)",
    params: [request, stamp, payload],
  };
  if(envelope.sourceReceiptOid){
    yield* publishNative(cmd.branch,{request,digest:"sha256:"+stamp});
    return {...s.reply,commitSeq:yield* publishedReview(cmd.branch,request,stamp)};
  }
  return s.reply;
}
export function submitReattestation(
  sql: SqlClient.SqlClient,
  raw: unknown,
  dir = process.env.SOBOL_ORG_GIT_DIR,
  trust = process.env.SOBOL_VERIFIER_PUBLIC_KEY,
) {
  return Effect.tryPromise(() => prepare(raw, dir, trust)).pipe(
    Effect.flatMap((e) => sql.withTransaction(execute(sql, attest(e)))),
  );
}

export function verifyPortableReviews(
  db: DatabaseSync,
  seals: Set<string>,
  trusted?: ReadonlySet<string>,
) {
  if (
    !db
      .prepare("SELECT name FROM sqlite_schema WHERE name='sobol_org_receipts'")
      .get()
  )
    return;
  const rows = db
    .prepare(
      "SELECT request,digest,reply FROM sobol_org_receipts WHERE request GLOB 'sobol.reattest:*'",
    )
    .all();
  const grants = new Set<string>();
  if (rows.length && !trusted) {
    const path = process.env.SOBOL_VERIFIER_PUBLIC_KEY;
    check(path);
    trusted = new Set(installedVerifierKeys(readFileSync(path)).map(spki=>shaBytes(Buffer.from(spki,"base64"))));
  }
  for (const row of rows) {
    const stored: unknown = JSON.parse(String(row.reply));
    check(
      isRecord(stored) &&
        isRecord(stored.envelope) &&
        typeof stored.envelope.checkpoint === "string",
    );
    const envelope = stored.envelope as Envelope;
    const { cmd, proof } = fact(envelope.record);
    check(
      trusted?.has(proof.principal.slice("verifier:".length)) &&
        row.digest === uid(envelope) &&
        row.request === prefix + shaBytes(cmd.request),
    );
    const s = runOrg(db, null, subject(envelope)) as {
      version: string;
      text: string;
      reply: Record<string, unknown>;
    };
    check(row.reply === signedCanonical({ ...s.reply, envelope }));
    if(envelope.sourceReceiptOid)runOrg(db,null,publishedReview(cmd.branch,String(row.request),String(row.digest)));
    const seal = db
      .prepare("SELECT body FROM sobol_org_approvals WHERE digest=?")
      .get(s.version);
    check(seal?.body === s.text);
    grants.add(uid([s.reply.namespace, envelope.checkpoint, s.version]));
    seals.add(s.version);
  }
  const transfers = db
    .prepare(
      "SELECT reply FROM sobol_org_receipts WHERE json_extract(reply,'$.decisionMode')='verified' AND json_type(reply,'$.from') IS NOT NULL",
    )
    .all();
  for (const r of transfers) {
    const result: unknown = JSON.parse(String(r.reply));
    check(
      isRecord(result) &&
        typeof result.from === "string" &&
        Number.isSafeInteger(result.sourceAt) &&
        typeof result.decisionDigest === "string",
    );
    const g = runOrg(
      db,
      null,
      historicalOrgGraph(result.from, Number(result.sourceAt)),
    );
    const imported = portableDecisionScope(g, result.decisionDigest);
    if (imported !== null)
      check(grants.has(uid([g.namespace, imported, result.decisionDigest])));
  }
}
