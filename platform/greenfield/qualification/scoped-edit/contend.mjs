/** Independent scoped-line admission and worker CAS controls for a prepared candidate. */
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { chmodSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath, pathToFileURL } from "node:url";

const [t3Arg, ocArg, mode, db, ordinal] = process.argv.slice(2);
const t3 = resolve(t3Arg), oc = resolve(ocArg);
const dir = join(t3, "apps/server/src/sobol");
const load = (path) => import(pathToFileURL(path));
const native = (name) => load(join(dir, name));
const sha = (value) => createHash("sha256").update(value).digest("hex");
const old = "const count = 0;";
const source = sha(old + "\n");

async function attempt() {
  const require = createRequire(join(dir, "admission.ts"));
  const Effect = await load(require.resolve("effect/Effect"));
  const { SqlClient } = await load(require.resolve("effect/sql/SqlClient"));
  const sqlite = await load(join(t3,"packages/shared/src/nodeSqliteClient.ts"));
  const { admit, bindTurn } = await native("admission.ts");
  const { intent, setup, turn, token } = await native("admissionTestFixture.ts");
  const { lineGrant } = await native("scopedLineEdit.ts");
  const migration = (await load(join(dir,"../persistence/Migrations/134_SobolScopedLineEdit.ts"))).default;
  return Effect.runPromise(Effect.gen(function* () {
    if (mode === "seed") {
      const sql = yield* setup;
      yield* migration;
      yield* sql.withTransaction(bindTurn(sql,{...intent,allowedCommands:[lineGrant(source,old)]},turn,12));
      return "seed";
    }
    assert.equal(mode, "attempt");
    const sql = yield* SqlClient;
    const accepted = yield* Effect.isSuccess(admit(sql,"Bearer "+token,{
      workOrderId:intent.workOrderId,generation:1,sessionID:turn.sessionID,tool:"replaceLine",
      invocationId:"independent-"+ordinal,input:{oldLine:old,newLine:"const count = "+ordinal+";"},
    }));
    return accepted ? "accepted" : "denied";
  }).pipe(Effect.provide(sqlite.layer({ filename:db }))));
}

function child(args) {
  const p = spawn(process.execPath,[fileURLToPath(import.meta.url),t3,oc,...args],{stdio:["ignore","pipe","inherit"]});
  return new Promise((done,reject) => {
    let output = "";
    p.stdout.on("data",(data) => { output += data; });
    p.on("error",reject);
    p.on("close",(code) => code === 0 ? done(output.trim()) : reject(new Error("native contender failed")));
  });
}

async function verifyWorker(folder) {
  const { workerEdit } = await load(join(oc,"packages/core/src/plugin/sobol-line-edit.ts"));
  const file = join(folder,"app.mjs");
  const first = Buffer.from("\uFEFF  let answer = 1;\r\nconst note = 'prior';\r\n");
  const retained = Buffer.from(first.toString().replace("prior","independently accepted"));
  const line = "let answer = 1;", next = "let answer = 2;";
  const run = (anchor) => execFileSync(process.execPath,["--input-type=module","-e",workerEdit,"--",anchor,line,next],
    {cwd:folder,encoding:"utf8",stdio:["ignore","pipe","pipe"]});
  writeFileSync(file,retained);
  chmodSync(file,0o640);
  assert.throws(() => run(sha(first)));
  assert.deepEqual(readFileSync(file),retained);
  const updated = Buffer.from(retained.toString().replace(line,next));
  assert.deepEqual(JSON.parse(run(sha(retained))),{replacedLines:1,inputSha256:sha(retained),outputSha256:sha(updated)});
  assert.deepEqual(readFileSync(file),updated);
  assert.equal(statSync(file).mode & 0o777,0o640);
  assert.throws(() => run(sha(retained)));
  assert.deepEqual(readFileSync(file),updated);
}

if (mode) {
  console.log(await attempt());
} else {
  const folder = mkdtempSync(join(tmpdir(),"sobol-immutable-line-"));
  try {
    const database = join(folder,"state.sqlite"), count = 6;
    assert.equal(await child(["seed",database]),"seed");
    const attempts = await Promise.all(Array.from({length:count},(_,i) => child(["attempt",database,String(i+1)])));
    assert.deepEqual(attempts.sort(),["accepted",...Array(count-1).fill("denied")]);
    const { verifyFile } = await native("verifyHistory.ts");
    assert.equal(verifyFile(database).tools,1);
    const audit = new DatabaseSync(database,{readOnly:true});
    try {
      const facts = audit.prepare("SELECT body,source_digest FROM sobol_scoped_line_edits").all();
      assert.equal(facts.length,1);
      assert.equal(facts[0].source_digest,source);
      const result = JSON.parse(facts[0].body);
      assert.equal(result.newLine,"const count = "+result.invocationId.slice("independent-".length)+";");
      assert.equal(audit.prepare("SELECT COUNT(*) n FROM sobol_tool_reservations").get().n,1);
    } finally { audit.close(); }
    await verifyWorker(folder);
    console.log(JSON.stringify({scope:"scoped-editor-native-contention",physicalContenders:count,
      reservations:1,retainedFacts:1,workerStaleRetryRejected:true,unrelatedBytesAndModePreserved:true}));
  } finally { rmSync(folder,{recursive:true,force:true}); }
}
