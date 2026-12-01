import assert from "node:assert/strict";
import {execFileSync, spawnSync} from "node:child_process";
import {createHash, randomUUID} from "node:crypto";
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync, writeSync} from "node:fs";
import {createRequire} from "node:module";
import {tmpdir} from "node:os";
import {join, resolve} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {fileURLToPath, pathToFileURL} from "node:url";
import {inspect} from "node:util";
import {boundaryFixture} from "./concurrent-office.mjs";

const repo = fileURLToPath(new URL("../../../../../", import.meta.url));
const resolveProduct = createRequire(join(repo, "product/package.json"));
const load = name => import(pathToFileURL(resolveProduct.resolve(name)));
const native = name => import(pathToFileURL(join(repo, "product/apps/server/src/sobol", name + ".ts")));
const Effect = await load("effect/Effect");
const Sql = await load("effect/sql/SqlClient");
const NodeSqlite = await import(pathToFileURL(join(repo, "product/packages/shared/src/nodeSqliteClient.ts")));
const {stageOfficeInput} = await native("officeStageInput");
const {execute} = await native("orgRuntime");
const {observeOfficeFrames, readOfficeFrame} = await native("officeStream");
const {historicalOrgGraph, instanceId, runOrg} = await native("orgTime");
const owner = {channel:"office", sessionId:"owner"};
const sha = data => createHash("sha256").update(data).digest("hex");
const tables = ["sobol_org_events", "sobol_control_commits", "sobol_control_declared_effects", "sobol_control_input_imports"];

function request(fixture) {
  return {op:"control.stageInput", requestId:randomUUID(), scope:fixture.scope, expected:fixture.expected(),
    workOrderId:fixture.workOrderId, files:[{path:"public.txt", contentBase64:Buffer.from("public fixture\n").toString("base64"), executable:false}],
    declaredEffects:[{operationId:randomUUID(),actionDigest:"sha256:"+sha("fixture effect")} ]};
}

function writer(file) {
  const layer = NodeSqlite.layer({filename:file});
  return action => Effect.runPromise(Effect.provide(Effect.flatMap(Sql.SqlClient, action),layer));
}

function tuple(db, input, startRevision) {
  const branch = input.scope.branchId;
  const graph = runOrg(db, null, historicalOrgGraph(branch));
  const result = {
    revision:graph.at,
    events:db.prepare(`SELECT e.rev,e.kind,e.subject,e.value,v.body FROM sobol_org_events e LEFT JOIN sobol_org_versions v
      ON v.digest=e.value WHERE e.branch=? AND e.rev>? ORDER BY e.rev`).all(branch,startRevision),
    projection:[...graph.nodes.values()].filter(n=>n.kind==="workspace" || n.kind==="artifact").map(n=>({
      key:n.key, id:instanceId(graph.namespace,n.key), parent:instanceId(graph.namespace,n.parent), kind:n.kind, refs:n.refs
    })),
    journal:db.prepare("SELECT seq,branch,rev,operation_id,event_type,request,digest,operation FROM sobol_control_commits WHERE request=?").all(input.requestId),
    receipts:db.prepare("SELECT request,digest,response FROM sobol_control_input_imports WHERE request=?").all(input.requestId)
      .map(row=>({...row,response:JSON.parse(row.response)})),
    intents:db.prepare("SELECT order_id,token,action_digest,origin_commit FROM sobol_control_declared_effects WHERE order_id=?").all(input.workOrderId)
  };
  return result;
}

function visible(file,input,revision) {
  using db=new DatabaseSync(file,{readOnly:true});
  db.exec("BEGIN");
  return tuple(db,input,revision);
}

async function crashPoint(mode,file,saved) {
  const input=JSON.parse(readFileSync(saved));
  if(mode==="before-receipt"){
    const prepare=DatabaseSync.prototype.prepare;
    DatabaseSync.prototype.prepare=function(statement,...rest){
      if(/^INSERT INTO sobol_control_input_imports\b/i.test(statement.trim())){
        writeSync(3,"before-receipt\n");process.kill(process.pid,"SIGKILL");
      }
      return prepare.call(this,statement,...rest);
    };
  }
  const result=await writer(file)(sql=>stageOfficeInput(sql,"owner",input));
  if(mode==="before-ack"){
    writeSync(3,"before-ack "+sha(JSON.stringify(result))+"\n");
    process.kill(process.pid,"SIGKILL");
  }
  throw Error("selected SQLite crash point did not fire");
}

function interrupt(mode,file,saved) {
  const child=spawnSync(process.execPath,[fileURLToPath(import.meta.url),"--crash",mode,file,saved],
    {stdio:["ignore","pipe","pipe","pipe"],encoding:"utf8",timeout:10000});
  assert.ifError(child.error);
  assert.equal(child.signal,"SIGKILL",child.stderr);
  assert.equal(child.stdout,"","caller received a reply after an interrupted request");
  return {signal:child.signal,acknowledged:false,witness:child.output[3].trim()};
}

async function observeCase(directory, schedule) {
  const file=join(directory,"office.sqlite"), fixture=await boundaryFixture(file), {db,scope}=fixture;
  const run=writer(file), input=request(fixture), submit=()=>run(sql=>stageOfficeInput(sql,"owner",input));
  const base=input.expected.branchRevision, before=visible(file,input,base);
  try {
    if (schedule==="transaction") {
      const faults=[];
      for (const table of tables) {
        const marker="qualification_abort_"+table;
        db.exec("CREATE TRIGGER fixture_abort AFTER INSERT ON "+table+" BEGIN SELECT RAISE(ABORT,'"+marker+"'); END");
        let fault;
        try { await submit(); } catch(error) {
          // The independently read WAL must stay unchanged specifically after this SQLite trigger.
          fault=inspect(error,{depth:8}).includes(marker);
          if(!fault) throw error;
        } finally { db.exec("DROP TRIGGER fixture_abort"); }
        assert.equal(fault,true,"fault was not reached: "+table);
        faults.push({table,refusal:marker,visible:visible(file,input,base)});
      }
      const saved=join(directory,"request.json");writeFileSync(saved,JSON.stringify(input));
      const pre=interrupt("before-receipt",file,saved);
      pre.visible=visible(file,input,base);
      using reader=new DatabaseSync(file,{readOnly:true});
      reader.exec("BEGIN");
      const snapshot=tuple(reader,input,base);
      const post=interrupt("before-ack",file,saved), committed=visible(file,input,base);
      const snapshotAfter=tuple(reader,input,base);
      reader.exec("COMMIT");
      const retry=await submit();
      return {schedule,input,before,faults,pre,post,snapshot,snapshotAfter,reply:retry,committed,reopened:visible(file,input,base)};
    }
    const snapshot=fixture.snapshot(), cut=snapshot.readPoint.commitSeq;
    const opening={readPoint:snapshot.readPoint,orders:snapshot.data.items.map(x=>x.id)};
    const boundaries=[],read=(selector,start,cursor)=>run(sql=>sql.withTransaction(execute(sql,readOfficeFrame(owner,selector,start,cursor))));
    let reply,reads=0, fallbackArms=0;
    async function capture(selector,start,cursor) {
      if (++reads===1) {
        boundaries.push("registered");
        if(schedule==="before-capture") {reply=await submit();boundaries.push("committed");}
        const first=await read(selector,start,cursor);
        boundaries.push("captured");
        if(schedule==="after-capture") {reply=await submit();boundaries.push("committed");}
        return first;
      }
      return read(selector,start,cursor);
    }
    const stream=observeOfficeFrames({scope,afterCommitSeq:cut},capture);
    const normalTimer=globalThis.setTimeout;
    // Pass every timer through. An idle poll must not be needed to deliver the
    // notification emitted by the actual writer while the initial read was suspended.
    globalThis.setTimeout=function(...args){
      if(args[1]===250 || args[0]?.name==="signal")fallbackArms++;
      return normalTimer.apply(this,args);
    };
    const frames=[];
    try {
      frames.push((await stream.next()).value);
      if(schedule==="after-capture") frames.push((await stream.next()).value);
    } finally {await stream.return();globalThis.setTimeout=normalTimer;}
    return {schedule,input,before,cut,opening,boundaries,fallbackArms,frames,reply,committed:visible(file,input,base)};
  } finally {db.close();}
}

if(process.argv[2]==="--crash") await crashPoint(...process.argv.slice(3));
const output=resolve(process.argv[2]), temp=mkdtempSync(join(tmpdir(),"sobol-sqlite-cuts-"));
try {
  const git=(...args)=>execFileSync("git",["-C",repo,...args],{encoding:"utf8"}).trim();
  git("diff","--quiet","HEAD","--","product","platform/greenfield/qualification/handoff2/independent");
  const store=join(temp,"objects.git");
  mkdirSync(store,{mode:0o700});execFileSync("git",["init","--quiet","--bare",store]);process.env.SOBOL_ORG_GIT_DIR=store;
  const cases=[];
  for(const name of ["transaction","before-capture","after-capture"]){
    const dir=join(temp,name);mkdirSync(dir,{mode:0o700});cases.push(await observeCase(dir,name));
  }
  writeFileSync(output,JSON.stringify({format:"sobol.sqlite-boundaries.v1",source:git("rev-parse","HEAD"),productTree:git("rev-parse","HEAD:product"),
    observerSha256:sha(readFileSync(fileURLToPath(import.meta.url))),fixtureSha256:sha(readFileSync(new URL("./concurrent-office.mjs",import.meta.url))),
    node:sha(readFileSync(process.execPath)),cases})+"\n");
} finally {rmSync(temp,{recursive:true,force:true});}
