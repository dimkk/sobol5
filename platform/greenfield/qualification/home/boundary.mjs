import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [candidate, database] = process.argv.slice(2);
const dir = join(resolve(candidate), "apps/server/src/sobol");
const load = (name) => import(pathToFileURL(join(dir, name)));
const require = createRequire(join(dir, "admission.ts"));
const Effect = await import(pathToFileURL(require.resolve("effect/Effect")));
const NodeSqlite = await import(pathToFileURL(join(resolve(candidate),"packages/shared/src/nodeSqliteClient.ts")));
const { SqlClient } = await import(pathToFileURL(require.resolve("effect/sql/SqlClient")));
const { activeModel, portablePrompt } = await load("orgRuntime.ts");
const { readProviderIntent } = await load("intent.ts");
const spec = JSON.parse(readFileSync(0, "utf8"));
const outcome = await Effect.runPromise(Effect.gen(function* () {
  const sql = yield* SqlClient;
  const intent = readProviderIntent(spec.provider);
  const admission = Effect.gen(function* () {
    yield* activeModel(sql, intent.workOrderId, "sobol-fixture/" + spec.model, intent);
    return yield* portablePrompt(sql, intent);
  });
  return yield* Effect.match(admission, { onFailure: () => ({status:"hold"}), onSuccess: (prompt) => ({status:"ready",prompt}) });
}).pipe(Effect.scoped, Effect.provide(NodeSqlite.layer({ filename: database }))));
assert.ok(["hold","ready"].includes(outcome.status));
console.log(JSON.stringify(outcome));
