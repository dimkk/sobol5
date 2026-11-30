import { readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import {
  chmodSync,
  mkdirSync,
  mkdtempSync,
  rmSync,
  symlinkSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { providerGrant, resolveOfficeSession } from "@t3tools/shared/sobolLaunchGrant";
const hash = (s: string) => createHash("sha256").update(s).digest("hex");

test("fresh per-native-provider grants cannot be swapped and require a private owner directory and files", () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-native-grants-")),
    id = "branch-source",
    other = "branch-child";
  try {
    for (const [instance, model] of [
      [id, "inert"],
      [other, "inert-alt"],
    ] as const) {
      const token = hash("worker " + instance),
        name = hash(instance);
      const grant = {
        schema: "sobol.provider-launch.v1",
        model,
        workerToken: token,
        intent: {
          providerInstanceId: instance,
          credentialDigest: hash(token),
          workOrderId: "s5." + instance,
          generation: 1,
          fixtureUrl: "http://127.0.0.1:42001/v1/chat/completions",
        },
      };
      mkdirSync(join(dir, name + ".runtime"), { mode: 0o700 });
      writeFileSync(join(dir, name + ".json"), JSON.stringify(grant), {
        mode: 0o600,
      });
    }
    assert.equal(providerGrant(id, dir)?.model, "inert");
    assert.equal(providerGrant(other, dir)?.model, "inert-alt");
    assert.notEqual(
      providerGrant(id, dir)?.runtimeHome,
      providerGrant(other, dir)?.runtimeHome,
    );
    assert.throws(() => providerGrant("unknown-provider", dir));
    const local = "qwen3-vl-2b-instruct-q4km";
    const routeFile = join(dir, hash(other) + ".json");
    const original = readFileSync(routeFile, "utf8");
    const changed = {...JSON.parse(original),model:local};
    writeFileSync(routeFile,JSON.stringify(changed));
    const previous=process.env.SOBOL_LOCAL_MODEL;
    try {
      delete process.env.SOBOL_LOCAL_MODEL;
      assert.throws(()=>providerGrant(other,dir));
      process.env.SOBOL_LOCAL_MODEL=local;
      assert.equal(providerGrant(other,dir)?.provider,"sobol-local");
      assert.equal(providerGrant(id,dir)?.provider,"sobol-fixture");
      writeFileSync(routeFile,JSON.stringify({...changed, model:"arbitrary-hosted-model"}));
      assert.throws(()=>providerGrant(other,dir));
    } finally {
      if(previous===undefined) delete process.env.SOBOL_LOCAL_MODEL;
      else process.env.SOBOL_LOCAL_MODEL=previous;
      writeFileSync(routeFile,original);
    }
    const file = join(dir, hash(id) + ".json");
    chmodSync(file, 0o644);
    assert.throws(() => providerGrant(id, dir));
    chmodSync(file, 0o600);
    const childFile = join(dir, hash(other) + ".json");
    unlinkSync(childFile);
    symlinkSync(file, childFile);
    assert.throws(() => providerGrant(other, dir));
    chmodSync(dir, 0o755);
    assert.throws(() => providerGrant(id, dir));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("Office authentication relates three distinct session identifiers to one current launch grant", () => {
  const dir = mkdtempSync(join(tmpdir(), "sobol-office-provider-"));
  const thread = { threadId: "thread-A", providerInstanceId: "instance-A", providerSessionId: "mcp-registry-A" };
  const name = hash(thread.providerInstanceId);
  const runtime = join(dir, name + ".runtime");
  const grantFile = join(dir, name + ".json");
  const workerToken = hash("worker");
  const token = hash("native-mcp-registry-credential");
  const nonce = hash("per-session-nonce");
  const nativeSessionId = "ses_openCodeA";
  const workOrderId = "s5.order-a";
  const grant = {
    schema: "sobol.provider-launch.v1", model: "inert", workerToken,
    intent: { ...thread, generation: 7, workOrderId, officeMcp: true,
      fixtureUrl: "http://127.0.0.1:42001/v1/chat/completions", credentialDigest: hash(workerToken) },
  };
  try {
    mkdirSync(runtime, { mode: 0o700 });
    writeFileSync(grantFile, JSON.stringify(grant), { mode: 0o600 });
    writeFileSync(join(runtime, "office-session-" + hash(nativeSessionId) + ".json"), JSON.stringify({
      nativeSessionId, order: workOrderId, generation: 7, instanceId: thread.providerInstanceId,
      threadId: thread.threadId, providerSessionId: "provider-runtime-A", mcpCredentialId: thread.providerSessionId,
      authorization: "Bearer " + token, nonce,
    }), { mode: 0o600 });
    const proof = nativeSessionId + "." + nonce;
    assert.deepEqual(resolveOfficeSession(thread, token, proof, dir), {
      nativeSessionId, workOrderId, providerSessionId: "provider-runtime-A", generation: 7,
    });
    for (const other of [{ ...thread, threadId: "thread-B" }, { ...thread, providerSessionId: "mcp-registry-B" },
      { ...thread, providerInstanceId: "instance-B" }]) {
      assert.equal(resolveOfficeSession(other, token, proof, dir), undefined);
    }
    assert.equal(resolveOfficeSession(thread, token, nativeSessionId + "." + hash("different"), dir), undefined);
    assert.equal(resolveOfficeSession(thread, "other-token", proof, dir), undefined);
    grant.intent.generation++;
    writeFileSync(grantFile, JSON.stringify(grant));
    assert.equal(resolveOfficeSession(thread, token, proof, dir), undefined);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
