// Finite qualification driver using the same T3 writer, binding and final admission as live orders.
import { createHash, randomBytes } from "node:crypto";
import { readFileSync, existsSync, mkdtempSync, rmSync } from "node:fs";
import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [phase, tree, database] = process.argv.slice(2);
const moduleFrom = (file) =>
  import(pathToFileURL(path.resolve(tree, "apps/server/src/sobol", file)));
const requireT3 = createRequire(path.resolve(tree, "apps/server/package.json"));
const dependency = (name) => import(pathToFileURL(requireT3.resolve(name)));
const [
  Effect,
  SqlClient,
  NodeSqlite,
  fixture,
  admission,
  runtime,
  org,
  delegation,
  intents,
] = await Promise.all([
  dependency("effect/Effect"),
  dependency("effect/sql/SqlClient"),
  import(
    pathToFileURL(path.resolve(tree, "packages/shared/src/nodeSqliteClient.ts"))
  ),
  moduleFrom("admissionTestFixture.ts"),
  moduleFrom("admission.ts"),
  moduleFrom("orgRuntime.ts"),
  moduleFrom("orgSchema.ts"),
  moduleFrom("delegation.ts"),
  moduleFrom("intent.ts"),
]);
const branch = "puzzle-studio";
const subjects = [
  ["left", 5],
  ["right", 7],
];
const program =
  'const fs=require("node:fs"),n=Number(process.argv[1]),wall="#".repeat(n);fs.mkdirSync("levels");fs.writeFileSync("levels/first.xsb",[wall,"#@$"+" ".repeat(n-5)+".#",wall,""].join("\\n"))';
const script = (width) => "node -e '" + program + "' " + width;
const hash = (value) => createHash("sha256").update(value).digest("hex");
const action = (cmd) => hash(JSON.stringify(["shell", cmd]));
const { canonical: json } = await moduleFrom("reviewProof.ts");
const { submitReview } = await moduleFrom("review.ts");
const { handlePlan } = await moduleFrom("plan.ts");
const { canonicalPlan } = await moduleFrom("planFormat.ts");
const { verifyFile } = await moduleFrom("verifyHistory.ts");
const { default: reviewMigration } = await moduleFrom(
  "../persistence/Migrations/127_SobolReview.ts",
);
const criteria = Buffer.from(
  json(
    JSON.parse(
      readFileSync(
        path.resolve(
          path.dirname(fileURLToPath(import.meta.url)),
          "../../acceptance/fixtures/criteria.json",
        ),
        "utf8",
      ),
    ),
  ),
);
const brief = (width) =>
  Buffer.from(
    "Generate a closed one-box corridor of width " +
      width +
      ", player at column 2, goal at the last interior cell.",
  );
const planFor = (width) => ({
  steps: [
    {
      text: "Generate the corridor of width " + width,
      verify: "Freeze the exact bytes and independently solve the level",
    },
  ],
});
const store = path.resolve(path.dirname(database), "owner.git");
if (!existsSync(store)) execFileSync("git", ["init", "--bare", "-q", store]);
process.env.SOBOL_ORG_GIT_DIR = store;
process.env.SOBOL_PLAN_PROFILE = "1";
const blob = (bytes) =>
  execFileSync("git", ["--git-dir", store, "hash-object", "-w", "--stdin"], {
    input: bytes,
  })
    .toString()
    .trim();
const criterion = blob(criteria);
const main = Effect.gen(function* () {
  const sql =
    phase === "plan" ? yield* fixture.setup : yield* SqlClient.SqlClient;
  if (phase === "plan") {
    yield* reviewMigration;
    for (const statement of [...org.orgSchema, ...delegation.delegationSchema])
      yield* sql.unsafe(statement);
  }
  const command = (arg) => runtime.organizationCommand(sql, { branch, ...arg });
  const mutate = (op, request, extra) =>
    Effect.gen(function* () {
      const head = yield* command({ op: "view" });
      return yield* command({ op, request, expected: head.at, ...extra });
    });
  if (phase === "plan") {
    yield* command({ op: "init" });
    for (const [key, kind, parent] of [
      ["advisor", "matryoshka", null],
      ["a", "matryoshka", "advisor"],
      ["b", "matryoshka", "advisor"],
      ["chief", "order", "advisor"],
      ["left", "order", "a"],
      ["right", "order", "b"],
    ])
      yield* mutate("put", "define-" + key, {
        entity: {
          key,
          kind,
          parent,
          refs: subjects.some(([job]) => job === key)
            ? [
                {
                  kind: "input",
                  oid: blob(brief(subjects.find(([job]) => job === key)[1])),
                },
              ]
            : [],
        },
      });
    for (const [key] of subjects)
      yield* mutate("put", "rubric-" + key, {
        entity: {
          key: "criteria-" + key,
          kind: "criteria",
          parent: key,
          refs: [{ kind: "criteria", oid: criterion }],
        },
      });

    yield* mutate("delegation.fund", "fund", {
      order: "chief",
      units: 2,
      actions: subjects.map(([, width]) => action(script(width))),
    });
    for (const [key, width] of subjects)
      yield* mutate("delegation.allocate", "delegate-" + key, {
        parent: "chief",
        order: key,
        units: 1,
        actions: [action(script(width))],
      });
    const all = yield* command({ op: "view" });
    return subjects.map(([key, width]) => ({
      key,
      width,
      id: all.entities.find((e) => e.key === key).id,
    }));
  }
  if (phase === "claim") {
    const workers = JSON.parse(readFileSync(0, "utf8")),
      allowed = [];
    const all = yield* command({ op: "view" });
    for (const [key, width] of subjects) {
      const id = all.entities.find((e) => e.key === key).id,
        ref = workers[key];
      if (!/^[a-f0-9]{64}$/.test(ref))
        throw Error("invalid rootless worker identity");
      const thread = "fixture-thread-" + key,
        run = "fixture-run-" + key,
        attempt = "fixture-attempt-" + key,
        pt = "fixture-provider-" + key,
        session = "fixture-session-" + key;
      const bearer = randomBytes(32).toString("hex"),
        cmd = script(width);
      yield* sql`INSERT INTO orchestration_v2_projection_threads VALUES(${thread},${pt},NULL,NULL)`;
      yield* sql`INSERT INTO orchestration_v2_projection_runs VALUES(${run},${thread},'running',${JSON.stringify({ activeAttemptId: attempt, modelSelection: { model: "sobol-fixture/inert" } })})`;
      yield* sql`INSERT INTO orchestration_v2_projection_run_attempts VALUES(${attempt},${run},${pt},${thread},'running')`;
      yield* sql`INSERT INTO orchestration_v2_projection_provider_threads VALUES(${pt},${thread},'active',NULL,${JSON.stringify({ providerInstanceId: "opencode", nativeThreadRef: { nativeId: session, strength: "strong" } })})`;
      const intent = intents.parseIntent({
        ...fixture.intent,
        threadId: thread,
        workOrderId: id,
        commandId: "produce-" + key,
        workerId: ref,
        credentialDigest: hash(bearer),
        maxModelAttempts: 1,
        allowedCommands: [cmd],
        criteriaDigest: hash(criteria),
        artifactDigest: hash(brief(width)),
        planEnabled: true,
      });
      yield* sql.withTransaction(
        admission.bindProfile(
          sql,
          intent,
          {
            ...fixture.turn,
            threadId: thread,
            runId: run,
            attemptId: attempt,
            providerThreadId: pt,
            sessionID: session,
            model: "sobol-fixture/inert",
          },
          1,
        ),
      );
      const scope = { workOrderId: id, generation: 1 };
      const plan = planFor(width),
        planDigest = hash(canonicalPlan(plan));
      yield* sql.withTransaction(
        handlePlan(sql, scope, {
          kind: "plan.capture",
          contextKey: "worker-first",
        }),
      );
      const planned = yield* sql.withTransaction(
        handlePlan(sql, scope, {
          kind: "plan.record",
          contextKey: "worker-first",
          invocationId: "plan-" + key,
          expectedRevision: 0,
          plan,
          digest: planDigest,
        }),
      );
      assert.equal(planned.planRevision, 1);
      const granted = yield* admission.admit(sql, "Bearer " + bearer, {
        workOrderId: id,
        generation: 1,
        sessionID: session,
        invocationId: "build-" + key,
        contextKey: "worker-first",
        tool: "shell",
        input: { command: cmd },
      });
      const [observed] =
        yield* sql`SELECT action_digest AS digest FROM sobol_tool_reservations WHERE work_order_id=${id} AND invocation_id=${"build-" + key}`;
      if (
        !granted.allowed ||
        granted.workerId !== ref ||
        observed?.digest !== action(cmd)
      )
        throw Error("final tool grant mismatch");
      allowed.push({
        key,
        width,
        id,
        worker: ref,
        command: cmd,
        planDigest,
        actionDigest: observed.digest,
      });
    }
    return allowed;
  }
  if (phase === "fence") {
    yield* mutate("delegation.cancel", "fence-before-freeze", {
      order: "chief",
    });
    const after = [];
    for (const [key] of subjects)
      after.push(yield* command({ op: "delegation.inspect", order: key }));
    if (
      after.some(
        (r) =>
          r.state !== "closed" ||
          r.admissible ||
          r.spent !== 0 ||
          r.returned !== 1,
      )
    )
      throw Error(
        "expected closed synthetic orders with their allocation returned",
      );
    return after;
  }
  if (phase === "freeze") {
    const jobs = JSON.parse(readFileSync(0, "utf8"));
    for (const [key] of subjects) {
      const j = jobs.find((x) => x.key === key);
      const bytes = readFileSync(j.manifest);
      if (hash(bytes) !== j.artifact) throw Error("wrong frozen manifest");
      yield* mutate("put", "freeze-" + key, {
        entity: {
          key: "product-" + key,
          kind: "artifact",
          parent: key,
          refs: [{ kind: "artifact", oid: blob(bytes) }],
        },
      });
    }
    return { products: jobs.length, branch };
  }
  if (phase === "agree") {
    const { frozen, verified, trust } = JSON.parse(readFileSync(0, "utf8"));
    const delivery = JSON.parse(
      readFileSync(path.join(frozen, "delivery.json")),
    );
    const parent = "chief",
      decisions = { left: "accepted-left", right: "accepted-right" };
    const current = () => command({ op: "view" });
    function request(at, ds = decisions) {
      return {
        op: "delegation.agree",
        branch,
        order: parent,
        request: "parent-final",
        expected: at,
        decisions: ds,
      };
    }
    for (const [key, width] of subjects) {
      const job = delivery.outputs.find((j) => j.key === key);
      const receiptBytes = readFileSync(
        path.join(verified, key + ".receipt.json"),
      );
      const manifest = readFileSync(
        path.join(frozen, "store", job.artifact + ".json"),
      );
      const head = (yield* current()).at;
      assert.ok(
        yield* Effect.isFailure(command(request(head))),
        "early parent acceptance",
      );
      const signed = {
        op: "review.submit",
        branch,
        request: "signed-" + key,
        expected: head,
        order: key,
        result: "product-" + key,
        criteria: "criteria-" + key,
        key: decisions[key],
        generation: 1,
        expectedPlanRevision: 1,
        artifactOid: blob(manifest),
        criteriaOid: criterion,
        inputOid: blob(brief(width)),
        receiptOid: blob(receiptBytes),
      };
      const ack = yield* submitReview(sql, signed, store, trust);
      assert.equal(ack.decision, "accepted");
      assert.deepEqual(yield* submitReview(sql, signed, store, trust), ack);
    }
    const head = (yield* current()).at;
    for (const invalid of [
      { left: decisions.left },
      { left: decisions.right, right: decisions.left },
    ]) {
      assert.ok(
        yield* Effect.isFailure(command(request(head, invalid))),
        "invalid dependency set authorized",
      );
    }
    for (const [kind, key, parent, changed] of [
      ["order", "left", "a", "input"],
      ["artifact", "product-right", "right", "artifact"],
      ["criteria", "criteria-left", "left", "criteria"],
    ]) {
      let staleWasRefused = false;
      const probe = sql.withTransaction(
        Effect.gen(function* () {
          const change = yield* mutate("put", "change-dependent-" + changed, {
            entity: {
              key,
              kind,
              parent,
              refs: [
                { kind: changed, oid: blob(Buffer.from("new-" + changed)) },
              ],
            },
          });
          staleWasRefused = yield* Effect.isFailure(
            command(request(change.at)),
          );
          return yield* Effect.fail("discard isolated diagnostic transaction");
        }),
      );
      yield* Effect.isFailure(probe);
      assert.equal(
        staleWasRefused,
        true,
        "stale " + changed + " authorized or fixture mutation failed",
      );
    }
    // Materialize a mixed backup in an isolated SQLite savepoint. Root arithmetic
    // remains balanced even though neither child spent its returned allowance.
    let mixedRejected = false;
    yield* Effect.isFailure(
      sql.withTransaction(
        Effect.gen(function* () {
          yield* sql.unsafe("DROP TRIGGER sobol_delegation_close_only");
          yield* sql.unsafe("UPDATE sobol_delegation_grants SET returned=0");
          mixedRejected = yield* Effect.isFailure(command(request(head)));
          return yield* Effect.fail(
            "discard intentionally inconsistent restored grants",
          );
        }),
      ),
    );
    assert.ok(mixedRejected, "correlated false child costs accepted by parent");
    // Independent review: a legitimate owner command changes scope after signed child acceptance.
    let moved = false;
    yield* Effect.isFailure(sql.withTransaction(Effect.gen(function* () {
      const edited = yield* mutate("put","independent-move-a",{
        entity:{key:"a",kind:"matryoshka",parent:"b"}
      });
      moved = yield* Effect.isFailure(command(request(edited.at)));
      return yield* Effect.fail("rollback independent move");
    })));
    assert.ok(moved,"signed child that has left the originally authorized lineage was accepted");
    // A fork keeps the graph of decisions but has new order IDs and no active escrow.
    const snapshot = yield* command({op:"checkpoint",branch,request:"independent-parent-boundary"});
    const alt = "parallel-branch";
    yield* command({op:"fork",branch:alt,request:"independent-copy",checkpoint:snapshot.checkpoint});
    const childView = yield* command({op:"view",branch:alt});
    assert.ok(childView.entities.some(e=>e.key===decisions.left));
    assert.ok(yield* Effect.isFailure(command({...request(childView.at),request:"alt-parent",branch:alt})),
      "Fork inherited the source organization's financial authority or signed-review subject");
    const kw = request(head),
      agreed = yield* command(kw);
    assert.deepEqual(yield* command(kw), agreed);
    assert.ok(
      yield* Effect.isFailure(
        command({ ...kw, expected: agreed.at, request: "duplicate-parent" }),
      ),
    );
    const after = yield* current(),
      entity = after.entities.find((e) => e.key === agreed.agreement);
    assert.equal(entity.kind, "decision");
    assert.equal(entity.parent, parent);
    assert.deepEqual(
      entity.links.map((x) => x.to).sort(),
      Object.values(decisions).sort(),
    );
    const retained = JSON.parse(entity.text);
    return {
      scope: "sobol.d1.parent-agreement.v1",
      branch,
      parent,
      parentDecision: entity.key,
      selectedDeps: entity.links.length,
      movedChildRefused: moved,
      forkInheritedAgreementRefused: true,
      childDecisions: retained.children,
      charged: retained.charged,
      returned: retained.returned,
      units: retained.units,
      finalRevision: after.at,
      closedAllocations: true,
      earlyAndSwappedRefused: true,
      staleInputArtifactCriteriaRefused: true,
      retryIdempotent: true,
      mixedEscrowRejected: true,
    };
  }
  throw Error("unsupported qualification phase");
});
const reply = await Effect.runPromise(
  main.pipe(
    Effect.provide(NodeSqlite.layer({ filename: path.resolve(database) })),
  ),
);
if (phase === "agree") {
  const { createPublicKey } = await import("node:crypto");
  const key = readFileSync(process.env.SOBOL_VERIFIER_PUBLIC_KEY);
  const trusted = new Set([
    hash(createPublicKey(key).export({ type: "spki", format: "der" })),
  ]);
  verifyFile(path.resolve(database), trusted);
  const dir = mkdtempSync(path.join(tmpdir(), "sobol-parent-recovery-"));
  try {
    const damaged = path.join(dir, "owner.sqlite");
    const db = new DatabaseSync(database);
    try {
      db.prepare("VACUUM INTO ?").run(damaged);
    } finally {
      db.close();
    }
    const copy = new DatabaseSync(damaged);
    try {
      // A disposable partial backup simulates losing a row during restoration.
      copy.exec("DROP TRIGGER sobol_delegation_receipts_no_delete");
      const lost = copy
        .prepare(
          "DELETE FROM sobol_delegation_receipts WHERE json_type(reply,'$.agreement') IS NOT NULL",
        )
        .run();
      assert.equal(lost.changes, 1);
    } finally {
      copy.close();
    }
    const before = hash(readFileSync(damaged));
    assert.throws(
      () => verifyFile(damaged, trusted),
      /incomplete_or_stale_parent_agreement/,
    );
    assert.equal(hash(readFileSync(damaged)), before);
    reply.missingParentReceiptRejected = true;
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}
console.log(JSON.stringify(reply));
