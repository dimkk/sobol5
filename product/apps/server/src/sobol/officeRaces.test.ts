import assert from "node:assert/strict";
import {createHash,randomUUID} from "node:crypto";
import {once} from "node:events";
import {mkdtempSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {test} from "node:test";
import {Worker,isMainThread,parentPort,workerData} from "node:worker_threads";
import {parseSobolOutput,type SobolOperation,type SobolOutput} from "@t3tools/contracts/sobol-office";
import {officeBranchSchema} from "./officeBranchSchema.ts";
import {officeBudgetSchema} from "./officeBudgetSchema.ts";
import {nativeHistorySchema} from "./officeNativeHistory.ts";
import {officeProgram} from "./officeProgram.ts";
import {officeSchema} from "./officeSchema.ts";
import {orgSchema} from "./orgSchema.ts";
import {runOrg} from "./orgTime.ts";

type Channel="mcp"|"office";
type Call={operation:SobolOperation;input:unknown;channel:Channel};
type Receipt=SobolOutput<"workOrder.create">;
type Orders=SobolOutput<"workOrders.list">;

function request<O extends SobolOperation>(db:DatabaseSync, operation:O, input:unknown, channel:Channel){
  db.exec("BEGIN IMMEDIATE");
  try{
    const out=parseSobolOutput(operation,runOrg(db,null,officeProgram({channel,sessionId:"owner"},operation,input)));
    db.exec("COMMIT");
    return out;
  }catch(error){
    db.exec("ROLLBACK");
    throw error;
  }
}

function workerMain(){
  const port=parentPort!;
  const db=new DatabaseSync(String(workerData));
  db.exec("PRAGMA busy_timeout=15000; PRAGMA foreign_keys=ON");
  port.on("message",({gate,call}:{gate:SharedArrayBuffer;call:Call})=>{
    const latch=new Int32Array(gate);
    port.postMessage("at-barrier");
    if(Atomics.wait(latch,0,0,15000)==="timed-out")throw Error("start barrier timed out");
    const out=request(db,call.operation,call.input,call.channel);
    port.postMessage(out);
  });
}

async function race(workers:Worker[],calls:Call[]){
  const gate=new SharedArrayBuffer(Int32Array.BYTES_PER_ELEMENT);
  const arrivals=workers.map((worker,i)=>{
    const arrival=once(worker,"message");
    worker.postMessage({gate,call:calls[i]});
    return arrival;
  });
  for(const [arrival] of await Promise.all(arrivals))assert.equal(arrival,"at-barrier");
  const end=workers.map(worker=>once(worker,"message"));
  const latch=new Int32Array(gate);
  Atomics.store(latch,0,1);
  Atomics.notify(latch,0,workers.length);
  return (await Promise.all(end)).map(([result])=>result);
}

function id(seed:number,round:number,slot:string){
  const s=createHash("sha256").update([seed,round,slot].join("/")).digest("hex");
  return s.slice(0,8)+"-"+s.slice(8,12)+"-4"+s.slice(13,16)+"-a"+s.slice(17,20)+"-"+s.slice(20,32);
}

if(!isMainThread)workerMain();
else test("concurrent Office/MCP writers and a snapshot reader admit only legal serial histories",async t=>{
  const dir=mkdtempSync(join(tmpdir(),"sobol-office-race-")),file=join(dir,"native.sqlite");
  const db=new DatabaseSync(file);
  const workers:Worker[]=[];
  try{
    db.exec("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=15000");
    for(const ddl of [...orgSchema,...officeSchema,...officeBranchSchema,...nativeHistorySchema,...officeBudgetSchema])db.exec(ddl);
    db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
      INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
    for(let i=0;i<3;i++)workers.push(new Worker(new URL(import.meta.url),{workerData:file}));
    for(const seed of [4387,8017,9001,42539]){
      const org=request(db,"organization.create",{requestId:randomUUID(),expected:{policyRevision:1},
        args:{name:"Concurrent qualification",advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)},initialState:"paused"}},"office");
      assert.ok(org.resultRef);
      const scope=org.resultRef.scope;
      const read={scope,readPoint:{mode:"live"},args:{},page:{limit:200}};
      const titles:string[]=[];
      let revision=org.branchRevision;
      const counts={retry:0,conflictingIntent:0,competingRevision:0,readBefore:0,readAfter:0};
      for(let round=0;round<32;round++){
        const variant=(round+seed)%3;
        const commands=[0,1].map(slot=>{
          const title=`order-${round}-${variant===0?0:slot}`;
          return {scope,requestId:id(seed,round,variant===2?String(slot):"same"),
            expected:{policyRevision:1,branchRevision:revision,activationGeneration:0},
            args:{title,description:title,assigneeId:null,parentWorkOrderId:null,priority:"normal",
              criteria:{kind:"draft",draft:{items:[{id:"match",description:"Compare committed bytes",required:true,
                verification:{kind:"test",instruction:"Read the retained result"}}]}}}};
        });
        const calls:Call[]=[{channel:"office",operation:"workOrder.create",input:commands[0]},
          {channel:"mcp",operation:"workOrder.create",input:commands[1]},
          {channel:"office",operation:"workOrders.list",input:read}];
        const where=`seed=${seed}, round=${round}, variant=${variant}`;
        const [first,second,observed]=await race(workers,calls) as [Receipt,Receipt,Orders];
        const winners=[first,second].flatMap((r,i)=>r.status==="succeeded"?[i]:[]);
        assert.equal(winners.length,variant===0?2:1,where);
        const winner=winners[0]!;
        if(variant===0){
          assert.deepEqual(first,second,where);counts.retry++;
        }else{
          const loser=[first,second][1-winner]!;
          assert.equal(loser.error?.code,variant===1?"IDEMPOTENCY_CONFLICT":"STALE_REVISION",where);
          if(variant===1)counts.conflictingIntent++;else counts.competingRevision++;
        }
        assert.ok("data" in observed,where);
        const newTitles=[...titles,commands[winner]!.args.title].sort();
        const seen=observed.data.items.map(o=>o.title).sort();
        if(observed.readPoint.branchRevision===revision){
          assert.deepEqual(seen,titles.toSorted(),where);counts.readBefore++;
        }else{
          assert.equal(observed.readPoint.branchRevision,revision+2,where);
          assert.deepEqual(seen,newTitles,where);counts.readAfter++;
        }
        const after=request(db,"workOrders.list",read,"mcp");
        assert.ok("data" in after);
        assert.deepEqual(after.data.items.map(o=>o.title).sort(),newTitles,where);
        revision+=2;assert.equal(after.readPoint.branchRevision,revision,where);
        titles.push(commands[winner]!.args.title);
      }
      t.diagnostic(JSON.stringify({seed,concurrentSchedules:32,...counts}));
    }
  }finally{
    await Promise.all(workers.map(worker=>worker.terminate()));
    db.close();
    rmSync(dir,{recursive:true,force:true});
  }
});
