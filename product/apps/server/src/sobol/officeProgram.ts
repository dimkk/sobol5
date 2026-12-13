import { eligibleReturn, queueFirstReturn } from "./officeAutomaticRepair.ts";
import { feedbackMode } from "./officeFeedback.ts";
import {effectPermit} from "./officeEffectPermit.ts";
import {configureOfficeProfile} from "./officeProfile.ts";
import {validGoalDeadline} from "./officeGoalInput.ts";
import {retainedAdvisorDefinition} from "./officeAdvisorDefinition.ts";
import {bootstrapPermit} from "./officeBootstrapPermit.ts";
import {requestAcceptance,recordAcceptance} from "./officeAcceptance.ts";
import {checkAdvisorOperation} from "./officeAdvisorGrant.ts";
import {commitTransfer,type TransferProof} from "./officePortable.ts";
import {recordOfficeDecision} from "./officeAttention.ts";
import {authorizeResume,type ResumeAuthority} from "./officeKeeperRepair.ts";
import {type ActivationEvidence,activationReceipt,cancelOfficeActivations,enqueueOfficeActivation} from "./officeActivation.ts";
import { configureOfficeBranch, type ModelCatalog } from "./officeModels.ts";
import {delegateOffice} from "./officeDelegation.ts";
import {transferBudget} from "./officeBudget.ts";
import {editOffice,editOperations} from "./officeEdits.ts";
import {transferOfficeResult} from "./officeTransfer.ts";
import {publishNative} from "./officeNativeHistory.ts";
import {createHash,randomUUID} from "node:crypto";
import {parseSobolInput,parseSobolOutput,canonicalSobolIntent,sobolOperation,type SobolOperation,type SobolInput} from "@t3tools/contracts/sobol-office";
import {authorOfficeDraft,canonical,historicalOrgGraph,instanceId,orgProgram,type Graph,type OrgRow} from "./orgTime.ts";
import {identify,authorize,hash,rows,contains,keyOf,fail,OfficeFault,type OfficeCaller,type Actor,type Scope,type Program} from "./officeAuthority.ts";
import {createOfficePoint,forkOfficePoint} from "./officeBranches.ts";
import {officeRead,available,type ReadInput} from "./officeRead.ts";

const schemaVersion="sobol.office-mcp.v1";
type Expected={policyRevision:number;branchRevision:number;activationGeneration:number};
type Intent={scope?:Scope;requestId:string;expected:Partial<Expected>&{policyRevision:number};args:unknown};
export type Change={scope:Scope;rev:number;kind:string;id:string;key:string|null;digest:string|null;event:string;phase:"paused"|"preparing"|"ready"|"running"|"reconciling"|null;status?:"accepted"|"running"|"succeeded";relatedScope?:{branch:string;rev:number;generation:number;subject?:string|null}};
function classified(error:unknown):OfficeFault|null {
  if(error instanceof OfficeFault)return error;
  if(!(error instanceof Error))return null;
  switch(error.message) {
    case "insufficient live parent escrow":return new OfficeFault("INSUFFICIENT_BUDGET","Parent native escrow is unavailable.");
    case "child must belong to a subordinate instance":case "delegation action escalation":case "repair cannot delegate authority":return new OfficeFault("FORBIDDEN","Requested delegation exceeds native authority.");
    case "scope paused":case "nested scope paused":return new OfficeFault("PAUSED","The selected organizational scope is paused.");
    case "stale target revision":return new OfficeFault("STALE_REVISION","Branch revision changed.");
    case "cyclic hierarchy":case "missing parent":case "invalid new office draft":return new OfficeFault("INVALID_ARGUMENT","Invalid organization structure.");
    case "unsupported office definition":return new OfficeFault("UNSUPPORTED_CAPABILITY","Native evidence cannot be edited by an Office definition command.");
    case "bound model change requires a fresh execution lineage":return new OfficeFault("BINDING_STALE","Changing a bound model requires fresh execution lineage.");
    default:return null;
  }
}
function errorDetail(f:OfficeFault,current:Expected|null=null){
  return {code:f.code,detail:f.message,retryable:false,current,evidenceRef:null};
}
function* branchFor(s:Scope):Program<OrgRow>{
  const [r]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=?",s.branchId,s.organizationId);
  if(!r)fail("FORBIDDEN","Scope is unavailable.");
  return r;
}
function* bootstrap(creator:string,intent:Intent):Program<Change>{
  const args=intent.args as SobolInput<"organization.create">["args"];
  const refs=retainedAdvisorDefinition(args.advisorDefinitionRef);
  const org=randomUUID(),branch=randomUUID(),advisor=randomUUID(),base="control."+randomUUID();
  yield* orgProgram({op:"init",branch});
  yield* rows("INSERT INTO sobol_control_branches(branch,org,name,creator,advisor) VALUES(?,?,?,?,?)",branch,org,args.name,creator,advisor);
  const put=(expected:number,key:string,entity:unknown)=>orgProgram({op:"put",branch,expected,request:base+"."+key,entity});
  yield* put(0,"org",{key:org,kind:"organization",parent:null,text:JSON.stringify({officeV1:{title:args.name}})});
  yield* put(1,"advisor",{key:advisor,kind:"matryoshka",parent:org,refs,
    text:JSON.stringify({officeV1:{title:"Advisor",role:"advisor",definitionRef:args.advisorDefinitionRef}})});
  const pause=yield* orgProgram({op:"pause",branch,expected:2,request:base+".pause",root:null,scope:"subtree"});
  return {scope:{organizationId:org,branchId:branch,rootId:null,extent:"subtree"},rev:Number(pause.at),
    kind:"organization",id:org,key:org,digest:null,event:"entity.changed",phase:"paused"};
}
function* mutate(op:SobolOperation,intent:Intent,g:Graph,scope:Scope,actor:Actor,branch:OrgRow,catalog:ModelCatalog,evidence:ActivationEvidence):Program<Change>{
  if(op==="acceptance.request")return yield* requestAcceptance(g,scope,intent.args as SobolInput<"acceptance.request">["args"],actor);
  if(op==="acceptance.record")return yield* recordAcceptance(actor,g,scope,intent.args as SobolInput<"acceptance.record">["args"]);
  if(op==="branch.configure" && scope.rootId && actor.owner && evidence.ownerProfile)
    return yield* configureOfficeProfile(actor,branch,scope,g,intent.args as SobolInput<"branch.configure">["args"],catalog,evidence.profiles,evidence.automatic);
  if(op==="branch.configure")return yield* configureOfficeBranch(actor,branch,scope,g,intent.args as SobolInput<"branch.configure">["args"],catalog);
  if(op==="decision.record")return yield* recordOfficeDecision(g,scope,intent.args as SobolInput<"decision.record">["args"]);
  if(editOperations.has(op))return yield* editOffice(op,intent.args,g,scope,evidence);
  const root=keyOf(g,scope.rootId);
  if(op==="scope.pause"){
    yield* cancelOfficeActivations(g,scope);
    const pause=yield* orgProgram({op:"pause",branch:g.branch,root,scope:scope.extent,expected:g.at,request:"control."+randomUUID()});
    if(Number(pause.at)!==g.at)yield* rows("UPDATE sobol_control_branches SET generation=generation+1 WHERE branch=?",g.branch);
    return {scope,rev:Number(pause.at),kind:"scope",id:scope.rootId??g.branch,key:root,digest:null,event:"scope.paused",phase:"paused"};
  }
  if(op==="workOrder.create"){
    if(scope.extent==="self")fail("SCOPE_MISMATCH","Creating children requires subtree scope.");
    const args=intent.args as SobolInput<"workOrder.create">["args"];
    const referenced=(id:string,kind:string)=>{
      const key=keyOf(g,id)!;
      if(!contains(g,root,key)||g.nodes.get(key)?.kind!==kind)fail("FORBIDDEN","Referenced entity is unavailable.");
      return key;
    };
    const parentOrder=args.parentWorkOrderId?referenced(args.parentWorkOrderId,"order"):null;
    const assignee=args.assigneeId?referenced(args.assigneeId,"matryoshka"):null;
    const roots=[...g.nodes.values()].filter(entity=>entity.parent===null);
    const parent=assignee??parentOrder??root??(roots.length===1?roots[0]!.key:null);
    if (!parent) fail("SCOPE_MISMATCH","Choose an explicit parent within this scope.");
    const order=randomUUID(),criteria=randomUUID(),orderId=instanceId(g.namespace,order);
    let criteriaRef;
    if(args.criteria.kind==="draft"){
      if(new Set(args.criteria.draft.items.map(i=>i.id)).size!==args.criteria.draft.items.length)fail("INVALID_ARGUMENT","Duplicate criterion ID.");
      criteriaRef={id:instanceId(g.namespace,criteria),digest:"sha256:"+hash(args.criteria.draft),revision:1};
    }else{
      const prior=g.nodes.get(referenced(args.criteria.ref.id,"criteria"));
      const observed=prior?.text?.startsWith('{"officeV1":')?JSON.parse(prior.text).officeV1?.criteriaRef:null;
      if(!observed||observed.digest!==args.criteria.ref.digest||observed.revision!==args.criteria.ref.revision)
        fail("CRITERIA_CHANGED","Criteria reference has no matching retained version.");
      criteriaRef={...args.criteria.ref,id:observed.id};
    }
    const result=yield* authorOfficeDraft(g,{key:order,kind:"order",parent,links:[...(assignee?[{rel:"assigned",to:assignee}]:[]),...(parentOrder?[{rel:"parent-order",to:parentOrder}]:[])],refs:[],
      text:JSON.stringify({officeV1:{title:args.title,description:args.description,priority:args.priority,
        assigneeId:args.assigneeId,parentWorkOrderId:args.parentWorkOrderId,criteriaRef,
        ...(evidence.ownerGoalDeadlineMs===undefined?{}:{deadlineMs:evidence.ownerGoalDeadlineMs})}})});
    let rev=result.at;
    if(args.criteria.kind==="draft"){
      const next=yield* historicalOrgGraph(g.branch,rev);
      const saved=yield* authorOfficeDraft(next,{key:criteria,kind:"criteria",parent:order,links:[],refs:[],
        text:JSON.stringify({officeV1:{title:"Acceptance criteria",criteriaRef,draft:args.criteria.draft}})});
      rev=saved.at;
    }
    return {scope,rev,kind:"workOrder",id:orderId,key:order,digest:"sha256:"+result.digest,event:"workOrder.changed",phase:null};
  }
  return fail("UNSUPPORTED_CAPABILITY","No qualified handler for this operation.");
}
function validated(op:SobolOperation,payload:unknown){
  const result=parseSobolOutput(op,payload);
  if(Buffer.byteLength(JSON.stringify(result))>65536)fail("PAYLOAD_TOO_LARGE","Response exceeds transport byte budget.");
  return result;
}
export function* officeProgram(caller:OfficeCaller,op:SobolOperation,input:unknown,catalog:ModelCatalog=new Map(),verifiedRoots:ReadonlySet<string>=new Set(),prepared?:TransferProof|string,native?:string|ActivationEvidence,evidence:ActivationEvidence={}):Program<unknown>{
  const transferProof=typeof prepared==="string"?undefined:prepared;
  const workspaceRoot=typeof native==="string"?native:typeof prepared==="string"?prepared:undefined;
  if (native && typeof native==="object") evidence=native;
  const spec=sobolOperation(op);
  if(!spec)fail("INVALID_ARGUMENT","Unknown operation.");
  const parsed=parseSobolInput(op,input),intent=parsed as unknown as Intent,scope=intent.scope;
  // Acquire the SQLite writer before reading CAS or dedup state, including after retry.
  if(spec.kind==="mutation" || (scope && (yield* rows("SELECT 1 FROM sobol_control_pending WHERE branch=?",scope.branchId)).length))yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const [authority]=yield* rows("SELECT id,policy FROM sobol_control_authority WHERE singleton=1");
  if(!authority)throw new Error("Missing Sobol control authority");
  const policy=Number(authority.policy),actor=yield* identify(caller);
  if(scope)yield* publishNative(scope.branchId);
  const branch=scope?yield* branchFor(scope):null;
  const g=scope?yield* historicalOrgGraph(scope.branchId):null;
  let resume:ResumeAuthority|undefined;
  const permit=op==="organization.create"?yield* bootstrapPermit(actor,caller,parsed):null;
  const settlement=scope && branch && g && (op==="decision.record"||op==="operation.get") ?
    yield* effectPermit(actor,caller,branch,g,op,parsed,spec.neededPermission):null;
  if(scope&&branch&&g){
    if(op==="scope.resume")resume=yield* authorizeResume(actor,branch,scope,g);
    else if(!settlement)yield* authorize(actor,branch,scope,spec.neededPermission,g);
  }
  else if(op!=="organization.create"||(!permit&&!actor.owner))fail("FORBIDDEN","Installation owner is required.");
  if(evidence.ownerProfile && (!actor.owner || caller.channel!=="office" || op!=="branch.configure" || !scope?.rootId))fail("FORBIDDEN","Installation owner required.");
  if(evidence.automatic && !evidence.ownerProfile)fail("FORBIDDEN","Automatic routing requires an owner profile change.");
  const deadlineMs=evidence.ownerGoalDeadlineMs;
  if(deadlineMs!==undefined){
    if(!actor.owner || actor.principal!==branch?.creator || caller.channel!=="office" || op!=="workOrder.create")
      fail("FORBIDDEN","Only the installation owner may create a timed goal.");
    if(!validGoalDeadline(deadlineMs))fail("INVALID_ARGUMENT","Invalid goal deadline.");
  }
  if(actor.workOrder && scope && g)yield* checkAdvisorOperation(actor,g,scope,op,parsed);
  if(spec.kind==="query"){
    let out;
    try{out=yield* officeRead(actor,op,parsed as unknown as ReadInput,branch!,g!,policy,catalog,settlement?caller:undefined);}
    catch(e){if(!(e instanceof OfficeFault))throw e;out={schemaVersion,error:errorDetail(e),nextAction:null};}
    return validated(op,out);
  }
  const prefix=deadlineMs!==undefined?`owner.goal:${deadlineMs}:`:evidence.automatic?"owner.profile:automatic:":evidence.ownerProfile?"owner.profile:":"";
  const digest="sha256:"+createHash("sha256").update(prefix).update(canonicalSobolIntent(op,parsed)).digest("hex");
  const [prior]=permit?.operation
    ? yield* rows("SELECT receipt,digest FROM sobol_control_commits WHERE operation_id=?",String(permit.operation))
    : yield* rows("SELECT receipt,digest FROM sobol_control_commits WHERE principal=? AND request=?",actor.principal,intent.requestId);
  if(prior?.digest===digest)return validated(op,yield* activationReceipt(String(prior.receipt)));
  const operationId=randomUUID(),recordedAt=new Date().toISOString();
  const current=g&&branch?{policyRevision:policy,branchRevision:g.at,activationGeneration:Number(branch.generation)}:null;
  const audit={actorRef:actor.principal,channel:caller.channel,causationRequestId:intent.requestId,operation:op,
    expected:intent.expected,actual:current,recordedAt};
  const base={schemaVersion,operationId,requestId:intent.requestId,intentDigest:digest,nextAction:null,audit};
  const reject=(error:OfficeFault,seq=0)=>({...base,commitSeq:seq,branchRevision:current?.branchRevision??0,
    status:"rejected",error:errorDetail(error,current),resultRef:null,phase:null});
  if(prior)return validated(op,reject(new OfficeFault("IDEMPOTENCY_CONFLICT","Request ID already names another intent.")));
  let result:Change|null=null, fault:OfficeFault|null=null;
  yield* rows("SAVEPOINT office_transition");
  try {
    if(intent.expected.policyRevision!==policy)fail("POLICY_CHANGED","Policy revision changed.");
    if(current && intent.expected.branchRevision!==current.branchRevision)fail("STALE_REVISION","Branch revision changed.");
    if(current && intent.expected.activationGeneration!==current.activationGeneration)fail("GENERATION_CHANGED","Activation generation changed.");
    if(!available.has(op))fail("UNSUPPORTED_CAPABILITY","No qualified handler for this operation.");
    if(op==="workOrder.delegate")result=yield* delegateOffice(actor,g!,scope!,intent.args as SobolInput<"workOrder.delegate">["args"],policy);
    else if(op==="budget.allocate"||op==="budget.adjust")
      result=yield* transferBudget(actor,g!,scope!,intent.args as SobolInput<"budget.allocate">["args"]|SobolInput<"budget.adjust">["args"],policy);
    else if (op === "organization.create") result = yield* bootstrap(permit?String(permit.issuer):actor.principal,intent);
    else if (op === "result.transfer") result = yield* transferOfficeResult(actor,parsed as SobolInput<"result.transfer">,g!,verifiedRoots);
    else if (op === "checkpoint.create") result = yield* createOfficePoint(actor,parsed as SobolInput<"checkpoint.create">,branch!,g!,operationId,recordedAt,verifiedRoots);
    else if (op === "branch.fork") result = yield* forkOfficePoint(actor,parsed as SobolInput<"branch.fork">,branch!,g!,operationId,verifiedRoots);
    else if(op==="scope.resume")result=yield* enqueueOfficeActivation(g!,scope!,intent,actor,operationId,policy,{catalog,workspaceRoot,caller,...evidence,resume});
    else if (op==="state.export" || op==="state.restore") result=yield* commitTransfer(actor,op,parsed,branch!,g!,operationId,transferProof);
    else result = yield* mutate(op,intent,g!,scope!,actor,branch!,catalog,evidence);
  }catch(e){
    const known=classified(e);if(!known)throw e;
    yield* rows("ROLLBACK TO office_transition");fault=known;
  }
  yield* rows("RELEASE office_transition");
  const target=result?.scope??scope;
  if(!target)return validated(op,reject(fault!));
  const control=yield* branchFor(target);
  const rev=result?.rev??current!.branchRevision;
  const [commit]=yield* rows(`INSERT INTO sobol_control_commits
    (branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,?) RETURNING seq`,target.branchId,rev,Number(control.generation),policy,recordedAt,
    actor.principal,intent.requestId,operationId,digest,op,result?.key??(scope?.rootId&&g?keyOf(g,scope.rootId):null),result?.event??"operation.changed");
  const seq=Number(commit!.seq);
  if(result?.relatedScope) {
    const also=result.relatedScope;
    yield* rows("INSERT INTO sobol_control_commit_scopes(seq,branch,rev,generation,subject) VALUES(?,?,?,?,?)",seq,also.branch,also.rev,also.generation,also.subject??null);
    yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",also.branch);
  }
  const out=fault?reject(fault,seq):{...base,commitSeq:seq,branchRevision:rev,status:result!.status??"succeeded",error:null,phase:result!.phase,
    resultRef:{kind:result!.kind,id:result!.id,scope:target,commitSeq:seq,branchRevision:rev,digest:result!.digest}};
  const response=validated(op,out);
  yield* rows("UPDATE sobol_control_commits SET receipt=? WHERE seq=?",JSON.stringify(response),seq);
  if(settlement){
    const bound=yield* rows(`UPDATE sobol_control_bootstrap_permits SET operation=?
      WHERE request=? AND recipient=? AND digest=? AND operation IS NULL AND revoked=0 AND expires_at>unixepoch() RETURNING request`,
      operationId,settlement,actor.principal,digest);
    if(!bound.length)fail("FORBIDDEN","No current approval for this exact settlement.");
  }
  if(permit && !fault){
    const bound=yield* rows("UPDATE sobol_control_bootstrap_permits SET operation=? WHERE request=? AND operation IS NULL RETURNING request",
      operationId,intent.requestId);
    if(!bound.length)fail("IDEMPOTENCY_CONFLICT","Bootstrap approval already names another operation.");
  }
  yield* rows("DELETE FROM sobol_control_pending WHERE branch=?",target.branchId);
  if (op==="acceptance.record" && result && !fault && evidence.onCorrection) {
    const args=intent.args as SobolInput<"acceptance.record">["args"];
    if (eligibleReturn(feedbackMode(),actor.owner,caller.channel,target,args.verdict)) {
      yield* rows("SAVEPOINT signed_local_return");
      try {
        const queued=yield* queueFirstReturn(target,args.producerWorkOrderId,result.id,policy,
          (next,cmd)=>officeProgram(caller,next,cmd,catalog,verifiedRoots,undefined,workspaceRoot,evidence));
        if (queued) evidence.onCorrection(queued);
      } catch(error) {
        yield* rows("ROLLBACK TO signed_local_return");
        if (!classified(error)) throw error;
      }
      yield* rows("RELEASE signed_local_return");
    }
  }
  return response;
}
