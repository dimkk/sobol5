import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { it } from "node:test";
import { hash, type Program } from "./officeAuthority.ts";
import { officeBudgetSchema } from "./officeBudgetSchema.ts";
import { officePhysicalSchema } from "./officePhysicalSchema.ts";
import { officePhysicalPriceSchema } from "./officePhysicalPriceSchema.ts";
import { officeUsageSchema } from "./officeUsageSchema.ts";
import { finishMeasuredInterruption, interruptedPhysicalTokens } from "./officeInterruptedUsage.ts";

function run<T>(db:DatabaseSync, program:Program<T>):T {
  let step=program.next();
  while (!step.done) step=program.next(db.prepare(step.value.sql).all(...step.value.params));
  return step.value;
}

function fixture() {
  const db=new DatabaseSync(":memory:");
  db.exec(`
    CREATE TABLE sobol_control_branches(branch TEXT PRIMARY KEY,generation INTEGER);
    CREATE TABLE sobol_control_activations(id TEXT PRIMARY KEY,branch TEXT,generation INTEGER);
    CREATE TABLE sobol_control_native_orders(thread TEXT PRIMARY KEY,activation TEXT,run TEXT,attempt TEXT,
      native_session TEXT,order_id TEXT,order_key TEXT,model TEXT,model_id TEXT,settled INTEGER,usage_problem TEXT);
    CREATE TABLE orchestration_v2_projection_runs(run_id TEXT,thread_id TEXT,status TEXT);
    CREATE TABLE orchestration_v2_projection_run_attempts(attempt_id TEXT,run_id TEXT,thread_id TEXT,status TEXT);
    CREATE TABLE orchestration_v2_projection_provider_turns(thread_id TEXT,run_attempt_id TEXT,status TEXT,payload_json TEXT);
    INSERT INTO orchestration_v2_projection_provider_turns VALUES('worker','turn','interrupted','{}');
    CREATE TABLE sobol_control_authority(singleton INTEGER,policy INTEGER);
    CREATE TABLE sobol_control_native_observations(seq INTEGER,thread TEXT,digest TEXT);
    INSERT INTO sobol_control_authority VALUES(1,7);
    INSERT INTO sobol_control_branches VALUES('branch',3);
    INSERT INTO sobol_control_activations VALUES('activation','branch',1);
    INSERT INTO sobol_control_native_orders VALUES('worker','activation','run','turn','ses_root','work','key','model','price',0,NULL);
    INSERT INTO orchestration_v2_projection_runs VALUES('run','worker','interrupted');
    INSERT INTO orchestration_v2_projection_run_attempts VALUES('turn','run','worker','interrupted');`);
  // Use the product's charge, price and immutable evidence layouts.
  for (const schema of [officeBudgetSchema.at(-1)!,...officePhysicalSchema.slice(0,2),...officePhysicalPriceSchema,...officeUsageSchema]) db.exec(schema);
  db.prepare("INSERT INTO sobol_control_native_grants VALUES('worker','turn',?,NULL)").run("0".repeat(64));
  return db;
}

function addRequest(db:DatabaseSync,id:string, session:string, options:{
    measured?:boolean, receipt?:boolean, price?:boolean, order?:string, generation?:number, paidUnits?:number, work?:string,
    rates?:[number,number], tokens?:[number,number], wall?:number|null
}={}) {
  const {measured=true,receipt=true,price=true,order="work",generation=2,work="key",rates=[1,4],tokens=[2,3],wall=null}=options;
  const budget=(units:number,tokens:number,wall:number|null)=>JSON.stringify({money:{currency:"XTS",minorUnits:units},tokens,wallTimeMs:wall});
  const hold=budget(10*rates[0]+5*rates[1],15,wall===null?null:300);
  const used=budget(options.paidUnits??(tokens[0]*rates[0]+tokens[1]*rates[1]),tokens[0]+tokens[1],wall);
  db.prepare("INSERT INTO sobol_control_charges VALUES(?,'branch','wallet',?,0,?)").run(id,hold,measured?JSON.stringify(tokens):null);
  db.prepare(`INSERT INTO sobol_control_native_physical VALUES(?,'turn',?,?,'logical',?,'model',
    'http://127.0.0.1/','primary',?,10,5,300)`).run(id,order,generation,session,"f".repeat(64));
  if(price) db.prepare("INSERT INTO sobol_control_native_prices VALUES(?,'price',?,?)").run(id,...rates);
  const journal=db.prepare(`INSERT INTO sobol_control_charge_evidence
     SELECT 'branch',COALESCE(MAX(rev),0)+1,?,?,'wallet',?,'[]',? FROM sobol_control_charge_evidence`);
  journal.run(id,"reserve",work,hold);
  if(measured && receipt) journal.run(id,"settle",work,used);
}

it("finalizes exactly the paid terminal root and subordinate requests once",()=>{
  using db=fixture();
  addRequest(db,"call1","ses_root",{rates:[0,0],wall:23});
  addRequest(db,"call2","ses_child",{tokens:[6,1]});
  assert.equal(run(db,interruptedPhysicalTokens("worker")),12);
  // The same terminal observation has already been committed by the native writer.
  const body={state:"paused",thread:"worker",modelId:"price",nativeSession:"ses_root",tokens:12,
      run:"run",attempt:"turn",workOrder:"work"};
  db.prepare("INSERT INTO sobol_control_native_observations VALUES(1,'worker',?)").run("sha256:"+hash(body));
  assert.equal(run(db,finishMeasuredInterruption("worker")),true);
  assert.equal(run(db,finishMeasuredInterruption("worker")),false);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_charge_evidence").get()?.n,4);
});

function partialUsage(db:DatabaseSync, report:Record<string,unknown>, status="interrupted") {
  const usage={usageScope:"main_agent",usageStatus:"partial",hasSubagents:false,...report};
  db.prepare("INSERT INTO orchestration_v2_projection_provider_turns VALUES('worker','turn',?,?)")
    .run(status,JSON.stringify({turnTokenUsage:usage}));
}

it("compares known interrupted usage against each paid physical token dimension",()=>{
  using db=fixture();
  addRequest(db,"first","ses_root");
  addRequest(db,"second","ses_child",{tokens:[6,1]});
  partialUsage(db,{inputTokens:3,outputTokens:1,cachedInputTokens:2,reasoningTokens:1,
    otherUsage:{inputTokens:2,outputTokens:2},hasSubagents:true});
  partialUsage(db,{usageStatus:"unavailable"});
  partialUsage(db,{inputTokens:300,outputTokens:40,localCommand:true,hasSubagents:true,
    otherUsage:{inputTokens:3,outputTokens:1}});
  assert.equal(run(db,interruptedPhysicalTokens("worker")),12);
});

const counterexamples:Record<string,(db:DatabaseSync)=>void>={
  "partial provider input exceeding paid input":db=>partialUsage(db,{inputTokens:3,outputTokens:0}),
  "partial provider output exceeding paid output":db=>partialUsage(db,{inputTokens:0,outputTokens:4}),
  "several partial reports exceeding paid input":db=>{partialUsage(db,{inputTokens:1});partialUsage(db,{inputTokens:2});},
  "subordinate partial output exceeding paid output":db=>partialUsage(db,{outputTokens:1,otherUsage:{inputTokens:0,outputTokens:3},hasSubagents:true}),
  "invalid partial token count":db=>partialUsage(db,{inputTokens:-1}),
  "cache-only lower bound exceeding paid input":db=>partialUsage(db,{cachedInputTokens:2,cacheCreationTokens:1}),
  "explicit total smaller than reasoning subset":db=>partialUsage(db,{outputTokens:1,reasoningTokens:2}),
  "invalid subordinate partial format":db=>partialUsage(db,{otherUsage:{inputTokens:1}}),
  "local command with separately measured unpaid subordinate work":db=>partialUsage(db,{
    inputTokens:0,outputTokens:0,localCommand:true,hasSubagents:true,otherUsage:{inputTokens:34,outputTokens:10}}),
  "invalid local command discriminator":db=>partialUsage(db,{localCommand:"true",inputTokens:3}),
  "malformed provider JSON":db=>db.exec("UPDATE orchestration_v2_projection_provider_turns SET payload_json='{'"),
  "unknown partial scope":db=>partialUsage(db,{usageScope:"unknown"}),
  "still-running provider turn":db=>partialUsage(db,{},"running"),
  "missing provider turns":db=>db.exec("DELETE FROM orchestration_v2_projection_provider_turns"),
  "unsettled physical liability":db=>addRequest(db,"second","ses_root",{measured:false}),
  "missing settlement receipt":db=>addRequest(db,"second","ses_root",{receipt:false}),
  "missing frozen price":db=>addRequest(db,"second","ses_root",{price:false}),
  "another order":db=>addRequest(db,"second","ses_root",{order:"sibling"}),
  "another generation":db=>addRequest(db,"second","ses_root",{generation:3}),
  "another ledger work scope":db=>addRequest(db,"second","ses_root",{work:"sibling"}),
  "inconsistent tariff payment":db=>addRequest(db,"second","ses_root",{paidUnits:0}),
  "reported beyond reservation":db=>addRequest(db,"second","ses_root",{tokens:[3,6]}),
  "wall usage beyond reservation":db=>addRequest(db,"second","ses_root",{wall:301}),
  "unknown legacy advance":db=>db.exec("INSERT INTO sobol_control_charges VALUES('turn','branch','wallet','{}',0,NULL)"),
  "unattributed open advance in same branch":db=>db.exec("INSERT INTO sobol_control_charges VALUES('unknown','branch','wallet','{}',0,NULL)"),
  "unresolved prior reconciliation":db=>db.exec("UPDATE sobol_control_native_orders SET usage_problem='OUTCOME_UNKNOWN'"),
  "another attempt":db=>db.exec("UPDATE sobol_control_native_orders SET attempt='another'"),
  "missing root session":db=>db.exec("UPDATE sobol_control_native_orders SET native_session='ses_other'"),
  "complete authoritative aggregate needs its own reconciliation":db=>db.exec(`UPDATE orchestration_v2_projection_provider_turns
    SET payload_json='{"turnTokenUsage":{"usageStatus":"complete","inputTokens":255,"outputTokens":23}}'`),
  "unknown aggregate format":db=>db.exec(`UPDATE orchestration_v2_projection_provider_turns SET payload_json='{"turnTokenUsage":{"state":"missing"}}'`),
  "live run":db=>db.exec("UPDATE orchestration_v2_projection_runs SET status='running'"),
  "live run attempt":db=>db.exec("UPDATE orchestration_v2_projection_run_attempts SET status='running'"),
  "missing historical run projections":db=>db.exec("DROP TABLE orchestration_v2_projection_runs"),
  "missing historical attempts":db=>db.exec("DROP TABLE orchestration_v2_projection_run_attempts"),
  "missing historical provider turns":db=>db.exec("DROP TABLE orchestration_v2_projection_provider_turns"),
  "ordinary settlement without provider turns":db=>db.exec("UPDATE orchestration_v2_projection_runs SET status='running'; DROP TABLE orchestration_v2_projection_provider_turns"),
  "legacy schema":db=>db.exec("DROP TABLE sobol_control_charge_evidence"),
};
for (const [name,change] of Object.entries(counterexamples)) it("preserves hold for "+name,()=>{
  using db=fixture();
  addRequest(db,"first","ses_root");
  change(db);
  assert.equal(run(db,finishMeasuredInterruption("worker")),false);
  assert.equal(db.prepare("SELECT settled FROM sobol_control_native_orders").get()?.settled,0);
});

function refusedFixture() {
  const db=fixture();
  db.exec(`
    ALTER TABLE sobol_control_native_orders ADD COLUMN instance TEXT DEFAULT 'opencode';
    ALTER TABLE sobol_control_native_orders ADD COLUMN provider_thread TEXT DEFAULT 'pt';
    UPDATE orchestration_v2_projection_runs SET status='failed';
    UPDATE orchestration_v2_projection_run_attempts SET status='failed';
    DELETE FROM orchestration_v2_projection_provider_turns;
    ALTER TABLE orchestration_v2_projection_provider_turns ADD COLUMN provider_thread_id TEXT DEFAULT 'pt';
    ALTER TABLE orchestration_v2_projection_provider_turns ADD COLUMN provider_turn_id TEXT DEFAULT 'turn-id';
    CREATE TABLE orchestration_v2_projection_turn_items(thread_id,run_id,provider_thread_id,provider_turn_id,type,status,payload_json);
    INSERT INTO orchestration_v2_projection_turn_items VALUES('worker','run','pt','turn-id','error','failed',
      '{"failure":{"class":"provider_error","message":"Native model admission: reserve was refused"}}');
  `);
  db.prepare("INSERT INTO orchestration_v2_projection_provider_turns(thread_id,run_attempt_id,status,payload_json) VALUES('worker','turn','failed',?)")
    .run(JSON.stringify({turnTokenUsage:{usageScope:"main_agent",usageStatus:"partial",models:["model"],
      hasSubagents:false,inputTokens:2,outputTokens:3}}));
  addRequest(db,"paid","ses_root",{rates:[0,0],wall:28});
  return db;
}

it("reconciles an OpenCode reserve refusal once without converting failure to a pause or success",()=>{
  using db=refusedFixture();
  const body={state:"failed",thread:"worker",modelId:"price",nativeSession:"ses_root",tokens:5,
    run:"run",attempt:"turn",workOrder:"work"};
  db.prepare("INSERT INTO sobol_control_native_observations VALUES(1,'worker',?)").run("sha256:"+hash(body));
  assert.equal(run(db,interruptedPhysicalTokens("worker")),null);
  assert.equal(run(db,finishMeasuredInterruption("worker","failed")),true);
  assert.equal(run(db,finishMeasuredInterruption("worker","failed")),false);
  assert.equal(db.prepare("SELECT COUNT(*) AS n FROM sobol_control_charge_evidence").get()?.n,2);
});

for (const [condition,sql] of Object.entries({
  "a different error":"UPDATE orchestration_v2_projection_turn_items SET payload_json='{}'",
  "an unbound error":"UPDATE orchestration_v2_projection_turn_items SET provider_turn_id='wrong'",
  "a different provider":"UPDATE sobol_control_native_orders SET instance='sobol-hermes'",
  "a missing error":"DELETE FROM orchestration_v2_projection_turn_items",
  "a running attempt":"UPDATE orchestration_v2_projection_run_attempts SET status='running'",
  "a different model":"UPDATE orchestration_v2_projection_provider_turns SET payload_json=json_set(payload_json,'$.turnTokenUsage.models[0]','other')",
  "undercounted input":"UPDATE orchestration_v2_projection_provider_turns SET payload_json=json_set(payload_json,'$.turnTokenUsage.inputTokens',1)",
  "missing counters":"UPDATE orchestration_v2_projection_provider_turns SET payload_json='{}'",
  "an ambiguous turn":"INSERT INTO orchestration_v2_projection_provider_turns SELECT * FROM orchestration_v2_projection_provider_turns",
  "a charge problem":"UPDATE sobol_control_native_orders SET usage_problem='OUTCOME_UNKNOWN'",
  "an unresolved charge":"",
})) it("refuses failed-turn reconciliation with "+condition,()=>{
  using db=refusedFixture();
  if (sql) db.exec(sql); else addRequest(db,"pending","ses_root",{measured:false});
  assert.equal(run(db,finishMeasuredInterruption("worker","failed")),false);
  assert.equal(db.prepare("SELECT settled FROM sobol_control_native_orders").get()?.settled,0);
});
