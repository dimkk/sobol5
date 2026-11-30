import {nativeToolAdmission} from "./officeNativeTool.ts";
import {parseInstallationAssets,installationAssetOwner,retainInstallationAssets} from "./officeInstallationAssets.ts";
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {createHash,randomUUID} from "node:crypto";
import {mkdtempSync,readFileSync,rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {test} from "node:test";
import {sobolOperations,sobolOperationForTool,type SobolOperation} from "@t3tools/contracts/sobol-office";
import {orgSchema} from "./orgSchema.ts";
import {nativeHistorySchema} from "./officeNativeHistory.ts";
import {delegationProgram,delegationSchema} from "./delegation.ts";
import {provisionDelegation} from "./officeDelegation.ts";
import {officeDelegationSchema} from "./officeDelegationSchema.ts";
import {officeUsageSchema} from "./officeUsageSchema.ts";
import {officeBranchSchema} from "./officeBranchSchema.ts";
import {officeBudgetSchema} from "./officeBudgetSchema.ts";
import {chargeOfficeAttempt,openOfficeBudget} from "./officeBudget.ts";
import {nativeSelectionId} from "./nativeModelSelection.ts";
import {provisionProgram} from "./officeProvision.ts";
import {officeAcceptanceSchema} from "./officeAcceptanceSchema.ts";
import {releasePreparedActivation} from "./officeActivation.ts";
import {admitOfficeNativeTurn,nativeOfficeActor} from "./officeNativeAdmission.ts";
import {issuePhysicalGrant,physicalAdmission} from "./officePhysicalAdmission.ts";
import {officePhysicalSchema} from "./officePhysicalSchema.ts";
import {officePhysicalPriceSchema} from "./officePhysicalPriceSchema.ts";
import {officeNativePlanSchema} from "./officeNativePlanSchema.ts";
import {nativeWorkPlan} from "./officeNativePlan.ts";
import {producerPlan} from "./officeManagedReview.ts";
import type {SobolTurn} from "./intent.ts";
import {officeActivationSchema} from "./officeActivationSchema.ts";
import {officeSchema} from "./officeSchema.ts";
import {observeOfficeFrames,readOfficeFrame} from "./officeStream.ts";
import {notifyOfficeCommit} from "./officeSignal.ts";
import {officeProgram} from "./officeProgram.ts";
import {bootstrapPermitSchema,provisionBootstrap} from "./officeBootstrapPermit.ts";
import {hash,type OfficeCaller} from "./officeAuthority.ts";
import {historicalOrgGraph,instanceId,officeFileKey,recordNativeOrderWorkspace,captureOrgNativeProgram,orgAdmissionProgram,orgTransaction,recordOrgDecisionProgram,runOrg} from "./orgTime.ts";

const owner:OfficeCaller={channel:"office",sessionId:"owner"};
const ownerMcp:OfficeCaller={channel:"mcp",sessionId:"owner"};
const rival:OfficeCaller={channel:"office",sessionId:"paired"};
const create=(name="Research")=>({requestId:randomUUID(),expected:{policyRevision:1},
  args:{name,advisorDefinitionRef:{id:"advisor-definition",digest:"sha256:"+"a".repeat(64)},initialState:"paused"}});
function install(path=":memory:"){
  const db=new DatabaseSync(path);
  db.exec("PRAGMA foreign_keys=ON");
  for(const statement of [...orgSchema,...officeSchema,...officeBranchSchema,...nativeHistorySchema,...officeBudgetSchema,...officeUsageSchema])db.exec(statement);
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES ('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL),
      ('paired','paired-client','["access:write"]','2100-01-01',NULL)`);
  return db;
}
// Same generator consumed by the Effect adapter on its active SQLite connection.
function call(db:DatabaseSync,actor:OfficeCaller,op:SobolOperation,input:unknown){
  db.exec("BEGIN");
  try{
    const result=runOrg(db,null,officeProgram(actor,op,input));
    db.exec("COMMIT");
    return JSON.parse(JSON.stringify(result));
  }catch(error){db.exec("ROLLBACK");throw error;}
}

const output = process.argv[2];
const {writeFileSync}=await import("node:fs");
const {setImmediate:yieldLoop,setTimeout:delay}=await import("node:timers/promises");
const size=300,runs=[];
for(const clients of [0,5,0,5]){
 const db=install();
 const createResult=call(db,owner,"organization.create",create("Performance fixture"));
 assert.equal(createResult.status,"succeeded");
 const parent=createResult.resultRef.scope;
 const query=(op:string,scope:object,args={})=>call(db,owner,op as SobolOperation,{scope,args,readPoint:{mode:"live"}});
 const org=query("organization.get",parent),branch=query("branches.list",parent).data.items.find((r:any)=>r.id===parent.branchId);
 const scope={...parent,rootId:org.data.advisorId,extent:"self"};
 let expected={branchRevision:org.readPoint.branchRevision,activationGeneration:branch.activationGeneration,policyRevision:branch.policyRevision};
 function write(){
  const result=call(db,owner,"scope.pause",{scope,expected,requestId:randomUUID(),args:{reason:"Matched SQLite write"}});
  assert.equal(result.status,"succeeded",JSON.stringify(result.error));notifyOfficeCommit();return result;
 }
 let result=write();
 const post=query("branches.list",parent).data.items.find((r:any)=>r.id===parent.branchId);
 expected={branchRevision:result.branchRevision,activationGeneration:post.activationGeneration,policyRevision:post.policyRevision};result=write();
 let stop=false;const counts=new Array(clients).fill(0);const heads=new Array(clients).fill(result.commitSeq);const observed=new Array(clients).fill(0);
 const iterators=Array.from({length:clients},(_,i)=>observeOfficeFrames({scope,afterCommitSeq:result.commitSeq},async(state,from,cursor)=>{
  db.exec("BEGIN");try{const f=runOrg(db,null,readOfficeFrame(owner,state,from,cursor));db.exec("COMMIT");counts[i]++;return f;}catch(e){db.exec("ROLLBACK");throw e;}
 }));
 const drains=iterators.map(async(it,i)=>{for await(const frame of it){if(frame.kind==="events"){heads[i]=frame.deliveredThroughCommitSeq;observed[i]++;}if(stop)break;}});
 await yieldLoop();const times=[];const started=performance.now();
 for(let n=0;n<size;n++){
  const t=performance.now();await yieldLoop();result=write();await yieldLoop();times.push(performance.now()-t);
 }
 const elapsed=performance.now()-started;
 for(let n=0;n<200 && heads.some(h=>h<result.commitSeq);n++)await delay(5);
 assert(heads.every(h=>h===result.commitSeq));
 const entry={clients,writes:size,elapsed,reads:[...counts],deliveredFrames:[...observed],finalSeq:result.commitSeq,latency:times.toSorted((a,b)=>a-b)};
 runs.push(entry);console.log(clients,Math.round(elapsed),counts.join(","),entry.latency[149].toFixed(2));
 stop=true;write();await Promise.all(drains);db.close();
}
writeFileSync(output,JSON.stringify({scope:"native-sqlite-production-office-program-and-stream",runs},null,2)+"\n");
