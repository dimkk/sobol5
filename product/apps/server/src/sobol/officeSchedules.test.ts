import assert from "node:assert/strict";
import {shaBytes} from "./reviewProof.ts";
// Read the exact frozen campaign bytes in the standalone Node test runner.
// @effect-diagnostics-next-line nodeBuiltinImport:off
import {readFileSync} from "node:fs";
import {DatabaseSync} from "node:sqlite";
import {test} from "node:test";
import {parseSobolOutput,type SobolInput,type SobolOperation} from "@t3tools/contracts/sobol-office";
import {officeBranchSchema} from "./officeBranchSchema.ts";
import {officeBudgetSchema} from "./officeBudgetSchema.ts";
import {nativeHistorySchema} from "./officeNativeHistory.ts";
import {officeProgram} from "./officeProgram.ts";
import {officeSchema} from "./officeSchema.ts";
import {orgSchema} from "./orgSchema.ts";
import {runOrg} from "./orgTime.ts";

const spec=JSON.parse(readFileSync(process.env.SOBOL_GENERATED_CAMPAIGN ?? new URL("../../../../../platform/greenfield/qualification/handoff2/fixtures/generated-campaign.v1.json",import.meta.url),"utf8")).generator;
function xorshift(seed:number){
  let state=seed>>>0;
  return ()=>{state^=state<<13;state^=state>>>17;state^=state<<5;return state>>>0;};
}
type Scope=SobolInput<"organization.get">["scope"];
type Mark={seq:number;orders:string[]};
type Model={scope:Scope;rev:number;orders:string[];marks:Mark[];points:{ref:{id:string;digest:string};orders:string[]}[]};
type Prior={op:SobolOperation;input:unknown;receipt:unknown};

function campaign(seed:number,sequence:number) {
  const db=new DatabaseSync(":memory:");
  const random=xorshift(seed);
  for(let n=0;n<sequence*spec.maxCommands;n++)random();
  const choice=<T>(items:readonly T[]):T=>items[random()%items.length]!;
  const commands:string[]=[];
  const count:Record<string,number>={};
  let step=0, serial=0;
  const requestId=()=>{
    const buf=Buffer.from(shaBytes([seed,sequence,serial++].join(".")),"hex").subarray(0,16);
    buf[6]=(buf[6]!&15)|64;buf[8]=(buf[8]!&63)|128;
    return buf.toString("hex").replace(/^(........)(....)(....)(....)(............)$/,"$1-$2-$3-$4-$5");
  };
  const call=<O extends SobolOperation>(operation:O,input:unknown,channel:"office"|"mcp"="office")=>{
    db.exec("BEGIN IMMEDIATE");
    try{const result=parseSobolOutput(operation,runOrg(db,null,officeProgram({channel,sessionId:"owner"},operation,input)));
      db.exec("COMMIT");return result;
    }catch(error){db.exec("ROLLBACK");throw error;}
  };
  const read=(m:Model,at?:Mark)=>{
    const r=call("workOrders.list",{scope:m.scope,readPoint:at?
      {mode:"at",branchId:m.scope.branchId,commitSeq:at.seq}:{mode:"live"},args:{},page:{limit:200}});
    assert.ok("data" in r);
    assert.deepEqual(r.data.items.map(o=>o.title).sort(),(at?at.orders:m.orders).toSorted());
    if(!at)assert.equal(r.readPoint.branchRevision,m.rev);
  };
  try{
    db.exec("PRAGMA foreign_keys=ON");
    for(const ddl of [...orgSchema,...officeSchema,...officeBranchSchema,...nativeHistorySchema,...officeBudgetSchema])db.exec(ddl);
    db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
      INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
    const created=call("organization.create",{requestId:requestId(),expected:{policyRevision:1},args:{name:"seed-"+seed,
      advisorDefinitionRef:{id:"definition",digest:"sha256:"+"a".repeat(64)},initialState:"paused"}});
    assert.ok(created.resultRef);assert.equal(created.branchRevision,3);
    const branches:Model[]=[{scope:created.resultRef.scope,rev:3,orders:[],marks:[{seq:created.commitSeq,orders:[]}],points:[]}];
    const prior:Prior[]=[];
    for(step=0;step<spec.maxCommands;step++){
      const m=choice(branches);
      const ops=["checkpoint.create","history.read","stale.command"];
      if(2+2*(m.orders.length+1)<=spec.maxNodes)ops.push("workOrder.create");
      if(m.points.length && branches.length<spec.maxConcurrentNativeTurns)ops.push("branch.fork");
      if(prior.length)ops.push("lost-ack.retry");
      const op=choice(ops.sort());
      count[op]=(count[op]??0)+1;commands.push(op);
      const expected={policyRevision:1,branchRevision:m.rev,activationGeneration:0};
      const scope=m.scope;
      if(op==="history.read")read(m,choice(m.marks));
      else if(op==="lost-ack.retry"){
        const old=choice(prior);assert.deepEqual(call(old.op,old.input,"mcp"),old.receipt);
      }else if(op==="checkpoint.create"){
        const cut=choice(m.marks);
        const input={scope,expected,requestId:requestId(),args:{fromReadPoint:{mode:"at",branchId:scope.branchId,commitSeq:cut.seq},
          label:"mark-"+step,closureRequired:true,continuation:"portable"}};
        const receipt=call(op,input);assert.ok(receipt.resultRef?.digest);assert.equal(receipt.branchRevision,m.rev);
        m.points.push({ref:{id:receipt.resultRef.id,digest:receipt.resultRef.digest},orders:[...cut.orders]});
        prior.push({op,input,receipt});
      }else if(op==="branch.fork"){
        const point=choice(m.points);
        const input={scope,expected,requestId:requestId(),args:{name:"fork-"+step,checkpointRef:point.ref,
          initialState:"paused",continuation:"portable"}};
        const receipt=call(op,input);assert.ok(receipt.resultRef);assert.equal(receipt.branchRevision,1);
        assert.notEqual(receipt.resultRef.scope.branchId,scope.branchId);
        const child:Model={scope:receipt.resultRef.scope,rev:1,orders:[...point.orders],marks:[{seq:receipt.commitSeq,orders:[...point.orders]}],points:[]};
        branches.push(child);read(child);prior.push({op,input,receipt});
      }else{
        const stale=op==="stale.command",title="order-"+sequence+"-"+step;
        const input={scope,expected:{...expected,branchRevision:stale?m.rev+1:m.rev},requestId:requestId(),
          args:{title,description:title,criteria:{kind:"draft",draft:{items:[{id:"bytes",description:"Retained bytes agree",
            verification:{kind:"test",instruction:"Compare the bytes."},required:true}]}},assigneeId:null,priority:"normal",parentWorkOrderId:null}};
        const receipt=call("workOrder.create",input);
        if(stale){assert.equal(receipt.status,"rejected");assert.equal(receipt.error?.code,"STALE_REVISION");}
        else{assert.equal(receipt.status,"succeeded");m.orders.push(title);m.rev+=2;}
        assert.equal(receipt.branchRevision,m.rev);
        m.marks.push({seq:receipt.commitSeq,orders:[...m.orders]});prior.push({op:"workOrder.create",input,receipt});
      }
      read(m);
    }
    for(const m of branches){read(m);for(const mark of m.marks)read(m,mark);}
    return count;
  }catch(cause){throw new Error(JSON.stringify({seed,sequence,step,commands}),{cause});}
  finally{db.close();}
}

for(const seed of spec.seedSet as number[])test("fixed-cut fork and receipt schedules, seed "+seed,t=>{
  const observed:Record<string,number>={};
  for(let seq=0;seq<spec.sequencesPerSeed;seq++)
    for(const [op,n] of Object.entries(campaign(seed,seq)))observed[op]=(observed[op]??0)+n;
  for(const op of ["workOrder.create","checkpoint.create","branch.fork","history.read","stale.command","lost-ack.retry"])
    assert.ok((observed[op]??0)>0,"missing schedule operation "+op);
  t.diagnostic(JSON.stringify({seed,sequences:spec.sequencesPerSeed,steps:spec.maxCommands,observed}));
});
