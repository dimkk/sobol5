import assert from "node:assert/strict";
import { createHash, createPublicKey, verify } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import * as Schema from "effect/Schema";
import { OpenCodeSettings } from "../../settings.ts";
import { officeMcpRegistration } from "./sobolOfficeConnection.ts";
import { newOfficePhysicalChannel } from "./officePhysicalSession.ts";

test("owned process signs the exact funding class and requires the managed native handler", () => {
  const channel = newOfficePhysicalChannel();
  try {
    const grant = { bearer: "a".repeat(64), workOrderId: "order", generation: 2, model: "p/m",
      endpoint: "http://127.0.0.1:8080/api/sobol/v1/admit", turnAttempt: "run-attempt" };
    assert.throws(() => channel.bind("session", grant), /did not advertise/);
    writeFileSync(join(channel.env.SOBOL_NATIVE_ADMISSION_DIR, "ready.json"), JSON.stringify({protocol:"sobol.native-physical.v1"}));
    channel.bind("session", {...grant,officeMcpServer:"t3-code-bound-thread"});
    const name = "session-" + createHash("sha256").update("session").digest("hex") + ".json";
    const record = JSON.parse(readFileSync(join(channel.env.SOBOL_NATIVE_ADMISSION_DIR,name),"utf8"));
    const pub = createPublicKey({key:Buffer.from(channel.env.SOBOL_NATIVE_ADMISSION_PUBLIC_KEY,"base64"),type:"spki",format:"der"});
    assert.equal(JSON.parse(record.body).rootSession,"session");
    assert.equal(JSON.parse(record.body).officeMcpServer,"t3-code-bound-thread");
    assert.equal(verify(null,Buffer.from(record.body),pub,Buffer.from(record.signature,"base64")),true);
    assert.equal(verify(null,Buffer.from(record.body.replace("managed","ordinary")),pub,Buffer.from(record.signature,"base64")),false);
    assert.throws(() => channel.bind("session"), /funding class changed/);
    channel.bind("other");
    assert.throws(() => channel.bind("other",grant), /funding class changed/);
  } finally { channel.close(); }
});


test("stock Code Mode changes only the presentation of an issued worker MCP registration", () => {
  const endpoint = "http://127.0.0.1:4400/mcp";
  const credential = "test-only";
  const grant = { bearer: "synthetic", workOrderId: "synthetic-order", generation: 1 };
  const ordinary = { type: "remote", url: endpoint, headers: { Authorization: credential }, oauth: false };
  for (const requested of [false, true]) {
    assert.deepEqual(officeMcpRegistration(endpoint, credential, undefined, requested), ordinary);
    for (const producer of [{ ...grant, managedWorkPlan: true as const }, { ...grant, workerCapture: true as const }]) {
      assert.deepEqual(officeMcpRegistration(endpoint, credential, producer, requested), { ...ordinary, codemode: false });
    }
    const selected = Schema.decodeSync(OpenCodeSettings)({ managedOfficeCodeMode: requested });
    assert.deepEqual(officeMcpRegistration(endpoint, credential, grant, selected.managedOfficeCodeMode === true), {
      ...ordinary, codemode: requested,
    });
  }
  const legacy = Schema.decodeSync(OpenCodeSettings)({});
  assert.equal(officeMcpRegistration(endpoint, credential, grant, legacy.managedOfficeCodeMode === true).codemode, false);
  assert.throws(() => Schema.decodeUnknownSync(OpenCodeSettings)({ managedOfficeCodeMode: "true" }));
});
