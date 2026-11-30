import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {createHash,randomUUID} from "node:crypto";
import {copyFileSync,mkdirSync,mkdtempSync,readFileSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join,resolve} from "node:path";
import {DatabaseSync} from "node:sqlite";
import {fileURLToPath} from "node:url";
import {Lane} from "./concurrent-office.mjs";

const here=fileURLToPath(new URL(".",import.meta.url));
const repo=resolve(here,"../../../../..");
const output=resolve(process.argv[2]);
const hash=body=>createHash("sha256").update(body).digest("hex");
const git=(...args)=>execFileSync("git",["-C",repo,...args],{encoding:"utf8"}).trim();
const sourceFixture=join(repo,"product/apps/server/src/sobol/officeManagedReview.native.test.ts");
const fixture=process.env.SOBOL_H2_REVIEW_FIXTURE || sourceFixture;
assert.deepEqual(readFileSync(fixture),readFileSync(sourceFixture),"fixture differs from the reviewed source");
const {runOrg,historicalOrgGraph,instanceId,parseInstanceId}=await import(new URL("../../../../../product/apps/server/src/sobol/orgTime.ts",import.meta.url));

function witnesses(dir, db, input){
  const graph=runOrg(db,null,historicalOrgGraph(input.ownerScope.branchId));
  const nativeEvent=db.prepare("SELECT event_id,event_type,correlation_id,payload_json FROM orchestration_events WHERE event_id=?").get(input.original);
  const record=JSON.parse(nativeEvent.payload_json).record;
  const args=input.command.args;
  const signedGraph=runOrg(db,null,historicalOrgGraph(record.command.branch,record.command.expected+1));
  const decision=signedGraph.nodes.get(record.command.key);
  assert(decision && decision.origin,"signed native decision is absent from its original commit");
  const originalDecision={branch:signedGraph.branch,at:signedGraph.at,namespace:signedGraph.namespace,node:decision};
  const workers=[args.producerWorkOrderId,args.reviewWorkOrderId].map(id=>{
    const order=graph.nodes.get(parseInstanceId(id).key);
    const signedWorker=order.links.find(link=>link.rel==="assigned");
    const actual=db.prepare("SELECT n.order_id,n.thread,n.run,n.attempt,n.native_session,a.generation FROM sobol_control_native_orders n JOIN sobol_control_activations a ON a.id=n.activation WHERE n.order_id=?").get(id);
    return {id,assigned:instanceId(graph.namespace,signedWorker.to),actual};
  });
  const blobs={};
  for(const name of ["receiptOid","artifactOid","criteriaOid","inputOid"]){
    blobs[name]=execFileSync("git",["--git-dir",join(dir,"objects.git"),"cat-file","blob",record.command[name]]).toString("base64");
  }
  return {event:{id:nativeEvent.event_id,type:nativeEvent.event_type,correlation:nativeEvent.correlation_id,record},originalDecision,workers,blobs};
}

function sample(db,ids){
  const history=db.prepare("SELECT seq,principal,request,operation_id,receipt FROM sobol_control_commits WHERE request IN (?,?) ORDER BY seq").all(...ids)
    .map(row=>({...row,receipt:JSON.parse(row.receipt)}));
  const decisions=db.prepare("SELECT marker_origin,marker_digest,review_origin,event_id,native_decision_origin,reviewer_identity FROM sobol_office_review_records ORDER BY marker_origin").all();
  return {history,decisions};
}

async function race(dir,input,winner,contender,round){
  const file=join(dir,"race-"+round+".sqlite");
  copyFileSync(join(dir,"state.sqlite"),file);
  const db=new DatabaseSync(file);
  db.exec("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=12000");
  const state=new Int32Array(new SharedArrayBuffer(12));
  const challenger={...structuredClone(input.command),scope:input.ownerScope,requestId:randomUUID()};
  if(contender==="changed-evidence") challenger.args.signedEvidenceRef.id="managed-review."+randomUUID();
  const tasks=[{caller:input.caller,op:"acceptance.record",input:{...input.command,requestId:randomUUID()}},
               {caller:{channel:"office",sessionId:"owner"},op:"acceptance.record",input:challenger}];
  const ids=tasks.map(v=>v.input.requestId);
  const lanes=[];
  const tick=()=>Atomics.add(state,0,1)+1;
  const snapshot=()=>({tick:tick(),...sample(db,ids)});
  try{
    const initial=snapshot();
    lanes.push(new Lane(file),new Lane(file));
    const first=lanes[winner],second=lanes[1-winner];
    tasks.forEach((task,i)=>lanes[i].start(task,state,i+1));
    await Promise.all(lanes.map(l=>l.until("authenticated")));
    first.allow(1);await first.until("staged");
    second.allow(1);await second.until("writer");
    const beforeCommit=snapshot();
    first.allow(2);await first.until("committed");
    await second.until("staged");
    const firstVisible=snapshot();
    second.allow(2);await second.until("committed");
    const bothVisible=snapshot();
    second.allow(3);await second.until("reply");first.allow(3);await first.until("reply");
    const final=snapshot();
    return {winner,contender,round,ids,witness:witnesses(dir,db,input),input:tasks.map(v=>v.input),observations:{initial,beforeCommit,firstVisible,bothVisible,final},
            lanes:lanes.map(l=>l.history)};
  }finally{
    await Promise.all(lanes.map(l=>l.worker.terminate()));
    db.close();rmSync(file,{force:true});
  }
}

mkdirSync(output,{recursive:true});
const area=mkdtempSync(join(tmpdir(),"sobol-review-races-"));
try{
  const tap=execFileSync(process.execPath,["--test",fixture],{cwd:repo,env:{...process.env,SOBOL_H2_REVIEW_RACE_FIXTURES:area},encoding:"utf8"});
  writeFileSync(join(output,"fixture.tap"),tap);
  const records=[];
  const result={format:"sobol.model02.concurrent-review.v1",source:git("rev-parse","HEAD"),productTree:git("rev-parse","HEAD:product"),
    runtimeSha256:hash(readFileSync(process.execPath)),runnerSha256:hash(readFileSync(fileURLToPath(import.meta.url))),
    workerSha256:hash(readFileSync(join(here,"concurrent-office.mjs"))),fixtureSha256:hash(readFileSync(fixture)),
    fixtureTapSha256:hash(tap),records};
  for(const verdict of ["accepted","repair"]){
    const dir=join(area,verdict),input=JSON.parse(readFileSync(join(dir,"input.json"),"utf8"));
    const trust=readFileSync(join(dir,"trust.pem"),"utf8");
    process.env.SOBOL_ORG_GIT_DIR=join(dir,"objects.git");
    process.env.SOBOL_VERIFIER_PUBLIC_KEY=join(dir,"trust.pem");
    process.env.SOBOL_PLAN_PROFILE="1";
    for(const contender of ["same-evidence","changed-evidence"])for(const winner of [0,1]){
      const entry=await race(dir,input,winner,contender,records.length);
      records.push({...entry,verdict,publicKey:trust,signature:input.signature,signedBody:input.signedBody,
        originalEvent:input.original,reviewerIdentity:input.reviewerIdentity});
      writeFileSync(join(output,"reviewer-races.json"),JSON.stringify(result)+"\n");
    }
  }
  assert.equal(records.length,8);
  console.log(JSON.stringify({histories:records.length,source:result.source}));
}finally{rmSync(area,{recursive:true,force:true});}
