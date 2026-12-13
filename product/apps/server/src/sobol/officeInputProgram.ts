import { fundAdvisorExam, parseAdvisorExam } from "./officeAdvisorExam.ts";
import { goalInput } from "./officeGoalInput.ts";
import {parseOfficeInputFiles} from "./officeInputFiles.ts";
import {workerPreview} from "./officeWorkerPreview.ts";
import {reviewFinalizationPath} from "./officeReviewFinalizer.ts";
import { randomUUID } from "node:crypto";
import { historicalOrgGraph, instanceId, officeFileKey, recordNativeOrderWorkspace } from "./orgTime.ts";
import { authorize, contains, fail, hash, identify, keyOf, rows, type Program, type Scope } from "./officeAuthority.ts";
import { publishNative } from "./officeNativeHistory.ts";
import { assertOfficeHostCanRun } from "./officeHostAuthority.ts";
const record=(x:unknown):x is Record<string,unknown>=>typeof x==="object"&&x!==null&&!Array.isArray(x);
const exact=(x:unknown,keys:string[]):x is Record<string,unknown>=>record(x)&&Object.keys(x).length===keys.length&&keys.every(k=>Object.hasOwn(x,k));
const id=(x:unknown):x is string=>typeof x==="string"&&/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/.test(x);

export function parseStageInput(raw:unknown){
  if(!exact(raw,["op","requestId","scope","expected","workOrderId","files",...(record(raw)&&"advisorExam" in raw?["advisorExam"]:[]),...(record(raw)&&"declaredEffects" in raw?["declaredEffects"]:[]),...(record(raw)&&"reviewInputPath" in raw?["reviewInputPath"]:[]),...(record(raw)&&"purpose" in raw?["purpose"]:[]),...(record(raw)&&"workerPreview" in raw?["workerPreview"]:[])]) || raw.op!=="control.stageInput" ||
    typeof raw.requestId!=="string"||!/^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i.test(raw.requestId)||
    !id(raw.workOrderId)||!exact(raw.scope,["organizationId","branchId","rootId","extent"])||!id(raw.scope.branchId)||!id(raw.scope.organizationId)||
    !(raw.scope.rootId===null||id(raw.scope.rootId))||!["self","subtree"].includes(String(raw.scope.extent)) ||
    !exact(raw.expected,["branchRevision","policyRevision","activationGeneration"])||!Object.values(raw.expected).every(v=>Number.isSafeInteger(v)&&Number(v)>=0)||
    !Array.isArray(raw.files)||raw.files.length>256 || (!raw.files.length && (!Array.isArray(raw.declaredEffects)||!raw.declaredEffects.length)))fail("INVALID_ARGUMENT","Invalid scoped input import.");
  const {files,paths}=parseOfficeInputFiles(raw.files);
  const declarations=raw.declaredEffects??[];
  if(!Array.isArray(declarations)||declarations.length>256)fail("INVALID_ARGUMENT","Invalid external effect declarations.");
  const effects=declarations.map(item=>{
    if(!exact(item,["operationId","actionDigest"])||typeof item.operationId!=="string"||
       !/^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i.test(item.operationId)||
       typeof item.actionDigest!=="string"||!/^sha256:[a-f0-9]{64}$/.test(item.actionDigest))fail("INVALID_ARGUMENT","Invalid external effect declaration.");
    return {operationId:item.operationId,actionDigest:item.actionDigest};
  });
  if(new Set(effects.map(e=>e.operationId)).size!==effects.length || new Set(effects.map(e=>e.actionDigest)).size!==effects.length)
    fail("INVALID_ARGUMENT","Duplicate external effect declaration.");
  if(raw.reviewInputPath!==undefined && (typeof raw.reviewInputPath!=="string"||!paths.has(raw.reviewInputPath)))fail("INVALID_ARGUMENT","The review input must be a staged file.");
  const reviewInputPath=typeof raw.reviewInputPath==="string"?raw.reviewInputPath:(files.length===1?files[0]!.path:null);
  const purpose=raw.purpose;
  const advisorExam=purpose==="advisor-qualification"?parseAdvisorExam(raw.advisorExam):undefined;
  if(!advisorExam && "advisorExam" in raw)fail("INVALID_ARGUMENT","Unexpected advisor exam.");
  if(advisorExam && (reviewInputPath!=="goal.md" || files.length!==1 || files[0]!.executable || effects.length))
    fail("INVALID_ARGUMENT","An advisor exam requires one non-executable goal and no external effects.");
  if(!advisorExam && purpose!==undefined && purpose!=="review-finalization" && purpose!=="managed-work-plan")
    fail("INVALID_ARGUMENT","Unknown staged input purpose.");
  if(purpose==="managed-work-plan" && !reviewInputPath)
    fail("INVALID_ARGUMENT","Managed work plans require a designated immutable input.");
  if(purpose==="review-finalization" && (reviewInputPath!==reviewFinalizationPath ||
     files.length!==1 || files[0]!.executable || effects.length))
    fail("INVALID_ARGUMENT","Review finalization requires one designated non-executable tuple and no declared effects.");
  const preview=raw.workerPreview===undefined?undefined:workerPreview(raw.workerPreview,paths);
  if(preview && purpose!=="managed-work-plan")fail("INVALID_ARGUMENT","Worker previews require an enrolled producer.");
  const scope=raw.scope as Scope;
  const digest="sha256:"+hash([scope,raw.workOrderId,raw.expected,files.map(f=>[f.path,f.digest,f.executable]),effects,reviewInputPath,...(purpose?[purpose]:[]),...(preview?[preview]:[]),...(advisorExam?[advisorExam]:[])]);
  return {request:raw.requestId,scope,expected:raw.expected,orderId:raw.workOrderId,files,effects,reviewInputPath,purpose,preview,digest,advisorExam};
}
type Cmd=ReturnType<typeof parseStageInput>;
export function* inputPermission(session:string,cmd:Cmd){
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const actor=yield* identify({channel:"office",sessionId:session}),scope=cmd.scope;
  yield* publishNative(scope.branchId);
  const [branch]=yield* rows("SELECT b.*,a.policy FROM sobol_control_branches b CROSS JOIN sobol_control_authority a WHERE b.branch=? AND b.org=?",scope.branchId,scope.organizationId);
  if(!actor.owner||!branch||actor.principal!==branch.creator)fail("FORBIDDEN","The installation owner for this work order is required.");
  const g=yield* historicalOrgGraph(scope.branchId);
  yield* authorize(actor,branch,scope,"sobol:work:write",g);
  const order=keyOf(g,cmd.orderId)!;
  const selected=keyOf(g,scope.rootId);
  if(g.nodes.get(order)?.kind!=="order" || !(scope.extent==="self"?selected===order:contains(g,selected,order)))fail("SCOPE_MISMATCH","Input order is outside scope.");
  const [prior]=yield* rows("SELECT digest,response FROM sobol_control_input_imports WHERE request=?",cmd.request);
  if(prior && prior.digest!==cmd.digest)fail("IDEMPOTENCY_CONFLICT","Input request already has another digest.");
  if(!prior){
    if((yield* rows("SELECT 1 FROM sobol_control_commits WHERE principal=? AND request=?",actor.principal,cmd.request)).length)fail("IDEMPOTENCY_CONFLICT","Request already names another operation.");
    yield* assertOfficeHostCanRun(g.branch);
    if(cmd.expected.branchRevision!==g.at||cmd.expected.policyRevision!==branch.policy||cmd.expected.activationGeneration!==branch.generation)
      fail("STALE_REVISION","The target changed.");
    if(![...g.fences.values()].some(f=>f.scope==="self"?f.root===order:contains(g,f.root,order)))fail("BRANCH_NOT_PAUSED","Pause the work order before importing inputs.");
    if((yield* rows("SELECT 1 FROM sobol_control_native_orders WHERE order_id=? LIMIT 1",cmd.orderId)).length)fail("BINDING_STALE","Inputs cannot be replaced after issuing a work order.");
    if([...g.nodes.values()].some(e=>e.kind==="workspace" && e.parent===order))fail("INVALID_ARGUMENT","The work order already has a retained workspace.");
  }
  return {actor,g,order,branch,prior:prior?JSON.parse(String(prior.response)):null};
}

export function* commitStageInput(session:string,cmd:Cmd,snapshot:{tree:string;results:{name:string;oid:string}[]}):Program<unknown>{
  const {g,order,branch,actor,prior}=yield* inputPermission(session,cmd);
  if(prior)return prior;
  let base=g;
  if(cmd.advisorExam){
    const original=yield* goalInput(session,{requestId:cmd.request,scope:cmd.scope,expected:cmd.expected,
      workOrderId:cmd.orderId,advisorExam:cmd.advisorExam});
    if(parseStageInput(original).digest!==cmd.digest)fail("EVIDENCE_INVALID","Use the original retained advisor goal.");
    base=yield* fundAdvisorExam(g,order,cmd.request,cmd.advisorExam);
  }
  const files=snapshot.results.map((item,i)=>({...item,digest:cmd.files[i]!.digest,reviewInput:item.name===cmd.reviewInputPath}));
  const workspace=randomUUID(), rev=yield* recordNativeOrderWorkspace(base,order,workspace,snapshot.tree,files,true);
  const operation=randomUUID();
  const [entry]=yield* rows(`INSERT INTO sobol_control_commits(branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,?,?,?,?,?,?,?,'control.stageInput',?,'workOrder.changed') RETURNING seq`,g.branch,rev,Number(branch.generation),Number(branch.policy),new Date().toISOString(),actor.principal,cmd.request,operation,cmd.digest,order);
  for(const effect of cmd.effects)yield* rows("INSERT INTO sobol_control_declared_effects VALUES(?,?,?,?)",cmd.orderId,effect.operationId,effect.actionDigest,Number(entry!.seq));
  const result={...(cmd.advisorExam?{advisorExam:cmd.advisorExam}:{}),requestId:cmd.request,declaredEffects:cmd.effects,...(cmd.preview?{workerPreview:cmd.preview}:{}),...(cmd.purpose?{purpose:cmd.purpose}:{}),reviewInputPath:cmd.reviewInputPath,workOrderId:cmd.orderId,scope:cmd.scope,branchRevision:rev,activationGeneration:Number(branch.generation),
    policyRevision:Number(branch.policy),commitSeq:Number(entry!.seq),workspaceId:instanceId(g.namespace,workspace),tree:snapshot.tree,
    inputs:snapshot.results.map((item,i)=>({path:item.name,oid:item.oid,id:instanceId(g.namespace,officeFileKey(order,item.name,item.oid,true)),digest:cmd.files[i]!.digest}))};
  yield* rows("INSERT INTO sobol_control_input_imports VALUES(?,?,?)",cmd.request,cmd.digest,JSON.stringify(result));
  yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",g.branch);
  return result;
}
