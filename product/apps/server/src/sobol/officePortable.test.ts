import {officeRestoreSchema} from "./officeRestoreSchema.ts";
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {randomUUID} from "node:crypto";
import {mkdirSync,mkdtempSync,readFileSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {fileURLToPath} from "node:url";
import {DatabaseSync} from "node:sqlite";
import {test} from "node:test";
import {parseSobolOutput,type SobolOperation} from "@t3tools/contracts/sobol-office";
import {officeSchema} from "./officeSchema.ts";
import {officeBranchSchema} from "./officeBranchSchema.ts";
import {nativeHistorySchema} from "./officeNativeHistory.ts";
import {orgSchema} from "./orgSchema.ts";
import {instanceId,historicalOrgGraph,recordNativeExternalEffect,orgTransaction,runOrg} from "./orgTime.ts";
import {officeProgram} from "./officeProgram.ts";
import {officeClosurePlan,verifyOfficeRoots} from "./officeBranches.ts";
import {planTransfer,type TransferProof} from "./officePortable.ts";
import {verifyTransfer} from "./officePortableHost.ts";

const portable=fileURLToPath(new URL("../../../../../platform/greenfield/ops/organization/portable.py",import.meta.url));
const owner={channel:"office",sessionId:"owner"} as const;
function host(directory:string) {
  const git=join(directory,"assets.git"),store=join(directory,"manifests");
  mkdirSync(directory,{mode:0o700});
  mkdirSync(store,{mode:0o700});
  execFileSync("git",["init","--quiet","--bare",git]);
  const db=new DatabaseSync(":memory:");
  db.exec("PRAGMA foreign_keys=ON");
  for (const ddl of [...orgSchema,...officeSchema,...officeBranchSchema,...officeRestoreSchema,...nativeHistorySchema]) db.exec(ddl);
  db.exec(`CREATE TABLE auth_sessions(session_id TEXT PRIMARY KEY,subject TEXT,scopes TEXT,expires_at TEXT,revoked_at TEXT);
    INSERT INTO auth_sessions VALUES('owner','desktop-bootstrap','["access:write"]','2100-01-01',NULL)`);
  const select=()=>Object.assign(process.env,{SOBOL_OFFICE_PORTABLE:portable,SOBOL_OFFICE_MANIFEST_DIR:store,SOBOL_ORG_GIT_DIR:git});
  async function call<O extends SobolOperation>(op:O,input:unknown) {
    select();
    let proof:TransferProof|undefined, verified:ReadonlySet<string>|undefined;
    if (op==="state.export" || op==="state.restore") {
      const plan=runOrg(db,null,planTransfer(owner,op,input));
      if (plan) proof=await verifyTransfer(plan);
    }
    if (op==="checkpoint.create") verified=await verifyOfficeRoots(runOrg(db,null,officeClosurePlan(owner,op,input)));
    db.exec("BEGIN IMMEDIATE");
    try {
      const result=parseSobolOutput(op,runOrg(db,null,officeProgram(owner,op,input,new Map(),verified,proof)));
      db.exec("COMMIT");
      return result;
    } catch (err) {db.exec("ROLLBACK");throw err;}
  }
  return {db,git,store,call};
}

for(const uncertain of [false,true])test("exported closure moves to a separately authorized store and restores exactly one fenced branch, pending effect "+uncertain,async()=>{
  const root=mkdtempSync(join(tmpdir(),"sobol-transfer-"));
  const keys=["SOBOL_OFFICE_PORTABLE","SOBOL_OFFICE_MANIFEST_DIR","SOBOL_ORG_GIT_DIR"];
  const previous=new Map(keys.map(k=>[k,process.env[k]]));
  const source=host(join(root,"source")),target=host(join(root,"target"));
  try {
    const create=(h:typeof source)=>h.call("organization.create",{requestId:randomUUID(),expected:{policyRevision:1},
      args:{name:"Portable proof",initialState:"paused",advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)}}});
    const src=await create(source),dest=await create(target);
    assert.ok(src.resultRef && dest.resultRef);
    const scope=src.resultRef.scope,to=dest.resultRef.scope;
    const bytes="independent target Git object\n";
    const oid=execFileSync("git",["--git-dir",source.git,"hash-object","-w","--stdin"],{input:bytes,encoding:"utf8"}).trim();
    const native=(op:string,expected:number,more:Record<string,unknown>)=>orgTransaction(source.db,{
      op,branch:scope.branchId,request:randomUUID(),expected,...more});
    const active=native("resume",src.branchRevision,{root:null,scope:"subtree"});
    const savedAsset=native("put",Number(active.at),{entity:{key:"source-asset",kind:"artifact",parent:scope.organizationId,
      state:"input",refs:[{kind:"blob",oid}],links:[]}});
    if(uncertain){
      native("put",Number(savedAsset.at),{entity:{key:"lost-reply",kind:"order",parent:scope.organizationId,links:[],refs:[]}});
      const g=runOrg(source.db,null,historicalOrgGraph(scope.branchId));
      runOrg(source.db,null,recordNativeExternalEffect(g,"lost-reply",{format:"sobol.native-tool-effect.v1",
        workOrderId:instanceId(g.namespace,"lost-reply"),operationId:randomUUID(),actionDigest:"sha256:"+"b".repeat(64),
        generation:1,threadId:"actor",runId:"run",attemptId:"attempt",providerThreadId:"provider",
        turnItemId:"action",nativeItemId:null}));
    }
    native("pause",Number(savedAsset.at)+(uncertain?2:0),{root:null,scope:"subtree"});
    const snap=await source.call("organization.get",{scope,readPoint:{mode:"live"},args:{}});
    assert.ok("data" in snap);
    const listed=await source.call("branches.list",{scope,readPoint:{mode:"live"},args:{}});
    assert.ok("data" in listed);
    const origin=listed.data.items.find(item=>item.id===scope.branchId)!;
    const expected={branchRevision:snap.readPoint.branchRevision,policyRevision:origin.policyRevision,activationGeneration:origin.activationGeneration};
    const cp=await source.call("checkpoint.create",{scope,expected,requestId:randomUUID(),args:{fromReadPoint:{
      mode:"at",branchId:scope.branchId,commitSeq:snap.readPoint.commitSeq},label:"Frozen closure",continuation:"portable",closureRequired:true}});
    assert.ok(cp.resultRef?.digest);
    const send={scope,expected,requestId:randomUUID(),args:{checkpointRef:{id:cp.resultRef.id,digest:cp.resultRef.digest},
      format:"sobol.portable.v1",includeAssetClosure:true}};
    const out=await source.call("state.export",send);
    assert.ok(out.resultRef?.digest);
    assert.deepEqual(await source.call("state.export",send),out);
    const manifestRef={id:out.resultRef.id,digest:out.resultRef.digest};
    const saved=source.db.prepare("SELECT checkpoint_id,branch FROM sobol_control_exports WHERE manifest_digest=?").get(manifestRef.digest)!;
    assert.equal(saved.checkpoint_id,cp.resultRef.id);
    assert.equal(saved.branch,scope.branchId);
    const restore={scope:to,expected:{policyRevision:1,activationGeneration:0,branchRevision:dest.branchRevision},requestId:randomUUID(),args:{
      manifestRef,expectedManifestDigest:manifestRef.digest,name:"Restored branch",initialState:"paused"}};
    const archive=join(source.store,manifestRef.id+".json"),accepted=join(target.store,manifestRef.id+".json");
    const sha=manifestRef.digest.slice(7);
    const bad=await target.call("state.restore",{...restore,requestId:randomUUID()});
    assert.equal(bad.error?.code,"MANIFEST_INVALID");
    const receive=(file:string,scopeJson:string)=>execFileSync("python3",["-I",portable,"receive",file,sha,target.git,target.store,scopeJson],
      {stdio:"pipe"});
    const truncated=join(root,"partial.json");
    writeFileSync(truncated,readFileSync(archive).subarray(0,40));
    assert.throws(()=>receive(truncated,JSON.stringify(to)));
    receive(archive,JSON.stringify(scope));
    assert.equal((await target.call("state.restore",{...restore,requestId:randomUUID()})).error?.code,"MANIFEST_INVALID");
    receive(archive,JSON.stringify(to));
    writeFileSync(accepted,"{}");
    assert.equal((await target.call("state.restore",{...restore,requestId:randomUUID()})).error?.code,"MANIFEST_INVALID");
    rmSync(accepted);
    receive(archive,JSON.stringify(to));
    const child=await target.call("state.restore",restore);
    assert.ok(child.resultRef);
    assert.equal(child.status,"succeeded");
    assert.equal(child.phase,"paused");
    assert.notEqual(child.resultRef.scope.branchId,to.branchId);
    assert.deepEqual(await target.call("state.restore",restore),child);
    assert.equal(target.db.prepare("SELECT COUNT(*) AS n FROM sobol_org_branches").get()?.n,2);
    assert.equal(target.db.prepare("SELECT COUNT(*) AS n FROM sobol_control_grants").get()?.n,0);
    const sourceAuthority=source.db.prepare("SELECT id FROM sobol_control_authority").get()!.id;
    const lineage=target.db.prepare("SELECT * FROM sobol_control_restores WHERE branch=?").get(child.resultRef.id)!;
    assert.equal(lineage.source_authority,sourceAuthority);
    assert.equal(lineage.source_seq,snap.readPoint.commitSeq);
    assert.equal(lineage.source_branch,scope.branchId);
    assert.equal(lineage.manifest_digest,manifestRef.digest);
    assert.equal(execFileSync("git",["--git-dir",target.git,"cat-file","blob",oid],{encoding:"utf8"}),bytes);
    const replay=await target.call("organization.get",{scope:child.resultRef.scope,readPoint:{mode:"live"},args:{}});
    assert.ok("data" in replay);
    assert.equal(replay.data.entities.length,snap.data.entities.length);
    assert.ok(replay.data.entities.every(e=>e.executionState==="paused"));
    const restoredGraph=runOrg(target.db,null,historicalOrgGraph(child.resultRef.scope.branchId));
    assert.deepEqual([...restoredGraph.nodes.values()].filter(e=>e.kind==="effect").map(e=>e.state),uncertain?["reconcile"]:[]);
    assert.ok(replay.data.entities.every(e=>snap.data.entities.some(s=>s.originId===e.originId && s.id!==e.id)));
  } finally {
    source.db.close();target.db.close();rmSync(root,{recursive:true,force:true});
    for (const [key,value] of previous) {if(value===undefined)delete process.env[key];else process.env[key]=value;}
  }
});

test("historical workspaces reuse only the exact published cut and recheck all Git objects",async()=>{
  const root=mkdtempSync(join(tmpdir(),"sobol-witness-"));
  const keys=["SOBOL_OFFICE_PORTABLE","SOBOL_OFFICE_MANIFEST_DIR","SOBOL_ORG_GIT_DIR"];
  const previous=new Map(keys.map(k=>[k,process.env[k]]));
  const source=host(join(root,"source"));
  try{
    const org=await source.call("organization.create",{requestId:randomUUID(),expected:{policyRevision:1},
      args:{name:"History",initialState:"paused",advisorDefinitionRef:{id:"advisor",digest:"sha256:"+"a".repeat(64)}}});
    assert.ok(org.resultRef);
    const scope=org.resultRef.scope;
    const git=(op:string,input:string)=>execFileSync("git",["--git-dir",source.git,...op.split(" ")],
      {input,encoding:"utf8"}).trim();
    const blob=git("hash-object -w --stdin","retained work");
    const tree=git("mktree","100644 blob "+blob+"\tresult.txt\n");
    const native=(op:string,expected:number,more:Record<string,unknown>)=>orgTransaction(source.db,{
      op,branch:scope.branchId,request:randomUUID(),expected,...more});
    const active=native("resume",org.branchRevision,{root:null,scope:"subtree"});
    const saved=native("put",Number(active.at),{entity:{key:"sealed",kind:"workspace",parent:scope.organizationId,
      refs:[{kind:"workspace-tree",oid:tree}],links:[]}});
    native("pause",Number(saved.at),{root:null,scope:"subtree"});
    const snap=await source.call("organization.get",{scope,readPoint:{mode:"live"},args:{}});
    assert.ok("data" in snap);
    const listed=await source.call("branches.list",{scope,readPoint:{mode:"live"},args:{}});
    assert.ok("data" in listed);
    const branch=listed.data.items.find(item=>item.id===scope.branchId)!;
    const expected={branchRevision:snap.readPoint.branchRevision,policyRevision:branch.policyRevision,activationGeneration:branch.activationGeneration};
    const save=(commitSeq:number,label:string)=>source.call("checkpoint.create",{scope,expected,requestId:randomUUID(),
      args:{fromReadPoint:{mode:"at",branchId:scope.branchId,commitSeq},label,continuation:"portable",closureRequired:true}});
    const first=await save(snap.readPoint.commitSeq,"Live witness");
    assert.equal(first.status,"succeeded");assert.ok(first.resultRef?.id);
    const exact=await save(snap.readPoint.commitSeq,"Exact replay");
    assert.equal(exact.status,"succeeded");assert.ok(exact.resultRef?.id);
    assert.notEqual(first.resultRef.id,exact.resultRef.id);
    const retained=source.db.prepare("SELECT source_seq,native_digest FROM sobol_control_points ORDER BY rowid").all();
    assert.equal(retained.length,2);
    assert.deepEqual(retained[0],retained[1]);
    // The publication itself is a later cut at the very same branch revision.
    const adjacent=await save(first.commitSeq,"Different cut");
    assert.equal(adjacent.error?.code,"CHECKPOINT_INCOMPLETE");
    rmSync(join(source.git,"objects",blob.slice(0,2),blob.slice(2)));
    assert.equal((await save(snap.readPoint.commitSeq,"Lost blob")).error?.code,"ASSET_CLOSURE_INCOMPLETE");
    assert.equal(source.db.prepare("SELECT COUNT(*) n FROM sobol_control_points").get()?.n,2);
  }finally{
    source.db.close();rmSync(root,{recursive:true,force:true});
    for(const [key,value] of previous){if(value===undefined)delete process.env[key];else process.env[key]=value;}
  }
});
