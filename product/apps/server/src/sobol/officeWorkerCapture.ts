import {spawn} from "node:child_process";
import {createHash} from "node:crypto";
import {dirname,isAbsolute,join} from "node:path";
import * as Effect from "effect/Effect";
import type * as SqlClient from "effect/sql/SqlClient";
import {checkDelegatedOrder} from "./delegation.ts";
import {hash,rows,type Program} from "./officeAuthority.ts";
import {nativeOfficeActor} from "./officeNativeAdmission.ts";
import {managedPlanInput} from "./officeNativePlan.ts";
import {officeRepairEvidence} from "./officeRepairEvidence.ts";
import {reviewObjectBytes} from "./officeReviewObjects.ts";
import {workerPreview,type WorkerPreview} from "./officeWorkerPreview.ts";
import {execute} from "./orgRuntime.ts";
import {historicalOrgGraph,type OrgRow} from "./orgTime.ts";
import {isRecord} from "./intent.ts";
import {opaqueAttempt} from "./planFormat.ts";
import {officePlanAt} from "./officePlans.ts";

const reportCommand="cat /state/sobol-feedback.json";
const sha=(data:string|Buffer)=>createHash("sha256").update(data).digest("hex");
const denied={allowed:false} as const;
const reject=():never=>{throw Error("Invalid native worker binding");};
const identifier=(x:unknown):x is string=>typeof x==="string" && /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,191}$/.test(x);
type Kind="report"|"screenshot";
type Binding={thread:string;attempt:string;invocation:string;kind:Kind;workOrderId:string;generation:number;run:string;
  sessionID:string;sourceTree:string;reportOid:string;preview:WorkerPreview};
const oid=(v:unknown):v is string=>typeof v==="string" && /^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(v);

export function* provisionedPreview(job:OrgRow):Program<WorkerPreview|undefined> {
  if(!job.previous_thread || !job.repair_marker || !job.repair_evidence || !(yield* managedPlanInput(job)))return;
  const match=yield* rows(`SELECT json_extract(response,'$.workerPreview') AS preview,response FROM sobol_control_input_imports
    WHERE json_extract(response,'$.purpose')='managed-work-plan' AND json_extract(response,'$.workOrderId')=?
      AND json_type(response,'$.workerPreview')='object'`,String(job.order_id));
  if(match.length!==1)return;
  const input=JSON.parse(String(match[0]!.response)) as {inputs:{path:string}[]};
  return workerPreview(JSON.parse(String(match[0]!.preview)),new Set(input.inputs.map(f=>f.path)));
}

export function* authorizeWorkerPlan(job:OrgRow,kind:Kind,context:unknown,report:string,live:{revision:number|null;digest?:string|null}) {
  // Before the corrective plan is recorded only a read-only screenshot may use
  // the original producer's signed plan. Bind that exception to the latest
  // admitted primary POST for this exact repair turn, both before and after I/O.
  const [written]=yield* rows("SELECT 1 FROM sobol_control_plan_versions WHERE thread=? AND order_id=? LIMIT 1",
    String(job.thread),String(job.order_id));
  if(!written){
    if(kind!=="screenshot" || !identifier(context))return reject();
    const original=JSON.parse(report).body?.binding;
    const [post]=yield* rows(`SELECT s.context,s.revision,s.digest,v.digest AS previous_digest
      FROM sobol_control_native_physical p LEFT JOIN sobol_control_native_plan_posts n ON n.attempt=p.attempt AND n.thread=?
      LEFT JOIN sobol_control_plan_snapshots s ON s.thread=n.thread AND s.context=n.context
      LEFT JOIN sobol_control_plan_versions v ON v.thread=? AND v.order_id=? AND v.revision=s.revision
      WHERE p.turn_attempt=? AND p.session_id=? AND p.work_order_id=? AND p.kind='primary'
      ORDER BY p.rowid DESC LIMIT 1`,String(job.thread),String(job.previous_thread),String(job.order_id),String(job.attempt),String(job.native_session),String(job.order_id));
    if(!post || post.context!==context || !post.previous_digest || post.digest!==post.previous_digest ||
        post.revision!==live.revision || live.digest!=="sha256:"+post.digest || original?.workOrderId!==job.order_id || original?.plan!==post.digest)return reject();
  }
}

function* authorizeWorker(bearer:string,b:Record<string,unknown>):Program<Binding> {
  if(!/^[0-9a-f]{64}$/.test(bearer) || !identifier(b.rootSession) || b.sessionID!==b.rootSession ||
     !opaqueAttempt(b.turnAttempt) || !identifier(b.invocation) || (b.planContext!==undefined && !identifier(b.planContext)) ||
     typeof b.model!=="string")return reject();
  const [job]=yield* rows(`SELECT j.*,a.branch,a.generation+1 AS generation FROM sobol_control_native_grants n
    JOIN sobol_control_native_orders j ON j.thread=n.thread AND j.attempt=n.turn_attempt
    JOIN sobol_control_activations a ON a.id=j.activation
    WHERE n.bearer_sha=? AND n.turn_attempt=? AND j.native_session=? AND j.model=?`,sha(bearer),b.turnAttempt,b.rootSession,b.model);
  if(!job)return reject();
  const actor=yield* nativeOfficeActor(String(job.thread),String(job.instance),String(job.credential_id));
  if(actor?.workOrder!==job.order_id || !(yield* checkDelegatedOrder(String(job.branch),String(job.order_key),String(job.order_id))))return reject();
  const preview=yield* provisionedPreview(job);
  if(!preview)return reject();
  let kind:Kind,action:string[];
  if(b.kind==="office.worker.report" && b.command===reportCommand){kind="report";action=["shell",reportCommand];}
  else if(b.kind==="office.worker.screenshot" && b.url===preview.url){kind="screenshot";action=["browser_screenshot",preview.url];}
  else return reject();
  const [grant]=yield* rows(`SELECT 1 FROM sobol_delegation_grants g JOIN json_each(g.actions) a
    WHERE g.work_order=? AND g.state='active' AND a.value=?`,String(job.order_id),sha(JSON.stringify(action)));
  if(!grant)return reject();
  const graph=yield* historicalOrgGraph(String(job.branch));
  const evidence=yield* officeRepairEvidence(graph,String(job.order_key),String(job.previous_thread));
  const [prior]=yield* rows("SELECT sealed_tree FROM sobol_control_native_orders WHERE thread=? AND order_id=? AND settled=1",
    String(job.previous_thread),String(job.order_id));
  const report=evidence?.assets.find(a=>a.name==="review.json" && a.mediaType==="application/json");
  if(!evidence || evidence.marker!==job.repair_marker || hash(evidence)!==hash(JSON.parse(String(job.repair_evidence))) ||
     !prior || !oid(job.tree_oid) || prior.sealed_tree!==job.tree_oid || !report || !oid(report.oid) || !job.run)return reject();
  const work=graph.nodes.get(String(job.order_key));
  if(!work)return reject();
  const plan=officePlanAt(graph,work);
  yield* authorizeWorkerPlan(job,kind,b.planContext,evidence.report,{revision:plan.planVersion,digest:plan.planRef?.digest??null});
  return {thread:String(job.thread),attempt:b.turnAttempt,invocation:b.invocation,kind,workOrderId:String(job.order_id),
    generation:Number(job.generation),run:String(job.run),sessionID:b.rootSession,sourceTree:job.tree_oid,reportOid:report.oid,preview};
}

function bindingDigest(binding:Binding,body:Record<string,unknown>) {
  return body.planContext===undefined?hash(binding):hash({binding,planContext:body.planContext});
}

function* begin(bearer:string,body:Record<string,unknown>) {
  const binding=yield* authorizeWorker(bearer,body);
  const fingerprint=bindingDigest(binding,body);
  const [seen]=yield* rows("SELECT * FROM sobol_control_worker_captures WHERE attempt=? AND invocation=?",binding.attempt,binding.invocation);
  if(seen && (seen.binding!==fingerprint || seen.status==="failed"))return reject();
  if(!seen)yield* rows(`INSERT INTO sobol_control_worker_captures
    (thread,attempt,invocation,kind,work_order,generation,run,native_session,source_tree,preview_url,report_oid,binding,status)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending')`,binding.thread,binding.attempt,binding.invocation,binding.kind,binding.workOrderId,
    binding.generation,binding.run,binding.sessionID,binding.sourceTree,binding.preview.url,binding.reportOid,fingerprint);
  return {binding,fingerprint,status:seen?String(seen.status):"new"};
}

function workerIO(request:Record<string,unknown>):Promise<Record<string,unknown>> {
  const cli=process.env.SOBOL_WORKER_CLI, store=process.env.SOBOL_ORG_GIT_DIR;
  if(!cli || !isAbsolute(cli) || !store || !isAbsolute(store))return Promise.reject(Error("Worker not provisioned"));
  const env:NodeJS.ProcessEnv={PATH:"/usr/local/bin:/usr/bin:/bin",LANG:"C.UTF-8"};
  for(const key of ["HOME","XDG_RUNTIME_DIR","SOBOL_WORKER_ACCOUNT_STORE"])
    if(process.env[key])env[key]=process.env[key];
  return new Promise((resolve,rejectIO)=>{
    const proc=spawn("/usr/bin/python3",["-I",join(dirname(cli),"worker_capture.py"),store],
      {env,stdio:["pipe","pipe","ignore"],timeout:175000});
    const chunks:Buffer[]=[];let total=0;
    proc.stdout.on("data",(chunk:Buffer)=>{
      total+=chunk.length;if(total>256*1024){proc.kill();return;} chunks.push(chunk);
    });
    proc.stdin.on("error",()=>{});proc.once("error",rejectIO);
    proc.once("close",code=>{
      try{
        if(code!==0 || total>256*1024)throw Error("Worker observation failed");
        const result:unknown=JSON.parse(Buffer.concat(chunks).toString());
        if(!isRecord(result))throw Error("Invalid worker receipt");
        resolve(result);
      }catch(err){rejectIO(err);}
    });
    proc.stdin.end(JSON.stringify(request));
  });
}

function output(row:OrgRow) {
  const common={allowed:true as const,kind:"office.worker."+row.kind,invocation:String(row.invocation),turnAttempt:String(row.attempt),
    workOrderId:String(row.work_order),generation:Number(row.generation),sessionID:String(row.native_session),
    reportOid:String(row.report_oid),reportSha256:String(row.report_sha256)};
  if(row.kind==="report"){
    const bytes=reviewObjectBytes(common.reportOid,65536);
    if(sha(bytes)!==common.reportSha256)return reject();
    return {...common,stdout:bytes.toString()};
  }
  const png=reviewObjectBytes(String(row.png_oid),8*1024*1024);
  if(png.length!==Number(row.size_bytes) || sha(png)!==row.png_sha256)return reject();
  return {...common,previewUrl:String(row.preview_url),mediaType:"image/png",pngOid:String(row.png_oid),
    pngSha256:String(row.png_sha256),sizeBytes:png.length,data:png.toString("base64")};
}

function* finish(bearer:string,body:Record<string,unknown>,fingerprint:string,observed?:Record<string,unknown>) {
  const b=yield* authorizeWorker(bearer,body);
  if(bindingDigest(b,body)!==fingerprint)return reject();
  const [saved]=yield* rows("SELECT * FROM sobol_control_worker_captures WHERE attempt=? AND invocation=? AND binding=?",
    b.attempt,b.invocation,fingerprint);
  if(!saved || saved.status==="failed")return reject();
  if(saved.status==="complete")return output(saved);
  const r=observed;
  if(!r || typeof r.workerId!=="string" || !/^[0-9a-f]{64}$/.test(r.workerId) || typeof r.imageId!=="string" ||
     !/^sha256:[0-9a-f]{64}$/.test(r.imageId) || r.sourceTree!==b.sourceTree || r.reportOid!==b.reportOid ||
     r.reportSha256!==sha(reviewObjectBytes(b.reportOid,65536)))return reject();
  if(b.kind==="screenshot" && (r.previewUrl!==b.preview.url || r.mediaType!=="image/png" || !oid(r.pngOid) ||
    typeof r.sizeBytes!=="number" || r.sizeBytes!==reviewObjectBytes(r.pngOid,8*1024*1024).length))return reject();
  const [row]=yield* rows(`UPDATE sobol_control_worker_captures SET status='complete',worker_id=?,image_id=?,report_sha256=?,
    png_oid=?,png_sha256=?,size_bytes=? WHERE attempt=? AND invocation=? AND binding=? AND status='pending' RETURNING *`,
    r.workerId,r.imageId,String(r.reportSha256),b.kind==="screenshot"?String(r.pngOid):null,
    b.kind==="screenshot"?String(r.pngSha256):null,b.kind==="screenshot"?Number(r.sizeBytes):null,b.attempt,b.invocation,fingerprint);
  return row?output(row):reject();
}

export const admitWorkerCapture=(sql:SqlClient.SqlClient,auth:string,body:Record<string,unknown>)=>Effect.gen(function*(){
  const bearer=auth.slice(7);
  const start=yield* sql.withTransaction(execute(sql,begin(bearer,body)));
  const observation=start.status==="complete"?undefined:yield* Effect.tryPromise(()=>
    workerIO({...start.binding,binding:start.fingerprint,recover:start.status==="pending"}));
  if(observation?.failed===true){
    yield* sql.withTransaction(sql.unsafe("UPDATE sobol_control_worker_captures SET status='failed' WHERE binding=? AND status='pending'",[start.fingerprint]));
    return denied;
  }
  return yield* sql.withTransaction(execute(sql,finish(bearer,body,start.fingerprint,observation)));
}).pipe(Effect.catchCause(()=>Effect.succeed(denied)));

/** Runs after the native engine has recorded both the terminal attempt and its run. */
export const retireCapturedWorker=(sql:SqlClient.SqlClient,thread:string)=>Effect.gen(function*() {
  const captures=yield* sql.unsafe<{generation:number}>("SELECT DISTINCT generation FROM sobol_control_worker_captures WHERE thread=?",[thread]);
  for(const capture of captures){
    const receipt=yield* Effect.tryPromise(()=>workerIO({retire:true,thread,generation:capture.generation}));
    if(receipt.retired!==true)throw Error("The terminal worker was not retired");
  }
});
