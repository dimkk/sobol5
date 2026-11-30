// Run with the pinned Node 26 toolchain and the prepared T3 source tree.
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

if (process.argv.length !== 3) throw new Error("Usage: node verify-upgrade.mjs PREPARED_T3");
const server = resolve(process.argv[2], "apps/server");
const local = createRequire(resolve(server, "package.json"));
const module = (path) => import(pathToFileURL(path).href);
const [NodeSqliteClient, Effect, { default: localModelMigration }, { admit, bindTurn },
       { intent, setup, token, turn }, { localModel, localRepairModel }, {default: strongerMigration}] = await Promise.all([
  module(resolve(server,"../../packages/shared/src/nodeSqliteClient.ts")), module(local.resolve("effect/Effect")),
  module(resolve(server,"src/persistence/Migrations/129_SobolLocalModel.ts")),
  module(resolve(server,"src/sobol/admission.ts")), module(resolve(server,"src/sobol/admissionTestFixture.ts")),
  module(resolve(server,"src/sobol/fixturePolicyV1.ts")),
  module(resolve(server,"src/persistence/Migrations/136_SobolLocalRepairModel.ts")),
]);
const old = process.env.SOBOL_LOCAL_MODEL;
const oldGrants = process.env.SOBOL_ORG_GRANTS_DIR;
delete process.env.SOBOL_ORG_GRANTS_DIR;
const oldScope = process.env.SOBOL_SCOPED_LINE_EDIT;
delete process.env.SOBOL_SCOPED_LINE_EDIT;
  delete process.env.SOBOL_LOCAL_MODEL;
  try {
    await Effect.runPromise(
      Effect.gen(function* () {
        const sql = yield* setup;
        yield* sql.withTransaction(bindTurn(sql, {...intent,maxModelAttempts:3}, turn, 8));
        const msg = {
          workOrderId: intent.workOrderId, generation: 1, sessionID: turn.sessionID,
          logicalID: randomUUID(), attemptID: randomUUID(), requestKind: "primary",
          url: intent.fixtureUrl, bodyDigest: "f".repeat(64), model: "inert",
        };
        const send = (body) => admit(sql, "Bearer " + token, body);
        assert.equal((yield* send({ ...msg, kind: "model.reserve" })).allowed, true);
        const events = () => sql`SELECT event_id,stream_version,payload_json FROM orchestration_events ORDER BY sequence`;
        const previous = yield* events();
        yield* sql.withTransaction(localModelMigration);
        assert.deepEqual(yield* events(), previous);
        assert.equal((yield* send({ ...msg, kind: "model.settle", inputTokens: 8, outputTokens: 2 })).allowed, true);
        const real = { ...msg, attemptID: randomUUID(), logicalID: randomUUID(), model: localModel };
        const reserve = { ...real, kind: "model.reserve" };
        assert.equal((yield* send(reserve)).allowed, false);
        yield* sql`UPDATE orchestration_v2_projection_runs SET payload_json=json_set(payload_json,'$.modelSelection.model',${"sobol-local/" + localModel})`;
        assert.equal((yield* send(reserve)).allowed, false);
        process.env.SOBOL_LOCAL_MODEL = localModel;
        assert.equal((yield* send(reserve)).allowed, true);

        assert.equal((yield* send({ ...real, kind: "model.settle", inputTokens: 23, outputTokens: 11 })).allowed, true);
        const oldEvents = yield* events();
        const oldLedger = yield* sql`SELECT * FROM sobol_model_attempts ORDER BY rowid`;
        yield* sql.withTransaction(strongerMigration);
        assert.deepEqual(yield* events(),oldEvents);
        assert.deepEqual(yield* sql`SELECT * FROM sobol_model_attempts ORDER BY rowid`,oldLedger);
        const larger = {...reserve, model:localRepairModel, attemptID:randomUUID(), logicalID:randomUUID()};
        yield* sql`UPDATE orchestration_v2_projection_runs SET payload_json=json_set(payload_json,'$.modelSelection.model',${"sobol-local/" + localRepairModel})`;
        assert.equal((yield* send(larger)).allowed,false);
        process.env.SOBOL_LOCAL_MODEL=localRepairModel;
        assert.equal((yield* send(larger)).allowed,false);
        process.env.SOBOL_SCOPED_LINE_EDIT="1";
        process.env.SOBOL_ORG_GRANTS_DIR="/private-organization-grants";
        assert.equal((yield* send(larger)).allowed,false);
        delete process.env.SOBOL_ORG_GRANTS_DIR;
        assert.equal((yield* send(larger)).allowed,true);
        assert.equal((yield* send({...larger,attemptID:randomUUID()})).allowed,false);
        assert.equal((yield* send({...larger,kind:"model.settle",inputTokens:44,outputTokens:13})).allowed,true);
        const rows = yield* sql`SELECT model,pricing_profile,state FROM sobol_model_attempts ORDER BY rowid`;
        assert.deepEqual(rows.map(r => [r.model, r.pricing_profile, r.state]), [
          ["inert", "local-inert-v1", "settled"], [localModel, "local-open-weight-v1", "settled"],
          [localRepairModel, "local-open-weight-v1", "settled"],
        ]);
        assert.equal((yield* events()).length, previous.length + 5);
      }).pipe(Effect.provide(NodeSqliteClient.layer({ filename: ":memory:" }))),
    );
  } finally {
    if (oldGrants === undefined) delete process.env.SOBOL_ORG_GRANTS_DIR; else process.env.SOBOL_ORG_GRANTS_DIR=oldGrants;
    if (oldScope === undefined) delete process.env.SOBOL_SCOPED_LINE_EDIT; else process.env.SOBOL_SCOPED_LINE_EDIT=oldScope;
    if (old === undefined) delete process.env.SOBOL_LOCAL_MODEL;
    else process.env.SOBOL_LOCAL_MODEL = old;
  }
console.log(JSON.stringify({upgrade:"passed",originalLedgerRows:1,originalFactsPreserved:true,
  legacySettlement:true,openWeightSettlement:true,separateScoped4bSelectionAndSettlement:true,organizationalGrantDirectoryDeniedStandalone4b:true,ungrantedModelRejected:true,overQuotaRejected:true}));
