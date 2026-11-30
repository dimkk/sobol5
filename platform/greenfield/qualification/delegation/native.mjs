// Finite qualification driver using the same T3 writer, binding and final admission as live orders.
import { createHash, randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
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
const main = Effect.gen(function* () {
  const sql =
    phase === "plan" ? yield* fixture.setup : yield* SqlClient.SqlClient;
  if (phase === "plan") {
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
      yield* mutate("put", "define-" + key, { entity: { key, kind, parent } });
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
      });
      yield* sql.withTransaction(
        admission.bindTurn(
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
      const granted = yield* admission.admit(sql, "Bearer " + bearer, {
        workOrderId: id,
        generation: 1,
        sessionID: session,
        invocationId: "build-" + key,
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
  throw Error("unsupported qualification phase");
});
const reply = await Effect.runPromise(
  main.pipe(
    Effect.provide(NodeSqlite.layer({ filename: path.resolve(database) })),
  ),
);
console.log(JSON.stringify(reply));
