import { configureOfficeBranch, permittedModelIds } from "./officeModels.ts";
import { hash } from "./officeAuthority.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import assert from "node:assert/strict";
import { test } from "node:test";
import { DatabaseSync } from "node:sqlite";
import { orgSchema } from "./orgSchema.ts";
import {
  captureOrgNativeProgram,
  historicalOrgGraph,
  officeConfiguration,
  instanceId,
  orgAdmissionProgram,
  orgTransaction,
  recordOrgDecisionProgram,
  recordOrgSealProgram,
  runOrg,
} from "./orgTime.ts";

function fixture() {
  const db = new DatabaseSync(":memory:");
  db.exec("PRAGMA foreign_keys=ON");
  for (const statement of orgSchema) db.exec(statement);
  const cmd = (op: string, args: Record<string, unknown>) =>
    orgTransaction(db, { op, ...args });
  cmd("init", { branch: "base" });
  const sid = (branch: string, key: string) =>
    instanceId(String(cmd("view", { branch }).namespace), key);
  return { db, cmd, sid };
}
const ref = (kind: string, n: string) => ({ kind, oid: n.repeat(40) });

test("historical tree, scoped pause, nested COW and inert restore retain origin identities", () => {
  const { db, cmd, sid } = fixture();
  const entities = [
    { key: "org", kind: "organization" },
    { key: "advisor", kind: "matryoshka", parent: "org" },
    { key: "guardian", kind: "matryoshka", parent: "advisor" },
    {
      key: "build",
      kind: "order",
      parent: "guardian",
      model: "inert",
      links: [{ rel: "depends", to: "outpost" }],
    },
    { key: "outpost", kind: "order", parent: "org" },
    { key: "unknown", kind: "effect", parent: "build", state: "unknown" },
    { key: "spend", kind: "budget", parent: "build", state: "reserved" },
  ];
  entities.forEach((entity, i) =>
    cmd("put", { branch: "base", request: "p" + i, expected: i, entity }),
  );
  const control = (id: string) => runOrg(db, null, orgAdmissionProgram(id));
  cmd("pause", {
    branch: "base",
    request: "pause",
    root: "advisor",
    scope: "self",
  });
  assert.equal(control(sid("base", "build")).allowed, true);
  cmd("pause", { branch: "base", request: "hold", root: "guardian" });
  assert.equal(control(sid("base", "build")).allowed, false);
  assert.equal(control(sid("base", "outpost")).allowed, true);
  const { checkpoint } = cmd("checkpoint", {
    branch: "base",
    request: "cp",
    root: "guardian",
  });
  cmd("resume", { branch: "base", request: "thaw", root: "guardian" });
  cmd("put", {
    branch: "base",
    request: "m",
    expected: 10,
    entity: { ...entities[2], parent: "org" },
  });
  assert.equal(control(sid("base", "build")).allowed, true);
  const view = cmd("replay", { branch: "base", at: 7, root: "advisor" });
  assert.ok(
    (view.entities as { key: string }[]).some((e) => e.key === "guardian"),
  );
  const fork = { branch: "fork", request: "fork-request", checkpoint };
  const before = db
    .prepare("SELECT COUNT(*) AS n FROM sobol_org_versions")
    .get()?.n;
  assert.deepEqual(cmd("fork", fork), cmd("fork", fork));
  assert.equal(
    db.prepare("SELECT COUNT(*) AS n FROM sobol_org_versions").get()?.n,
    before,
  );
  assert.throws(() => cmd("fork", { ...fork, branch: "elsewhere" }));
  const child = cmd("view", { branch: "fork" }).entities as {
    key: string;
    id: string;
    origin: string;
    links: { rel: string; id: string | null; external: boolean }[];
    state: string;
  }[];
  const work = child.find((e) => e.key === "build")!;
  assert.equal(work.origin, sid("base", "build"));
  assert.equal(work.id, sid("fork", "build"));
  assert.ok(
    work.links.some((l) => l.rel === "depends" && l.external && l.id === null),
  );
  assert.equal(child.find((e) => e.key === "spend")?.state, "unfunded");
  assert.equal(control(work.id).reason, "reconcile");
  assert.throws(() =>
    cmd("put", {
      branch: "fork",
      expected: 0,
      request: "bypass",
      entity: {
        key: "unknown",
        kind: "effect",
        parent: "build",
        state: "settled",
      },
    }),
  );
  cmd("reconcile", {
    branch: "fork",
    expected: 0,
    request: "ack",
    key: "unknown",
    state: "cancelled",
    refs: [ref("evidence", "c")],
  });
  assert.equal(control(work.id).allowed, true);
  const { checkpoint: nested } = cmd("checkpoint", {
    branch: "fork",
    request: "nested",
  });
  const portable = cmd("export", { checkpoint: nested });
  const target = fixture();
  target.cmd("restore", {
    branch: "remote",
    request: "restore",
    snapshot: portable,
  });
  const remote = target.cmd("view", { branch: "remote" }).entities as {
    origin: string;
    id: string;
    key: string;
  }[];
  assert.equal(remote.find((e) => e.key === "build")?.origin, work.origin);
  assert.equal(
    remote.find((e) => e.key === "build")?.id,
    target.sid("remote", "build"),
  );
  assert.throws(() =>
    target.cmd("restore", {
      branch: "bad",
      request: "edit",
      snapshot: { ...portable, at: 250 },
    }),
  );
  assert.throws(() => db.exec("UPDATE sobol_org_versions SET body='{}'"));
  db.close();
  target.db.close();
});

test("native charge, tool and plan facts share the branch history without transferring authority", () => {
  const { db, cmd, sid } = fixture(),
    id = sid("base", "work");
  cmd("put", {
    branch: "base",
    request: "p",
    expected: 0,
    entity: { key: "work", kind: "order" },
  });
  db.exec(
    "CREATE TABLE sobol_model_attempts(work_order_id,generation,attempt_id,state); CREATE TABLE sobol_tool_reservations(work_order_id,generation,invocation_id); CREATE TABLE sobol_plan_versions(work_order_id,generation,revision,digest); CREATE TABLE sobol_plan_blobs(digest,body)",
  );
  db.prepare(
    "INSERT INTO sobol_model_attempts VALUES(?,1,'try','unknown')",
  ).run(id);
  const first = runOrg(db, null, captureOrgNativeProgram(id));
  assert.equal(first.captured, 1);
  assert.equal(runOrg(db, null, captureOrgNativeProgram(id)).captured, 0);
  const dedup = cmd("checkpoint", {
    branch: "base",
    request: "already-retained",
  });
  const retained = db
    .prepare("SELECT observations FROM sobol_org_points WHERE digest=?")
    .get(String(dedup.checkpoint));
  assert.equal(retained?.observations, "[]");
  const original = cmd("view", { branch: "base", at: 2 }).entities as {
    kind: string;
    state: string;
  }[];
  assert.ok(original.some((e) => e.kind === "effect" && e.state === "unknown"));
  db.prepare(
    "UPDATE sobol_model_attempts SET state='settled' WHERE work_order_id=?",
  ).run(id);
  assert.equal(runOrg(db, null, captureOrgNativeProgram(id)).captured, 1);
  assert.deepEqual(cmd("replay", { branch: "base", at: 2 }).entities, original);
  const { checkpoint } = cmd("checkpoint", { branch: "base", request: "cp" });
  cmd("fork", { branch: "fork", request: "f", checkpoint });
  const inherited = cmd("view", { branch: "fork" }).entities as {
    kind: string;
    state: string;
  }[];
  assert.ok(
    inherited.some((e) => e.kind === "effect" && e.state === "historical"),
  );
  assert.equal(
    db.prepare("SELECT COUNT(*) AS n FROM sobol_model_attempts").get()?.n,
    1,
  );
  db.prepare("INSERT INTO sobol_plan_versions VALUES(?,1,1,?)").run(
    id,
    "a".repeat(64),
  );
  db.prepare("INSERT INTO sobol_plan_blobs VALUES(?,?)").run(
    "a".repeat(64),
    '{"steps":[]}',
  );
  assert.throws(
    () => cmd("checkpoint", { branch: "base", request: "broken-native-plan" }),
    /mismatch/,
  );
  db.close();
});

test("publication requires a sealed, exact artifact + criteria decision and never rewrites its target", () => {
  const { db, cmd } = fixture();
  const artifact = {
    key: "result",
    kind: "artifact",
    state: "accepted",
    refs: [ref("artifact", "a")],
  };
  const criteria = {
    key: "criteria",
    kind: "criteria",
    refs: [ref("criteria", "c")],
  };
  cmd("init", { branch: "receiver" });
  cmd("put", {
    branch: "base",
    expected: 0,
    request: "artifact",
    entity: artifact,
  });
  cmd("put", {
    branch: "base",
    expected: 1,
    request: "rubric",
    entity: criteria,
  });
  cmd("put", {
    branch: "base",
    expected: 2,
    request: "fake",
    entity: {
      key: "label",
      kind: "acceptance",
      state: "accepted",
      refs: [ref("evidence", "d")],
    },
  });
  const transfer = {
    branch: "receiver",
    expected: 0,
    request: "transfer",
    from: "base",
    key: "result",
  };
  assert.throws(() =>
    cmd("transfer", { ...transfer, decision: "label", sourceAt: 3 }),
  );
  const accepted = {
    branch: "base",
    expected: 3,
    request: "approve",
    key: "verdict",
    result: "result",
    criteria: "criteria",
    evidence: ref("evidence", "d"),
  };
  assert.equal(cmd("accept", accepted).decisionMode, "owner");
  assert.equal(
    cmd("transfer", { ...transfer, decision: "verdict", sourceAt: 4 })
      .decisionMode,
    "owner",
  );
  cmd("put", {
    branch: "base",
    expected: 4,
    request: "edit-rubric",
    entity: { ...criteria, refs: [ref("criteria", "f")] },
  });
  assert.throws(
    () =>
      cmd("transfer", {
        ...transfer,
        request: "stale",
        expected: 1,
        decision: "verdict",
        sourceAt: 5,
      }),
    /stale decision/,
  );
  const verified = {
    op: "accept",
    ...accepted,
    key: "signed",
    expected: 5,
    request: "verified",
  };
  const record = runOrg(
    db,
    null,
    recordOrgDecisionProgram(verified, "1".repeat(64)),
  );
  assert.equal(record.decisionMode, "verified");
  assert.throws(
    () =>
      cmd("accept", {
        ...accepted,
        request: "verified",
        expected: 5,
        key: "signed",
      }),
    /reused/,
  );
  db.close();
});

test("longest legal order fits the worker profile and namesakes are separate origins", () => {
  const { db, cmd, sid } = fixture(),
    key = "x".repeat(40);
  cmd("put", {
    branch: "base",
    expected: 0,
    request: "max-a",
    entity: { key, kind: "order" },
  });
  cmd("init", { branch: "namesake" });
  cmd("put", {
    branch: "namesake",
    expected: 0,
    request: "max-b",
    entity: { key, kind: "order" },
  });
  const id = sid("base", key);
  assert.equal(id.length, 80);
  assert.deepEqual(runOrg(db, null, orgAdmissionProgram(id)), {
    tracked: true,
    allowed: true,
    branch: "base",
    key,
  });
  const diff = cmd("compare", { branch: "base", other: "namesake" });
  assert.deepEqual(diff.added, [key]);
  assert.deepEqual(diff.removed, [key]);
  assert.deepEqual(diff.changed, []);
  assert.equal(runOrg(db, null, orgAdmissionProgram(id + ".")).allowed, false);
  db.close();
});

test("an old Git tree remains historical after a tool action until the actual worker is frozen and sealed", () => {
  const { db, cmd, sid } = fixture(),
    work = sid("base", "work"),
    worker = "a".repeat(64);
  cmd("put", {
    branch: "base",
    request: "order",
    expected: 0,
    entity: { key: "work", kind: "order" },
  });
  cmd("put", {
    branch: "base",
    request: "asset",
    expected: 1,
    entity: {
      key: "files",
      kind: "workspace",
      parent: "work",
      refs: [ref("workspace-tree", "b")],
    },
  });
  db.exec(
    "CREATE TABLE sobol_bindings(work_order_id,generation,worker_id,criteria_digest,artifact_digest);CREATE TABLE sobol_model_attempts(work_order_id,generation,attempt_id,state);CREATE TABLE sobol_tool_reservations(work_order_id,generation,invocation_id,action_digest)",
  );
  db.prepare("INSERT INTO sobol_bindings VALUES(?,1,?,?,?)").run(
    work,
    worker,
    "c".repeat(64),
    "d".repeat(64),
  );
  db.prepare("INSERT INTO sobol_tool_reservations VALUES(?,1,'shell1',?)").run(
    work,
    "e".repeat(64),
  );
  const refs = (request: string) => {
    const cp = cmd("checkpoint", { branch: "base", request });
    const out = cmd("export", { checkpoint: cp.checkpoint });
    const ws = (
      out.entities as { key: string; refs: { kind: string; oid: string }[] }[]
    ).find((e) => e.key === "files");
    return ws?.refs;
  };
  assert.deepEqual(refs("unsealed"), [ref("workspace-baseline", "b")]);
  const { at } = cmd("pause", {
    branch: "base",
    request: "pause-dirty",
    root: "work",
  });
  const seal = {
    op: "seal",
    branch: "base",
    order: "work",
    workspace: "files",
    expected: at,
    request: "seal-now",
    ref: ref("workspace-tree", "f"),
    observedWorker: worker,
    generation: 1,
  };
  assert.throws(() => cmd("seal", seal), /unsupported/);
  assert.throws(
    () =>
      runOrg(
        db,
        null,
        recordOrgSealProgram({ ...seal, observedWorker: "0".repeat(64) }),
      ),
    /binding mismatch/,
  );
  cmd("put", {
    branch: "base",
    request: "neighbour-before",
    expected: at,
    entity: { key: "other", kind: "order" },
  });
  db.exec("BEGIN IMMEDIATE");
  const sealed = runOrg(db, null, recordOrgSealProgram(seal));
  db.exec("COMMIT");
  cmd("put", {
    branch: "base",
    request: "neighbour-after",
    expected: sealed.at,
    entity: { key: "other", kind: "order", state: "progress" },
  });
  const snapshot = cmd("export", { checkpoint: sealed.checkpoint });
  const restored = (
    snapshot.entities as { key: string; refs: unknown[] }[]
  ).find((e) => e.key === "files");
  assert.deepEqual(restored?.refs, [ref("workspace-tree", "f")]);
  assert.equal(sealed.observedTools, 1);
  assert.deepEqual(runOrg(db, null, recordOrgSealProgram(seal)), sealed);
  assert.deepEqual(refs("sealed"), [ref("workspace-tree", "f")]);
  cmd("resume", { branch: "base", request: "resume-dirty", root: "work" });
  cmd("pause", { branch: "base", root: "work", request: "pause-again" });
  assert.throws(
    () =>
      runOrg(
        db,
        null,
        recordOrgSealProgram({ ...seal, request: "stale-host-proof" }),
      ),
    /pause was interrupted/,
  );
  cmd("resume", { branch: "base", root: "work", request: "resume-again" });
  db.prepare("INSERT INTO sobol_tool_reservations VALUES(?,1,'shell2',?)").run(
    work,
    "e".repeat(64),
  );
  assert.deepEqual(refs("dirty-again"), [ref("workspace-baseline", "f")]);
  db.close();
});

test("nested order retains its own execution resources, while an org-wide checkpoint still contains both", () => {
  const { db, cmd, sid } = fixture();
  const entities = [
    { key: "parent", kind: "order" },
    { key: "child", kind: "order", parent: "parent" },
    {
      key: "child-files",
      kind: "workspace",
      parent: "child",
      refs: [ref("workspace-tree", "a")],
    },
    { key: "pending", kind: "effect", parent: "child", state: "unknown" },
  ];
  entities.forEach((entity, i) =>
    cmd("put", { branch: "base", request: "nested-" + i, expected: i, entity }),
  );
  const cp = cmd("checkpoint", { branch: "base", request: "all" });
  cmd("fork", { branch: "new", request: "copy", checkpoint: cp.checkpoint });
  const local = cmd("view", { branch: "new", root: "parent", scope: "self" })
    .entities as { key: string }[];
  assert.deepEqual(
    local.map((e) => e.key),
    ["parent"],
  );
  const tree = cmd("view", { branch: "new", root: "parent", scope: "subtree" })
    .entities as { key: string }[];
  assert.equal(tree.length, 4);
  assert.equal(
    runOrg(db, null, orgAdmissionProgram(sid("new", "parent"))).allowed,
    true,
  );
  assert.equal(
    runOrg(db, null, orgAdmissionProgram(sid("new", "child"))).reason,
    "reconcile",
  );
  db.close();
});

test("scoped resume observes uninterrupted local fence across unrelated writes and preserves original retry", () => {
  const { db, cmd } = fixture();
  cmd("put", {
    branch: "base",
    request: "order",
    expected: 0,
    entity: { key: "work", kind: "order" },
  });
  const scoped = { branch: "base", root: "work", scope: "self" };
  const held = cmd("pause", { ...scoped, request: "pause" });
  cmd("put", {
    branch: "base",
    request: "neighbour",
    expected: held.at,
    entity: { key: "other", kind: "order" },
  });
  assert.equal(
    cmd("view", { ...scoped, fenceAt: held.at }).fenceContinuous,
    true,
  );
  const unpause = { ...scoped, request: "open", fenceAt: held.at };
  const opened = cmd("resume", unpause);
  cmd("pause", { ...scoped, request: "pause-next" });
  assert.deepEqual(cmd("resume", unpause), opened);
  assert.equal(
    cmd("view", { ...scoped, fenceAt: held.at }).fenceContinuous,
    false,
  );
  assert.throws(
    () => cmd("resume", { ...unpause, request: "wrong" }),
    /pause was interrupted/,
  );
  db.close();
});

test("only a fresh paused fork can select an inventoried model and retained strategy within its authority", () => {
  const { db, cmd, sid } = fixture();
  db.exec("CREATE TABLE sobol_control_lineage(branch TEXT PRIMARY KEY,parent_branch TEXT); CREATE TABLE sobol_control_grants(principal TEXT,branch TEXT,root TEXT,permission TEXT,epoch INTEGER)");
  const cfg = { instanceId: "custom-provider", model: "vendor/preview/test-7" };
  const id = nativeSelectionId(cfg), catalog = new Map([[id, cfg]]);
  const owner = { owner: true, write: true, principal: "installation-owner", epoch: 0 };
  const branch = { creator: owner.principal };
  const scope = { organizationId: "organization", branchId: "child", rootId: null, extent: "subtree" as const };
  const graph = () => runOrg(db, null, historicalOrgGraph("child"));
  cmd("put", { branch: "base", request: "order", expected: 0, entity: { key: "work", kind: "order" } });
  cmd("put", { branch: "base", request: "policy", expected: 1, entity: { key: "guidance", kind: "instruction", parent: "work", text: "Review the acceptance evidence." } });
  const { checkpoint } = cmd("checkpoint", { branch: "base", request: "point" });
  cmd("fork", { branch: "child", request: "fork", checkpoint });
  const args = { targetBranchId: "child", modelId: id };
  const configure = (input: typeof args = args) => runOrg(db, null, configureOfficeBranch(owner, branch, scope, graph(), input, catalog));
  assert.throws(() => configure(), /fresh fork/);
  db.exec("INSERT INTO sobol_control_lineage VALUES ('child','base')");
  assert.throws(() => configure(), /must be paused/);
  cmd("pause", { branch: "child", request: "pause", root: null, scope: "subtree" });
  assert.throws(() => configure({ ...args, modelId: "invented" }), /unavailable/);
  assert.throws(() => configure({ ...args, targetBranchId: "base" }), /entire target/);
  const binding = { owner: false, write: true, principal: "binding:test", epoch: 3 };
  assert.deepEqual(runOrg(db, null, permittedModelIds(binding, branch, scope, graph(), catalog)), []);
  db.prepare("INSERT INTO sobol_control_grants VALUES(?,?,?,?,?)").run(binding.principal, "child", "", "sobol:model:select:" + id, 3);
  assert.deepEqual(runOrg(db, null, permittedModelIds(binding, branch, scope, graph(), catalog)), [id]);
  assert.deepEqual(runOrg(db, null, permittedModelIds({ ...binding, epoch: 4 }, branch, scope, graph(), catalog)), []);
  const g = graph(), strategy = g.nodes.get("guidance")!;
  const strategyRef = { id: sid("child", "guidance"), digest: "sha256:" + hash(strategy) };
  runOrg(db, null, configureOfficeBranch(owner, branch, scope, g, { ...args, strategyRef }, catalog));
  assert.equal(officeConfiguration(graph())?.modelId, id);
  assert.equal(officeConfiguration(runOrg(db, null, historicalOrgGraph("base"))), undefined);
  assert.equal(runOrg(db, null, orgAdmissionProgram(sid("child", "work"))).allowed, false);
  cmd("resume", { branch: "child", request: "resume", root: null, scope: "subtree" });
  const admission = runOrg(db, null, orgAdmissionProgram(sid("child", "work")));
  assert.equal(admission.model, id);
  assert.equal(admission.strategy?.text, strategy.text);
  cmd("pause", { branch: "child", request: "again", root: null, scope: "subtree" });
  assert.throws(() => configure(), /previously activated/);
  db.close();
});
