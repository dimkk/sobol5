import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { Worker } from "node:worker_threads";
import * as Effect from "effect/Effect";
import * as NodeSqlite from "@t3tools/shared/nodeSqliteClient";
import { orgSchema } from "./orgSchema.ts";
import { orgProgram, runOrg, instanceId } from "./orgTime.ts";
import { activeModel, organizationCommand } from "./orgRuntime.ts";
import { admit, bindTurn } from "./admission.ts";
import { setup, body, intent, token, turn } from "./admissionTestFixture.ts";
import { digest } from "./intent.ts";
import {
  checkDelegatedOrder,
  delegationSchema,
  delegationProgram,
  recognizedDelegation,
} from "./delegation.ts";

import { officePhysicalSchema } from "./officePhysicalSchema.ts";

const ability = digest(JSON.stringify(["shell", "node --version"]));
const hierarchy = [
  ["advisor", "matryoshka", null],
  ["guardian-a", "matryoshka", "advisor"],
  ["guardian-b", "matryoshka", "advisor"],
  ["chief", "order", "advisor"],
  ["left", "order", "guardian-a"],
  ["right", "order", "guardian-b"],
  ["spare", "order", "guardian-b"],
] as const;
type Entry = Record<string, unknown>;
function fixture(path: string) {
  const db = new DatabaseSync(path);
  db.exec(
    "PRAGMA foreign_keys=ON;PRAGMA journal_mode=WAL;PRAGMA busy_timeout=5000",
  );
  db.exec(
    "CREATE TABLE sobol_model_attempts(work_order_id TEXT,attempt_id TEXT PRIMARY KEY,state TEXT,generation INTEGER);CREATE TABLE sobol_tool_reservations(work_order_id TEXT,invocation_id TEXT PRIMARY KEY,action_digest TEXT,generation INTEGER)",
  );
  for (const statement of [...orgSchema, ...delegationSchema])
    db.exec(statement);
  const exec = (c: Entry) => {
    db.exec("BEGIN IMMEDIATE");
    try {
      const r = runOrg(
        db,
        null,
        recognizedDelegation(c.op) ? delegationProgram(c) : orgProgram(c),
      );
      db.exec("COMMIT");
      return r;
    } catch (error) {
      db.exec("ROLLBACK");
      throw error;
    }
  };
  const branch = "engine";
  const init = exec({ op: "init", branch });
  const call = (op: string, rest: Entry = {}) => exec({ op, branch, ...rest });
  const modify = (op: string, rest: Entry = {}) =>
    call(op, { expected: call("view").at, request: randomUUID(), ...rest });
  for (const [key, kind, parent] of hierarchy)
    modify("put", { entity: { key, kind, parent } });
  return {
    db,
    call,
    modify,
    exec,
    branch,
    id: (key: string) => instanceId(String(init.namespace), key),
  };
}

test("historical and managed physical spends share a delegated allowance; a failed reserve leaves no charge", () => {
  const {db,modify,call,id}=fixture(":memory:");
  try {
    modify("delegation.fund",{order:"chief",units:4,actions:[ability]});
    modify("delegation.allocate",{parent:"chief",order:"left",units:2,actions:[ability]});
    db.exec("CREATE TABLE sobol_control_native_orders(thread TEXT PRIMARY KEY); CREATE TABLE sobol_control_charges(attempt TEXT PRIMARY KEY)");
    for (const statement of officePhysicalSchema) db.exec(statement);
    db.exec("INSERT INTO sobol_control_native_orders VALUES('thread')");
    db.prepare("INSERT INTO sobol_control_native_grants VALUES('thread','turn',?,NULL)").run("a".repeat(64));
    db.prepare("INSERT INTO sobol_model_attempts VALUES(?,?,'unknown',1)").run(id("left"),"legacy");
    const reserve = (attempt:string) => {
      db.exec("BEGIN IMMEDIATE");
      try {
        db.prepare("INSERT INTO sobol_control_charges VALUES(?)").run(attempt);
        db.prepare(`INSERT INTO sobol_control_native_physical VALUES(?,'turn',?,1,'logical','session','provider/model',
          'http://127.0.0.1:8081/v1/chat/completions','primary',?,256,64,10000)`).run(attempt,id("left"),"b".repeat(64));
        db.exec("COMMIT");
      } catch(error) { db.exec("ROLLBACK"); throw error; }
    };
    reserve("managed");
    assert.equal(call("delegation.inspect",{order:"left"}).spent,2);
    assert.throws(()=>reserve("denied"),/exhausted/);
    assert.equal(db.prepare("SELECT * FROM sobol_control_charges WHERE attempt='denied'").get(),undefined);
    assert.throws(()=>db.prepare("INSERT INTO sobol_model_attempts VALUES(?,?,'unknown',1)").run(id("left"),"late-old"),/exhausted/);
    assert.equal(call("delegation.inspect",{order:"left"}).spent,2);
    assert.equal(call("delegation.inspect",{order:"chief"}).available,2);
  } finally { db.close(); }
});

test("frozen authority, escrow, concurrent siblings, duplicate retry and late settlement", async () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-delegation-")),
    path = join(dir, "candidate.sqlite");
  const f = fixture(path),
    { db, modify, call, exec, id } = f;
  try {
    const funded = modify("delegation.fund", {
      order: "chief",
      units: 4,
      actions: [ability],
    });
    assert.ok(Array.isArray(funded.events));
    assert.equal(funded.events.length, 1);
    assert.throws(
      () =>
        modify("delegation.allocate", {
          parent: "chief",
          order: "left",
          units: 2,
          actions: ["f".repeat(64)],
        }),
      /escalation/,
    );
    const cmd = {
      op: "delegation.allocate",
      branch: f.branch,
      expected: call("view").at,
      request: "allocate-once",
      parent: "chief",
      order: "left",
      units: 2,
      actions: [ability],
    };
    const granted = exec(cmd);
    assert.deepEqual(exec(cmd), granted);
    assert.throws(() => exec({ ...cmd, units: 1 }), /conflict/);
    modify("delegation.allocate", {
      parent: "chief",
      order: "right",
      units: 1,
      actions: [],
    });
    const gate = (key: string) =>
      runOrg(db, null, checkDelegatedOrder(f.branch, key, id(key)));
    assert.equal(gate("spare"), false);
    const clock = new SharedArrayBuffer(4);
    const attempts = (
      [
        ["chief", 1],
        ["left", 2],
        ["right", 1],
      ] as const
    ).map(
      ([order, units]) =>
        new Promise<{ ok: number; denied: number }>((resolve, reject) => {
          const w = new Worker(
            `const {workerData:d,parentPort}=require('node:worker_threads');const {DatabaseSync}=require('node:sqlite');
        const db=new DatabaseSync(d.path);db.exec('PRAGMA busy_timeout=10000');Atomics.wait(new Int32Array(d.clock),0,0);
        let ok=0,denied=0;for(let i=0;i<d.units+1;i++){try{db.prepare("INSERT INTO sobol_model_attempts VALUES(?,?,'unknown',1)").run(d.order,d.order+i);ok++;}
        catch(e){if(!String(e).includes('exhausted')) throw e;denied++;}} db.close();parentPort.postMessage({ok,denied});`,
            {
              eval: true,
              workerData: { path, order: id(order), units, clock },
            },
          );
          w.on("message", resolve);
          w.on("error", reject);
        }),
    );
    Atomics.store(new Int32Array(clock), 0, 1);
    Atomics.notify(new Int32Array(clock), 0);
    assert.deepEqual(await Promise.all(attempts), [
      { ok: 1, denied: 1 },
      { ok: 2, denied: 1 },
      { ok: 1, denied: 1 },
    ]);
    assert.equal(call("delegation.inspect", { order: "chief" }).available, 0);
    assert.throws(
      () =>
        db
          .prepare("INSERT INTO sobol_tool_reservations VALUES(?,?,?,1)")
          .run(id("right"), "forbidden", ability),
      /authority/,
    );
    db.prepare("INSERT INTO sobol_tool_reservations VALUES(?,?,?,1)").run(
      id("left"),
      "allowed",
      ability,
    );
    assert.ok(Array.isArray(granted.events));
    const event = String(granted.events[0]);
    assert.throws(
      () =>
        modify("put", {
          entity: { key: event, kind: "obligation", parent: "spare" },
        }),
      /immutable/,
    );
    modify("put", {
      entity: { key: "guardian-a", kind: "matryoshka", parent: null },
    });
    assert.equal(gate("left"), false);
    modify("pause", { root: "advisor" });
    modify("delegation.cancel", { order: "chief" });
    assert.equal(gate("chief"), false);
    const root = call("delegation.inspect", { order: "chief" });
    assert.equal(root.returned, 0);
    assert.equal(root.descendantSpent, 3);
    assert.equal(root.activeEscrow, 0);
    db.prepare(
      "UPDATE sobol_model_attempts SET state='settled' WHERE work_order_id=?",
    ).run(id("left"));
    assert.equal(call("delegation.inspect", { order: "left" }).spent, 2);
    const point = modify("checkpoint");
    exec({
      op: "fork",
      branch: "alternative",
      request: "fork",
      checkpoint: point.checkpoint,
    });
    const fork = exec({ op: "view", branch: "alternative" });
    const forkId = instanceId(String(fork.namespace), "left");
    assert.equal(
      runOrg(db, null, checkDelegatedOrder("alternative", "left", forkId)),
      false,
    );
    assert.equal(
      exec({ op: "delegation.inspect", branch: "alternative", order: "left" })
        .state,
      "unfunded",
    );
  } finally {
    db.close();
    rmSync(dir, { recursive: true, force: true });
  }
});

test("expiry and closure return only unused units, including nested child cost", () => {
  const f = fixture(":memory:"),
    { modify, call, db, id } = f;
  try {
    let time = 2_000_000_000;
    db.function("unixepoch", () => time);
    modify("delegation.fund", {
      order: "chief",
      units: 6,
      actions: [],
      expiresAt: time + 30,
    });
    assert.throws(
      () =>
        modify("delegation.allocate", {
          parent: "chief",
          order: "right",
          units: 3,
          actions: [],
          expiresAt: time + 31,
        }),
      /deadline/,
    );
    modify("delegation.allocate", {
      parent: "chief",
      order: "right",
      units: 3,
      actions: [],
      expiresAt: time + 1,
    });
    db.prepare("INSERT INTO sobol_model_attempts VALUES(?,?,'unknown',1)").run(
      id("right"),
      "lost",
    );
    time += 2;
    assert.equal(
      call("delegation.inspect", { order: "right" }).admissible,
      false,
    );
    assert.throws(
      () =>
        db
          .prepare("INSERT INTO sobol_model_attempts VALUES(?,?,'unknown',1)")
          .run(id("right"), "late"),
      /expired/,
    );
    modify("delegation.close", { order: "right" });
    assert.equal(call("delegation.inspect", { order: "right" }).returned, 2);
    assert.equal(call("delegation.inspect", { order: "chief" }).available, 5);
  } finally {
    db.close();
  }
});

test("T3 binding, final native tool policy, physical model attempts and late accounting use escrow", () =>
  Effect.runPromise(
    Effect.gen(function* () {
      const sql = yield* setup;
      for (const s of [...orgSchema, ...delegationSchema]) yield* sql.unsafe(s);
      const branch = "runtime",
        command = (c: Entry) => organizationCommand(sql, { branch, ...c });
      const init = yield* command({ op: "init" });
      for (const [i, [key, kind, parent]] of hierarchy.entries())
        yield* command({
          op: "put",
          expected: i,
          request: "put" + i,
          entity: { key, kind, parent },
        });
      yield* command({
        op: "delegation.fund",
        expected: 7,
        request: "fund",
        order: "chief",
        units: 2,
        actions: [ability],
      });
      yield* command({
        op: "delegation.allocate",
        expected: 8,
        request: "delegate",
        parent: "chief",
        order: "left",
        units: 1,
        actions: [ability],
      });
      const workOrderId = instanceId(String(init.namespace), "left");
      yield* sql`UPDATE orchestration_v2_projection_runs SET payload_json=json_set(payload_json,'$.modelSelection.model','sobol-fixture/inert')`;
      yield* sql.withTransaction(
        bindTurn(
          sql,
          { ...intent, workOrderId },
          { ...turn, model: "sobol-fixture/inert" },
          5,
        ),
      );
      const act = (args: Entry) =>
        admit(sql, "Bearer " + token, { ...body, workOrderId, ...args });
      assert.ok((yield* act({})).allowed);
      assert.ok(
        yield* Effect.isFailure(
          act({ input: { command: "node --help" }, invocationId: "broader" }),
        ),
      );
      const physical = {
        tool: undefined,
        input: undefined,
        kind: "model.reserve",
        attemptID: randomUUID(),
        logicalID: randomUUID(),
        requestKind: "primary",
        url: intent.fixtureUrl,
        model: "inert",
        bodyDigest: "c".repeat(64),
      };
      assert.ok((yield* act(physical)).allowed);
      assert.ok(
        yield* Effect.isFailure(act({ ...physical, attemptID: randomUUID() })),
      );
      const g = yield* command({ op: "view" });
      yield* command({
        op: "delegation.cancel",
        request: "close",
        expected: g.at,
        order: "chief",
      });
      assert.ok(
        yield* Effect.isFailure(
          activeModel(sql, workOrderId, "sobol-fixture/inert"),
        ),
      );
      const final = yield* act({
        ...physical,
        kind: "model.settle",
        inputTokens: 2,
        outputTokens: 3,
      });
      assert.ok(final.allowed);
      const state = yield* command({
        op: "delegation.inspect",
        order: "chief",
      });
      assert.equal(state.descendantSpent, 1);
      assert.equal(state.returned, 1);
    }).pipe(Effect.provide(NodeSqlite.layer({ filename: ":memory:" }))),
  ));
