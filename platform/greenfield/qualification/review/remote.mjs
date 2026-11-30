import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { appendFileSync, mkdirSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const transport = join(root, "ops/organization/portable.py");
const [op, candidate, wire, last] = process.argv.slice(2);
const t3 = resolve(candidate);
function anchor() {
  const names = readdirSync(wire).sort();
  assert.deepEqual(names, ["bundle.json", "control.json", "public.pem"]);
  const hash = (data) => createHash("sha256").update(data).digest("hex");
  return hash(JSON.stringify(names.map((name) => [name, hash(readFileSync(join(wire, name)))])));
}
if (op === "send") {
  const test = spawnSync(process.execPath, ["--test", "apps/server/src/sobol/review.test.ts"], {
    cwd: t3, stdio: "inherit", env: { ...process.env, SOBOL_REVIEW_EXPORT_DIR: resolve(wire),
                                     SOBOL_REVIEW_PORTABLE_TOOL: transport },
  });
  assert.equal(test.status, 0, "source signed result was not qualified");
  const digest = anchor();
  if (process.env.GITHUB_OUTPUT) appendFileSync(process.env.GITHUB_OUTPUT, "anchor=" + digest + "\n");
  console.log(JSON.stringify({ result: "exported", anchor: digest }));
} else if (op === "receive") {
  assert.equal(anchor(), process.env.SOBOL_EXPECT_REVIEW_PACKAGE, "separately retained package anchor disagrees");
  mkdirSync(last, { mode: 0o700 });
  const { receiveReview } = await import(pathToFileURL(join(t3, "apps/server/src/sobol/reviewReattestChecks.ts")));
  // The receiving T3 resolves grants and pins from its independently populated bare store.
  // The source service and its environment do not exist on this runner.
  process.env.SOBOL_ORG_GIT_DIR = join(resolve(last), "receiver.git");
  const result = await receiveReview(resolve(wire), transport, resolve(last));
  console.log(JSON.stringify(result));
} else {
  throw new Error("expected send or receive");
}
