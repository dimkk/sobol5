// Exercise the canonical mutation encoder and the native writer in a disposable SQLite database.
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { pathToFileURL } from "node:url";

const repo = resolve(process.argv[2]);
const local = path => import(pathToFileURL(join(repo, path)));
const sobol = module => local("product/apps/server/src/sobol/" + module + ".ts");
const { canonicalSobolIntent, sobolOperation } = await local("product/packages/contracts/src/sobol-office/index.ts");
const { officeProgram } = await sobol("officeProgram");
const { runOrg } = await sobol("orgTime");
const root = mkdtempSync(join(tmpdir(), "sobol-intent-"));
const filename = join(root, "state.sqlite");
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const git = ref => execFileSync("git", ["-C", repo, "rev-parse", ref], { encoding: "utf8" }).trim();
const fixture = readFileSync(join(repo, "platform/greenfield/qualification/handoff2/contracts/fixtures/requests.valid.json"));
const codec = (operation, input) => Buffer.from(canonicalSobolIntent(operation, input)).toString("utf8");

function reverseKeys(value) {
  if (Array.isArray(value)) return value.map(reverseKeys);
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(Object.entries(value).reverse().map(([k, v]) => [k, reverseKeys(v)]));
}

let db;
function invoke(channel, operation, input) {
  db.exec("BEGIN");
  try {
    const result = runOrg(db, null, officeProgram({channel, sessionId:"unit-fixture"}, operation, input));
    db.exec("COMMIT");
    return result;
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
}

try {
  const vectors = JSON.parse(fixture).filter(v => sobolOperation(v.payload.operation)?.kind === "mutation");
  const encoded = vectors.map(({name, payload: {operation, input}}) => ({
    name, operation, canonical:codec(operation,input), permuted:codec(operation,reverseKeys(input))
  }));
  db = new DatabaseSync(filename);
  db.exec("PRAGMA foreign_keys=ON; PRAGMA journal_mode=WAL");
  for (const [module, field] of [["orgSchema","orgSchema"],["officeSchema","officeSchema"],["officeBranchSchema","officeBranchSchema"],
                                 ["officeNativeHistory","nativeHistorySchema"],["officeBudgetSchema","officeBudgetSchema"],["officeUsageSchema","officeUsageSchema"]]) {
    for (const statement of (await sobol(module))[field]) db.exec(statement);
  }
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES ('unit-fixture','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
  // A synthetic owner is appropriate at this unit boundary. The installed MCP suites verify actual session issuance.
  const operation = "organization.create";
  const boot = vectors.find(v => v.payload.operation === operation).payload.input;
  const input = {...boot, expected:{policyRevision:1}};
  const changed = {...input, args:{...input.args, name:input.args.name+" / changed"}};
  const table = () => db.prepare("SELECT request,digest,operation_id AS operationId,receipt FROM sobol_control_commits ORDER BY seq")
    .all().map(row=>({...row,receipt:JSON.parse(row.receipt)}));
  const committed=invoke("office",operation,input), before=table();
  db.close();
  db=new DatabaseSync(filename);
  const retry=invoke("mcp",operation,reverseKeys(input));
  const conflict=invoke("mcp",operation,changed);
  const lookup=invoke("office","operation.get",{scope:committed.resultRef.scope,readPoint:{mode:"live"},args:{requestId:input.requestId}});
  console.log(JSON.stringify({
    format:"sobol.native-command-intents.v1",source:git("HEAD"),productTree:git("HEAD:product"),
    fixtureSha256:sha(fixture),node:sha(readFileSync(process.execPath)),encoded,
    writer:{input,changed,canonical:codec(operation,input),changedCanonical:codec(operation,changed),
            submittedChannels:["office","mcp","mcp"],committed,retry,conflict,lookup,before,after:table(),
            branchCount:db.prepare("SELECT count(*) AS n FROM sobol_org_branches").get().n}
  }));
} finally {
  if (db?.isOpen) db.close();
  rmSync(root,{recursive:true,force:true});
}
