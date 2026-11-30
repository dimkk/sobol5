import { exerciseCompletionReceiver } from "./completionBridgeChecks.ts";
import { portableReviewChecks, shipReview } from "./reviewReattestChecks.ts";
import { checkPartialReviewRestores } from "./reviewRestoreChecks.ts";
import assert from "node:assert/strict";
import { execFile, execFileSync } from "node:child_process";
import { generateKeyPairSync, randomUUID, sign } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:http";
import { promisify } from "node:util";
import * as NodeHttpServer from "@effect/platform-node/NodeHttpServer";
import * as Layer from "effect/Layer";
import * as SqlClient from "effect/sql/SqlClient";
import { HttpRouter } from "effect/http";
import { layer as admissionHttp } from "./http.ts";
import { test } from "node:test";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import * as Effect from "effect/Effect";
import migration127 from "../persistence/Migrations/127_SobolReview.ts";
import { admit, bindProfile } from "./admission.ts";
import { intent, setup, turn, token } from "./admissionTestFixture.ts";
import { organizationCommand } from "./orgRuntime.ts";
import { orgSchema } from "./orgSchema.ts";
import { handlePlan } from "./plan.ts";
import { canonicalPlan } from "./planFormat.ts";
import { submitReview } from "./review.ts";
import { canonical, shaBytes } from "./reviewProof.ts";
import { verifyFile } from "./verifyHistory.ts";

test("signed repair survives a new plan context; verified version can be accepted exactly once and transferred", async (t) => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-review-"));
  const git = join(dir, "objects.git"),
    db = join(dir, "state.sqlite"),
    trust = join(dir, "public.pem");
  const keys = generateKeyPairSync("ed25519");
  writeFileSync(trust, keys.publicKey.export({ type: "spki", format: "pem" }));
  execFileSync("git", ["init", "-q", "--bare", git]);
  const putBlob = (text: string) =>
    execFileSync("git", ["--git-dir", git, "hash-object", "-w", "--stdin"], { input: text })
      .toString()
      .trim();
  const source = "original frozen artifact",
    repaired = "repaired frozen artifact",
    criteria = "immutable criteria",
    input = "owner brief";
  const inputOid = putBlob(input),
    criteriaOid = putBlob(criteria),
    beforeOid = putBlob(source),
    afterOid = putBlob(repaired);
  const oldCompletionProfile = process.env.SOBOL_COMPLETION_PROFILE;
  process.env.SOBOL_COMPLETION_PROFILE="1";
  const oldCompletionTrust = process.env.SOBOL_VERIFIER_PUBLIC_KEY;
  process.env.SOBOL_VERIFIER_PUBLIC_KEY = trust;
  const oldGit = process.env.SOBOL_ORG_GIT_DIR;
  process.env.SOBOL_ORG_GIT_DIR = git;
  const oldProfile = process.env.SOBOL_PLAN_PROFILE;
  process.env.SOBOL_PLAN_PROFILE = "1";
  try {
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* setup;
        for (const q of orgSchema) yield* sql.unsafe(q);
        yield* migration127;
        const org = (c: unknown) => organizationCommand(sql, c);
        yield* org({ op: "init", branch: "founder" });
        yield* org({
          op: "put",
          branch: "founder",
          request: "founding-order",
          expected: 0,
          entity: { kind: "order", key: "w", refs: [{ kind: "input", oid: inputOid }] },
        });
        const foundingPoint = yield* org({
          op: "checkpoint", branch: "founder", request: "founding-checkpoint",
        });
        yield* org({
          op: "fork", branch: "base", request: "original-review-branch",
          checkpoint: foundingPoint.checkpoint,
        });
        yield* org({ op: "init", branch: "out" });
        const put = (
          expected: number,
          key: string,
          kind: string,
          parent: string | null,
          ref: string,
          oid: string,
        ) =>
          org({
            op: "put",
            branch: "base",
            expected,
            request: "put" + expected,
            entity: { key, kind, parent, refs: [{ kind: ref, oid }] },
          });
        const first = yield* put(0, "w", "order", null, "input", inputOid);
        const order = String(first.id);
        yield* put(1, "criterion", "criteria", "w", "criteria", criteriaOid);
        yield* put(2, "product", "artifact", "w", "artifact", beforeOid);
        const nativeScope = { workOrderId: order, generation: 1 };
        yield* sql`UPDATE orchestration_v2_projection_runs SET payload_json=json_set(payload_json,'$.modelSelection.model','sobol-fixture/inert')`;
        yield* sql`UPDATE orchestration_v2_projection_provider_threads SET payload_json=json_set(payload_json,'$.nativeThreadRef.nativeId','ses_review_bridge')`;
        yield* sql.withTransaction(
          bindProfile(
            sql,
            {
              ...intent,
              workOrderId: order,
              criteriaDigest: shaBytes(criteria),
              artifactDigest: shaBytes(source),
              planEnabled: true, completionEnabled: true,
            },
            { ...turn, sessionID: "ses_review_bridge", model: "sobol-fixture/inert" },
            1,
          ),
        );
        const steps = {
          steps: [{ text: "Repair real defect", verify: "Repeat the frozen criterion" }],
        };
        const plan = shaBytes(canonicalPlan(steps));
        const handle = (data: Record<string, unknown>) =>
          sql.withTransaction(handlePlan(sql, nativeScope, data));
        yield* handle({ kind: "plan.capture", contextKey: "first" });
        yield* handle({
          kind: "plan.record",
          contextKey: "first",
          invocationId: "make",
          expectedRevision: 0,
          plan: steps,
          digest: plan,
        });
        const make = (
          expected: number,
          decision: string,
          artifact: string,
          oid: string,
          request: string,
          key: string,
        ) => {
          const body = {
            format: "sobol.verdict.v1",
            decision,
            binding: {
              workOrderId: order,
              generation: 1,
              input: shaBytes(input),
              criteria: shaBytes(criteria),
              plan,
              artifact: shaBytes(artifact),
            },
            evidence: [
              {
                criterion: "one-click",
                status: decision === "accepted" ? "pass" : "repair",
                observed: decision === "accepted" ? "one count" : "two counts",
              },
            ],
          };
          const receipt = {
            body,
            signature: sign(null, Buffer.from(canonical(body)), keys.privateKey).toString("base64"),
          };
          return {
            cmd: {
              op: "review.submit",
              branch: "base",
              order: "w",
              result: "product",
              criteria: "criterion",
              generation: 1,
              expectedPlanRevision: 1,
              key,
              expected,
              request,
              artifactOid: oid,
              criteriaOid,
              inputOid,
              receiptOid: putBlob(canonical(receipt)),
            },
            receipt,
          };
        };
        const at = () => org({ op: "view", branch: "base" }).pipe(Effect.map((r) => Number(r.at)));
        yield* put(
          yield* at(),
          "child-order",
          "order",
          "w",
          "input",
          putBlob("different child brief"),
        );
        yield* put(yield* at(), "child-product", "artifact", "child-order", "artifact", beforeOid);
        yield* put(
          yield* at(),
          "child-criteria",
          "criteria",
          "child-order",
          "criteria",
          criteriaOid,
        );
        const reject = make(yield* at(), "repair", source, beforeOid, "observe", "failure");
        const send = (cmd: unknown) => submitReview(sql, cmd, git, trust);
        const stop = (stopMessageId:string, extra:Record<string,unknown>={}) =>
          admit(sql, "Bearer "+token, {kind:"completion.claim",workOrderId:order,generation:1,
            sessionID:"ses_review_bridge",stopMessageId,turnPrompt:"msg_t3_turn_ses_review_bridge:attempt",...extra});
        const disposition = (reply:unknown)=> (reply as {disposition:string;reason:string;repair?:{receiptRef:string;observed:string}});
        assert.equal(disposition(yield* stop("msg_early")).reason,"no-signed-review");
        yield* exerciseCompletionReceiver(sql, dir, "no-review", order, token);
        for (const decision of ["repair", "accepted"]) {
          const nested = make(
            yield* at(),
            decision,
            source,
            beforeOid,
            "nested-" + decision,
            "bad-" + decision,
          );
          for (const replacement of [{ result: "child-product" }, { criteria: "child-criteria" }])
            assert.ok(yield* Effect.isFailure(send({ ...nested.cmd, ...replacement })));
        }
        const a = yield* send(reject.cmd);
        assert.equal(a.decision, "repair");
        yield* exerciseCompletionReceiver(sql, dir, "repair", order, token, { receiptRef: a.receiptRef, artifactRef: "sha256:" + shaBytes(source) });
        for (const scope of [{generation:2},{sessionID:"ses_stale"},{workOrderId:"s5.unknown"},
                             {turnPrompt:"msg_t3_turn_ses_review_bridge:foreign"}]) {
          assert.ok(yield* Effect.isFailure(stop("msg_1",scope)));
        }
        delete process.env.SOBOL_VERIFIER_PUBLIC_KEY;
        assert.equal(disposition(yield* stop("msg_missing_trust")).reason,"verifier-unavailable");
        process.env.SOBOL_VERIFIER_PUBLIC_KEY=trust;
        let budgetChecked=false;
        yield* Effect.isFailure(sql.withTransaction(Effect.gen(function*(){
          for(let i=0;i<intent.maxModelAttempts;i++){
            const req={kind:"model.reserve",workOrderId:order,generation:1,sessionID:"ses_review_bridge",
              attemptID:randomUUID(),logicalID:randomUUID(),bodyDigest:"b".repeat(64),requestKind:"primary",
              url:intent.fixtureUrl,model:"inert",turnPrompt:"msg_t3_turn_ses_review_bridge:attempt"};
            assert.equal((yield* admit(sql,"Bearer "+token,req)).allowed,true);
            assert.equal(disposition(yield* stop("msg_pending")).reason,"unsettled-attempt");
            assert.equal((yield* admit(sql,"Bearer "+token,{...req,kind:"model.settle",inputTokens:2,outputTokens:1})).allowed,true);
          }
          assert.equal(disposition(yield* stop("msg_budget")).reason,"budget-exhausted");
          budgetChecked=true;
          return yield* Effect.fail("rollback isolated budget control");
        })));
        assert.equal(budgetChecked,true);
        let stalePlanChecked=false;
        yield* Effect.isFailure(sql.withTransaction(Effect.gen(function*(){
          const newPlan={steps:[{text:"Changed plan",verify:"Compare the amended contract"}]};
          yield* handle({kind:"plan.capture", contextKey:"next-plan"});
          const newAck=yield* handle({kind:"plan.record",contextKey:"next-plan",expectedRevision:1,invocationId:"new-plan",
            digest:shaBytes(canonicalPlan(newPlan)),plan:newPlan});
          assert.equal(newAck.allowed,true);
          assert.equal(disposition(yield* stop("msg_stale_plan")).reason,"stale-plan-or-criteria");
          stalePlanChecked=true;
          return yield* Effect.fail("rollback isolated plan control");
        })));
        assert.equal(stalePlanChecked,true);
        const firstClaim = yield* stop("msg_1");
        assert.equal(disposition(firstClaim).disposition,"repair");
        assert.equal(disposition(firstClaim).repair?.receiptRef,a.receiptRef);
        assert.deepEqual(yield* stop("msg_1"),firstClaim);
        assert.equal(disposition(yield* stop("msg_2")).reason,"already-claimed");
        assert.equal((yield* sql`SELECT 1 FROM orchestration_command_receipts WHERE command_type='sobol.completion.claim'`).length,1);
        assert.ok(
          yield* Effect.isFailure(
            sql`DELETE FROM orchestration_command_receipts WHERE command_type='sobol.review.submit'`,
          ),
        );
        assert.deepEqual(yield* send(reject.cmd), a);
        const cap = yield* handle({ kind: "plan.capture", contextKey: "new-after-compaction" });
        assert.equal("lastReview" in cap && cap.lastReview?.decision, "repair");
        assert.match("lastReview" in cap ? String(cap.lastReview?.observed) : "", /two counts/);
        if (process.env.SOBOL_TEST_REVIEW_OPENCODE) {
          const tcp = createServer();
          yield* Layer.build(
            HttpRouter.serve(
              admissionHttp.pipe(Layer.provide(Layer.succeed(SqlClient.SqlClient, sql))),
              { disableLogger: true, disableListenLog: true },
            ).pipe(Layer.provide(NodeHttpServer.layer(() => tcp, { host: "127.0.0.1", port: 0 }))),
          );
          const address = tcp.address();
          assert.ok(address && typeof address === "object");
          const result = yield* Effect.tryPromise(() =>
            promisify(execFile)(
              "bun",
              [
                "test",
                "test/session-compaction.test.ts",
                "-t",
                "restores a signed native repair observation after real manual compaction",
              ],
              {
                cwd: join(process.env.SOBOL_TEST_REVIEW_OPENCODE!, "packages", "core"),
                timeout: 90000,
                env: {
                  ...process.env,
                  SOBOL_PLAN_PROFILE: "1",
                  SOBOL_TEST_REVIEW_COMPACTION: "1",
                  SOBOL_TEST_REVIEW_REF: a.receiptRef,
                  SOBOL_WORK_ORDER_ID: order,
                  SOBOL_WORKER_TOKEN: token,
                  SOBOL_GENERATION: "1",
                  SOBOL_T3_ADMIT_URL: "http://127.0.0.1:" + address.port + "/api/sobol/v1/admit",
                },
              },
            ),
          );
          assert.match(result.stderr, /1 pass/);
        }
        yield* put(yield* at(), "product", "artifact", "w", "artifact", afterOid);
        assert.equal(disposition(yield* stop("msg_1")).reason,"stale-review-subject");
        const accept = make(yield* at(), "accepted", repaired, afterOid, "decide", "approved");
        assert.ok(yield* Effect.isFailure(send({ ...accept.cmd, criteriaOid: inputOid })));
        const forged = { ...accept.receipt, body: { ...accept.receipt.body, decision: "blocked" } };
        assert.ok(
          yield* Effect.isFailure(send({ ...accept.cmd, receiptOid: putBlob(canonical(forged)) })),
        );
        assert.ok(yield* Effect.isFailure(send({ ...accept.cmd, expectedPlanRevision: 2 })));
        const stale = make(yield* at(), "accepted", source, beforeOid, "stale", "stale");
        assert.ok(yield* Effect.isFailure(send(stale.cmd)));
        assert.equal((yield* send(accept.cmd)).decision, "accepted");
        assert.equal(disposition(yield* stop("msg_accepted")).disposition,"accepted");
        yield* exerciseCompletionReceiver(sql, dir, "accepted", order, token);
        assert.deepEqual(yield* send(reject.cmd), a); // Lost ACK after a later accepted revision.
        assert.ok(yield* Effect.isFailure(send({ ...accept.cmd, request: reject.cmd.request })));
        assert.ok(
          yield* Effect.isFailure(
            send({
              ...accept.cmd,
              key: "duplicate-decision",
              request: "replay-other-id",
              expected: yield* at(),
            }),
          ),
        );
        // This direct-fixture import bypasses live generic asset admission. Keep the
        // separate child input while testing GC on the four *signed result* objects.
        const childInput=putBlob("different child brief");
        execFileSync("git",["--git-dir",git,"update-ref","refs/fixture/child-input",childInput]);
        execFileSync("git", ["--git-dir", git, "gc", "--prune=now"]);
        for (const oid of [
          beforeOid,
          afterOid,
          inputOid,
          criteriaOid,
          reject.cmd.receiptOid,
          accept.cmd.receiptOid,
        ])
          execFileSync("git", ["--git-dir", git, "cat-file", "-e", oid]);
        const checkpoint=yield* org({op:"checkpoint",branch:"base",request:"portable-signed-proof"});
        const snap=yield* org({op:"export",checkpoint:checkpoint.checkpoint});
        const exportDir=process.env.SOBOL_REVIEW_EXPORT_DIR, portableTool=process.env.SOBOL_REVIEW_PORTABLE_TOOL;
        // The accepted order originated in founder, was graded in base, and travels
        // through two more native branches before the independent host receives it.
        let relayPoint = checkpoint;
        for (const branch of ["relay", "relay-again"]) {
          yield* org({ op: "fork", branch, checkpoint: relayPoint.checkpoint, request: "fork-" + branch });
          relayPoint = yield* org({ op: "checkpoint", branch, request: "checkpoint-" + branch });
        }
        const relayed = yield* org({ op: "export", checkpoint: relayPoint.checkpoint });
        assert.notEqual(snap.sourceId, relayed.sourceId);
        if (exportDir && portableTool) shipReview(exportDir, portableTool, git, trust, relayed, accept.cmd);
        yield* Effect.promise(() =>
          portableReviewChecks(mkdtempSync(join(dir, "nested-receiver-")), git, trust, relayed, accept.cmd,
            new Set([shaBytes(keys.publicKey.export({ type: "spki", format: "der" }))])),
        );
        yield* Effect.promise(()=>portableReviewChecks(dir,git,trust,snap,accept.cmd,
          new Set([shaBytes(keys.publicKey.export({type:"spki",format:"der"}))])));
        const x = yield* org({
          op: "transfer",
          branch: "out",
          request: "copy",
          expected: 0,
          from: "base",
          sourceAt: yield* at(),
          key: "product",
          decision: "approved",
        });
        assert.equal(x.decisionMode, "verified");
        // An explicit owner decision has no signed native review. Historical acceptance
        // remains valid after the source artifact changes in a later organization revision.
        yield* org({op:"accept", branch:"base", request:"owner-review", expected:yield* at(),
          key:"owner-decision", result:"product", criteria:"criterion", evidence:{kind:"evidence",oid:afterOid}});
        yield* put(yield* at(), "product", "artifact", "w", "artifact", beforeOid);
        const latest = yield* handle({ kind: "plan.capture", contextKey: "again" });
        assert.equal("lastReview" in latest && latest.lastReview?.decision, "accepted");
        assert.equal(
          (yield* sql`SELECT * FROM orchestration_events WHERE event_type='sobol.review.recorded'`)
            .length,
          2,
        );
      }).pipe(Effect.scoped, Effect.provide(NodeSqlite.layer({ filename: db }))),
    );
    assert.throws(() => verifyFile(db, new Set()), /untrusted_review_verifier/);
    assert.ok(
      verifyFile(db, new Set([shaBytes(keys.publicKey.export({ type: "spki", format: "der" }))]))
        .ordinal >= 5,
    );
    const trusted = new Set([shaBytes(keys.publicKey.export({type:"spki",format:"der"}))]);
    await t.test("historical reviewer decisions and seals reconcile in both directions after restore", () =>
      checkPartialReviewRestores(db, dir, trusted));
  } finally {
    if(oldCompletionProfile===undefined) delete process.env.SOBOL_COMPLETION_PROFILE; else process.env.SOBOL_COMPLETION_PROFILE=oldCompletionProfile;
    if(oldCompletionTrust===undefined) delete process.env.SOBOL_VERIFIER_PUBLIC_KEY; else process.env.SOBOL_VERIFIER_PUBLIC_KEY=oldCompletionTrust;
    if (oldGit === undefined) delete process.env.SOBOL_ORG_GIT_DIR;
    else process.env.SOBOL_ORG_GIT_DIR = oldGit;
    if (oldProfile === undefined) delete process.env.SOBOL_PLAN_PROFILE;
    else process.env.SOBOL_PLAN_PROFILE = oldProfile;
    rmSync(dir, { recursive: true, force: true });
  }
});
