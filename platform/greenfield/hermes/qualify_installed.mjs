import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash, randomUUID } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
const { origin, bootstrap, workspaceRoot, model, secondary, selection, hermesPrompt, opencodePrompt } =
  JSON.parse(readFileSync(0, "utf8"));
assert.equal(new URL(origin).hostname, "127.0.0.1");
assert.equal(new URL(origin).protocol, "http:");
const session = await fetch(new URL("/api/auth/browser-session", origin), {
  method: "POST",
  redirect: "error",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ credential: bootstrap }),
});
assert.equal(session.status, 200);
assert.equal((await session.json()).authenticated, true);
const cookie = session.headers
  .getSetCookie()
  .map((line) => line.split(";")[0])
  .join("; ");
assert(cookie);
const url = new URL("/ws?orchestrationProtocol=2", origin);
url.protocol = "ws:";
async function rpc(tag, payload, optional = false) {
  const socket = new WebSocket(url, { headers: { Cookie: cookie, Origin: origin } });
  const result = await new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      socket.close();
      reject(Error(tag + " timeout"));
    }, 120000);
    socket.onerror = () => {
      clearTimeout(timer);
      reject(Error("WS error"));
    };
    socket.onopen = () =>
      socket.send(JSON.stringify({ _tag: "Request", id: "1", tag, payload, headers: [] }));
    socket.onmessage = ({ data }) => {
      const parsed = JSON.parse(data);
      const reply = (Array.isArray(parsed) ? parsed : [parsed]).find(
        (f) => f._tag === "Exit" && f.requestId === "1",
      );
      if (!reply) return;
      clearTimeout(timer);
      socket.close();
      resolve(reply.exit);
    };
  });
  const key = payload.operation ?? tag;
  if (result._tag !== "Success") {
    if (optional) {
      console.log(key, "not committed");
      return null;
    }
    throw Error(key + " failed via native RPC");
  }
  if (result.value?.error) throw Error(key + " rejected " + result.value.error.code);
  return result.value;
}
const command = (operation, input) => rpc("sobol.officeCommand", { operation, input });
const query = (operation, input) => rpc("sobol.officeQuery", { operation, input });
const instanceId = "sobol-hermes";
const modelId =
  "t3." +
  createHash("sha256")
    .update(JSON.stringify([instanceId, model]))
    .digest("hex");
const first = await query("owner.list", {});
assert.equal(first.branches.length, 0);
const provider = (
  await rpc("server.refreshProviders", { instanceId, refreshModels: true })
).providers.find((p) => p.instanceId === instanceId);
console.log(
  "provider",
  provider?.status,
  provider?.auth?.status,
  provider?.installed,
  provider?.models?.map((m) => m.slug),
);

assert(provider?.installed, "pinned provider missing");
assert(
  provider?.models?.some((m) => m.slug === model),
  "pinned model missing on first provider refresh",
);

await rpc(
  "projects.mutate",
  {
    type: "project.create",
    projectId: randomUUID(),
    commandId: randomUUID(),
    workspaceRoot,
    title: "Synthetic native Hermes",
    createWorkspaceRootIfMissing: false,
  },
  true,
);
const alt = selection,
  altId =
    "t3." +
    createHash("sha256")
      .update(JSON.stringify(["opencode", alt]))
      .digest("hex");
const altProvider = (
  await rpc("server.refreshProviders", { instanceId: "opencode", refreshModels: true })
).providers.find((p) => p.instanceId === "opencode");
console.log(
  "OpenCode",
  altProvider?.status,
  altProvider?.auth?.status,
  altProvider?.models?.map((m) => m.slug),
);
const created = await command("organization.create", {
  requestId: randomUUID(),
  expected: { policyRevision: first.policyRevision },
  args: {
    name: "Hermes synthetic qualification " + randomUUID().slice(0, 8),
    advisorDefinitionRef: first.advisorDefinitionRef,
    initialState: "paused",
  },
});
const scope = created.resultRef.scope;
const snapshot = () => query("owner.overview", { scope });
const read = (operation) => query(operation, { scope, readPoint: { mode: "live" }, args: {} });
const actor = (await read("organization.get")).data.entities.find((e) => e.kind === "matryoshka");
assert(actor);
async function envelope() {
  const {
    readPoint: { branchRevision },
  } = await read("organization.get");
  const { policyRevision, activationGeneration } = (await read("branches.list")).data.items.find(
    (b) => b.id === scope.branchId,
  );
  return {
    scope,
    requestId: randomUUID(),
    expected: { branchRevision, policyRevision, activationGeneration },
  };
}
const count = secondary ? 3 : 2;
const high = (p) => p.instanceId === secondary && p.model === model && p.harness === "hermes" && p.effort === "high";
let profiles;
for (let i = 0; i < 60; i++) {
  profiles = (await snapshot()).profiles;
  if (
    (!secondary || profiles.some(high)) &&
    profiles.some((p) => p.modelId === modelId && p.harness === "hermes") &&
    profiles.some((p) => p.modelId === altId && p.harness === "opencode")
  )
    break;
  await sleep(1000);
}

console.log("profiles", profiles.length, [...new Set(profiles.map((p) => p.harness))]);
assert(profiles.some((p) => p.modelId === modelId && p.harness === "hermes"));
assert(profiles.some((p) => p.modelId === altId && p.harness === "opencode"));
const primary = profiles.find((p) => p.modelId === modelId);
assert.equal(primary.effort, "low");
const extra = profiles.find(high);
if (secondary) {
  assert(extra);
  assert.notEqual(extra.modelId, primary.modelId);
  assert.notEqual(extra.qualification.contextDigest, primary.qualification.contextDigest);
  assert.equal(extra.qualification.toolsDigest, primary.qualification.toolsDigest);
}
const createMember = async (name) => (
  await command("structure.change", {
    ...(await envelope()),
    args: {
      action: "create_matryoshka",
      parentId: actor.id,
      name,
      definitionRef: first.advisorDefinitionRef,
    },
  })
).resultRef.id;
async function assign(entityId, modelId) {
  const answer = await command("owner.profile", {
    ...(await envelope()),
    args: { entityId, modelId },
  });
  assert.equal(answer.status, "succeeded");
}
const member = await createMember("Second independent member");
const third = secondary ? await createMember("Independent high effort member") : null;
if (third) await assign(third, extra.modelId);
await assign(actor.id, modelId);
await assign(member, altId);
const fund = await command("owner.fund", {
  ...(await envelope()),
  amount: { tokens: 145000, wallTimeMs: 750000, money: null },
  tariff: { inputTokenMinorUnits: 0, outputTokenMinorUnits: 0 },
});
console.log("shared fund", !!fund.budgetId);
async function goal(title, assigneeId) {
  const result = await command("workOrder.create", {
    ...(await envelope()),
    args: {
      title,
      description: assigneeId === member ? opencodePrompt : hermesPrompt,
      priority: "normal",
      assigneeId,
      parentWorkOrderId: null,
      criteria: {
        kind: "draft",
        draft: {
          items: [
            {
              id: "completion",
              description: "The synthetic text is retained",
              required: true,
              verification: { kind: "domain", instruction: "Verify native usage" },
            },
          ],
        },
      },
    },
  });
  assert.equal(result.status, "succeeded");
  return result.resultRef.id;
}
const a = await goal("Dual Hermes qualification", actor.id),
  b = await goal("Dual OpenCode qualification", member);
const c = third ? await goal("High effort Hermes qualification", third) : null;
const receipt = await command("scope.resume", {
  ...(await envelope()),
  args: { reason: "Exercise the mixed local routes" },
});
console.log("activation", receipt.status, receipt.phase);
let prior, finished;
for (let i = 0; i < 80; i++) {
  const live = await snapshot(),
    trace = live.trace;
  const phase = trace.map((t) => t.status).join(",");
  if (phase !== prior || i === 0) console.log("trace", phase);
  prior = phase;
  if (trace.some((t) => ["unknown", "failed"].includes(t.status))) throw Error("failed dispatch");
  if (trace.length === count && trace.every((t) => t.status === "completed")) {
    console.log(
      "account",
      live.accounts.map((t) => [t.spent.tokens, t.reserved.tokens, t.spent.wallTimeMs]),
    );
    assert.equal(trace.find((t) => t.workOrderId === a)?.modelId, modelId);
    assert.equal(trace.find((t) => t.workOrderId === b)?.modelId, altId);
    if (c) assert.equal(trace.find((t) => t.workOrderId === c)?.modelId, extra.modelId);
    assert.equal(new Set(trace.map((t) => t.threadId)).size, count);
    assert(
      trace.every(
        (t) => t.runId && t.attemptId && t.threadId && t.evidence.digest.startsWith("sha256:"),
      ),
    );
    assert.equal(live.accounts.length, 1);
    assert.equal(live.accounts[0].spent.tokens, count * 22);
    assert.equal(live.accounts[0].reserved.tokens, 0);
    finished = trace;
    // The existing sealer commits evidence asynchronously after terminal usage.
    await sleep(2500);
    break;
  }
  await sleep(1000);
}
assert(finished);
const pause = await command("scope.pause", {
  ...(await envelope()),
  args: { reason: "Change profile while preserving issued evidence" },
});
console.log("pause", pause.status);
if (third) {
  await assign(third, modelId);
  await assign(actor.id, extra.modelId);
  assert.equal((await read("organization.get")).data.entities.find((e) => e.id === actor.id).modelId, extra.modelId);
}
await assign(actor.id, altId);
const after = await snapshot();
const byOrder = (values) => Object.fromEntries(values.map((t) => [t.workOrderId, t]));
assert.deepEqual(byOrder(after.trace), byOrder(finished));
assert.equal(after.accounts[0].spent.tokens, count * 22);
assert.equal(
  (await read("organization.get")).data.entities.find((e) => e.id === actor.id).modelId,
  altId,
);
console.log(
  "PASS mixed organization, same local model, shared resource account and post-switch immutable receipts",
);
