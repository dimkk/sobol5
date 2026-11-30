// Independent SQLite concurrency and ownership control. Run with node <this file> <patched-t3>.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
import { DatabaseSync } from "node:sqlite";

const self = fileURLToPath(import.meta.url);
if (process.argv[2] === "--attempt") {
  const [, , , file, order, ticket] = process.argv;
  const db = new DatabaseSync(file);
  db.exec("PRAGMA busy_timeout=10000");
  try {
    db.prepare("INSERT INTO sobol_model_attempts VALUES (?,1,?,'unknown')").run(order, ticket);
    process.stdout.write("admitted");
  } catch (error) {
    assert.match(String(error), /delegation model budget/);
    process.stdout.write("denied");
  } finally {
    db.close();
  }
} else {
  assert.ok(process.argv[2], "usage: node delegation-independent.mjs PATCHED_T3");
  const module = (name) => import(pathToFileURL(join(resolve(process.argv[2]), "apps/server/src/sobol", name)));
  const { orgSchema } = await module("orgSchema.ts");
  const { orgTransaction, runOrg } = await module("orgTime.ts");
  const { delegationSchema, delegationProgram, checkDelegatedOrder } = await module("delegation.ts");
  const dir = mkdtempSync(join(tmpdir(), "sobol-d1-independent-"));
  const file = join(dir, "state.sqlite");
  const db = new DatabaseSync(file);
  try {
    db.exec("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=10000");
    // Rows stand in for physical invocation boundaries. No model server or native worker is started.
    db.exec("CREATE TABLE sobol_model_attempts(work_order_id TEXT, generation INTEGER, attempt_id TEXT PRIMARY KEY, state TEXT); CREATE TABLE sobol_tool_reservations(work_order_id TEXT,generation INTEGER,invocation_id TEXT PRIMARY KEY,action_digest TEXT);");
    for (const sql of [...orgSchema, ...delegationSchema]) db.exec(sql);
    const primary = "control";
    const org = (op, c = {}, branch = primary) => orgTransaction(db, { op, branch, ...c });
    function deleg(op, c, branch = primary) {
      db.exec("BEGIN IMMEDIATE");
      try {
        const command = { op: "delegation." + op, branch, ...c };
        const r = runOrg(db, command, delegationProgram(command));
        db.exec("COMMIT");
        return r;
      } catch (error) {
        db.exec("ROLLBACK");
        throw error;
      }
    }
    let i = 0;
    const head = (branch = primary) => org("view", {}, branch).at;
    const revision = () => ({ expected: head(), request: "req-" + ++i });
    const put = (key, kind, parent) => org("put", { ...revision(), entity: { key, kind, parent } });
    const inspect = (order, branch = primary) => deleg("inspect", { order }, branch);
    const admit = (branch, key, id) => runOrg(db, null, checkDelegatedOrder(branch, key, id));
    org("init");
    put("counsel", "matryoshka", null);
    for (const key of ["keeper-a", "keeper-b"]) put(key, "matryoshka", "counsel");
    put("unrelated", "matryoshka", null);
    for (const [key, owner] of [["p", "counsel"], ["a", "keeper-a"], ["b", "keeper-b"]]) put(key, "order", owner);
    const action = "9".repeat(64);
    const parent = deleg("fund", { ...revision(), order: "p", units: 5, actions: [action] });
    const c = { ...revision(), order: "a", parent: "p", units: 2, actions: [action] };
    const a = deleg("allocate", c);
    assert.deepEqual(deleg("allocate", c), a);
    assert.throws(() => deleg("allocate", { ...c, units: 1 }), /conflict/i);
    assert.throws(() => deleg("allocate", { ...revision(), order: "b", parent: "p", units: 1, actions: ["a".repeat(64)] }), /action escalation/i);
    const b = deleg("allocate", { ...revision(), order: "b", parent: "p", units: 1, actions: [action] });
    assert.equal(inspect("p").activeEscrow, 3);
    const point = org("checkpoint", { request: "checkpoint" }).checkpoint;
    org("fork", { request: "new-lineage", checkpoint: point }, "fork");
    const cloned = org("view", {}, "fork").entities.find(e => e.key === "a");
    assert.notEqual(cloned.id, a.orderId);
    assert.equal(inspect("a", "fork").state, "unfunded");
    assert.equal(admit("fork", "a", cloned.id), false);
    assert.equal(admit(primary, "a", a.orderId), true);
    const trigger = db.prepare("INSERT INTO sobol_tool_reservations VALUES (?,1,?,?)");
    assert.throws(() => trigger.run(a.orderId, "off-scope", "0".repeat(64)), /delegated authority/);
    trigger.run(a.orderId, "permitted", action);
    function physical(workId, id) {
      return new Promise((yes, no) => {
        const proc = spawn(process.execPath, ["--disable-warning=ExperimentalWarning", self, "--attempt", file, workId, id],
                           { stdio: ["ignore", "pipe", "pipe"] });
        let output = "", error = "";
        proc.stdout.on("data", d => { output += d; });
        proc.stderr.on("data", d => { error += d; });
        proc.on("error", no);
        proc.on("close", code => code === 0 ? yes(output) : no(Error(error)));
      });
    }
    const slots = [parent.orderId, a.orderId, b.orderId];
    const races = await Promise.all(slots.flatMap((id, j) => Array.from({ length: 5 }, (_, k) =>
      physical(id, "ticket-" + j + "-" + k))));
    const admissions = slots.map((_, i) => races.slice(5*i, 5*i+5).filter(v => v === "admitted").length);
    assert.deepEqual(admissions, [2, 2, 1]);
    put("keeper-a", "matryoshka", "unrelated");
    assert.equal(admit(primary, "a", a.orderId), false);
    assert.equal(inspect("a").admissible, false);
    assert.equal(inspect("b").admissible, true);
    // No held external reservation is refunded merely because an owner was moved.
    deleg("cancel", { ...revision(), order: "p" });
    assert.equal(inspect("p").available, 0);
    assert.equal(inspect("p").descendantSpent, 3);
    assert.equal(inspect("a").returned, 0);
    assert.equal(admit(primary, "b", b.orderId), false);
    assert.throws(() => trigger.run(b.orderId, "late", action), /delegated authority/);
    // A late settlement only changes status on a previously reserved call.
    db.prepare("UPDATE sobol_model_attempts SET state='settled' WHERE work_order_id=?").run(a.orderId);
    assert.equal(inspect("p").descendantSpent, 3);
    console.log(JSON.stringify({ schema: "sobol.d1.independent-controls.v1", result: "pass",
      attemptedPhysicalReservations: races.length, admitted: admissions, closedParentUnits: 5,
      retainedChildSpend: 3, forkInheritedGrants: 0, reparentedChildAllowed: false, lateEffectAdmitted: false }));
  } finally {
    db.close();
    rmSync(dir, { recursive: true, force: true });
  }
}
