import {assertOfficeHostCanRun} from "./officeHostAuthority.ts";
import {advisorGrant,inIssuedOrder,revokeAdvisorForks} from "./officeAdvisorGrant.ts";
import { refreshNativeMcpPolicy } from "./officeNativeAdmission.ts";
import {publishNative} from "./officeNativeHistory.ts";
import {randomUUID} from "node:crypto";
import {sobolOperations} from "@t3tools/contracts/sobol-office";
import {authorize,boundPermission,fail,hash,identify,keyOf,rows,type Program,type Scope,type OfficeCaller} from "./officeAuthority.ts";
import {historicalOrgGraph} from "./orgTime.ts";
import {isRecord} from "./intent.ts";

function exact(obj:unknown,keys:string[]):obj is Record<string,unknown>{
  return isRecord(obj) && Object.keys(obj).length===keys.length && keys.every(k=>Object.hasOwn(obj,k));
}
const id=(value:unknown):value is string=>typeof value==="string" && /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/.test(value);
const selectionPrefix="sobol:model:select:";
const selectionPermission=(p:string)=>/^sobol:model:select:t3\.[a-f0-9]{64}$/.test(p);
const known=new Set<string>(sobolOperations.filter(r=>r.operation!=="organization.create").map(r=>r.neededPermission));

// Native owner provisioning is deliberately outside the model tool catalog.
// The existing admin ingress authenticates its peer. The writer then checks
// both live native session records, the explicit scope and the current policy.
export function* provisionProgram(sessionId:string,cmd:unknown,registeredModels:ReadonlySet<string>=new Set()):Program<unknown>{
  if(!exact(cmd,["op","requestId","scope","expected","target","permissions"]) ||
     !["control.grant","control.revoke"].includes(String(cmd.op)) ||
     typeof cmd.requestId!=="string" || !/^[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/i.test(cmd.requestId)
     || !exact(cmd.expected,["policyRevision"]) || !Number.isSafeInteger(cmd.expected.policyRevision)
     || !exact(cmd.scope,["branchId","organizationId","rootId","extent"])
     || !id(cmd.scope.branchId)||!id(cmd.scope.organizationId)||(cmd.scope.rootId!==null&&!id(cmd.scope.rootId))
     || cmd.scope.extent!=="subtree" || !Array.isArray(cmd.permissions) || !cmd.permissions.length
     || cmd.permissions.length>36 || new Set(cmd.permissions).size!==cmd.permissions.length
     || !cmd.permissions.every(p=>typeof p==="string"&&(known.has(p)||selectionPermission(p))))fail("INVALID_ARGUMENT","Invalid explicit provision request.");
  const scope=cmd.scope as Scope, selector=cmd.target;
  let target:OfficeCaller;
  if(exact(selector,["sessionId"])&&id(selector.sessionId))target={channel:"mcp",sessionId:selector.sessionId};
  else if(exact(selector,["threadId","providerSessionId","providerInstanceId"])&&id(selector.threadId)&&id(selector.providerSessionId)&&id(selector.providerInstanceId))
    target={channel:"mcp",threadId:selector.threadId,providerSessionId:selector.providerSessionId,providerInstanceId:selector.providerInstanceId};
  else return fail("INVALID_ARGUMENT","Supply exactly one native binding or session selector.");
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const owner=yield* identify({channel:"office",sessionId});
  if(!owner.owner)fail("FORBIDDEN","Installation owner is required.");
  yield* publishNative(scope.branchId);
  if(cmd.op==="control.grant")yield* assertOfficeHostCanRun(scope.branchId);
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=? AND creator=?",scope.branchId,scope.organizationId,owner.principal);
  if(!branch)fail("FORBIDDEN","Scope is unavailable.");
  const g=yield* historicalOrgGraph(scope.branchId);
  yield* authorize(owner,branch,scope,"sobol:organization:manage",g);
  const intentDigest="sha256:"+hash(cmd);
  const [prior]=yield* rows("SELECT digest,receipt FROM sobol_control_commits WHERE principal=? AND request=?",owner.principal,cmd.requestId);
  if(prior){
    if(prior.digest!==intentDigest)fail("IDEMPOTENCY_CONFLICT","Request ID already names another intent.");
    const r=JSON.parse(String(prior.receipt));
    return {policyRevision:r.audit.actual.policyRevision,commitSeq:r.commitSeq,requestId:r.requestId,operationId:r.operationId};
  }
  const [a]=yield* rows("SELECT policy FROM sobol_control_authority WHERE singleton=1");
  if(!a||cmd.expected.policyRevision!==a.policy)fail("POLICY_CHANGED","Grant policy changed.");
  const recipient=yield* identify(target,true);
  if(recipient.owner)fail("FORBIDDEN","Installation owner scope cannot be delegated this way.");
  const root=keyOf(g,scope.rootId);
  const outsideOrder=!inIssuedOrder(recipient,g,root);
  if(cmd.op==="control.grant"&&!recipient.write&&cmd.permissions.some(p=>!p.endsWith(":read")))
    fail("FORBIDDEN","The native session is read-only.");
  for(const permission of cmd.permissions){
    if(outsideOrder && !(yield* advisorGrant(recipient,g,root,permission))){
      const previous=cmd.op==="control.revoke" && (yield* rows(`SELECT 1 FROM sobol_control_grants
        WHERE principal=? AND epoch=? AND branch=? AND root=? AND permission=?`,recipient.principal,recipient.epoch,
        scope.branchId,root??"",permission)).length>0;
      if(!previous)fail("FORBIDDEN","Grant exceeds the active order subtree and explicitly permitted advisor scope.");
    }
    if(cmd.op==="control.grant"){
      if(selectionPermission(permission)&&!registeredModels.has(permission.slice(selectionPrefix.length)))
        fail("MODEL_NOT_ALLOWED","The selected native model is unavailable in the current catalog.");
      yield* boundPermission(recipient,permission,scope,g);
    }
    const args=[recipient.principal,scope.branchId,root??"",permission,recipient.epoch] as const;
    if(cmd.op==="control.grant")
      yield* rows("INSERT INTO sobol_control_grants (principal,branch,root,permission,epoch) VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING",...args);
    else {
      yield* rows("DELETE FROM sobol_control_grants WHERE principal=? AND branch=? AND root=? AND permission=? AND epoch=?",...args);
      if(outsideOrder && permission==="sobol:branch:fork")yield* revokeAdvisorForks(recipient,g,root);
    }
  }
  const [after]=yield* rows("SELECT policy FROM sobol_control_authority WHERE singleton=1");
  const policyRevision=Number(after!.policy),operationId=randomUUID(),recordedAt=new Date().toISOString();
  if("providerSessionId" in target)yield* refreshNativeMcpPolicy(target.threadId,target.providerInstanceId,target.providerSessionId,recipient,policyRevision);
  const actual={branchRevision:g.at,policyRevision,activationGeneration:Number(branch.generation)};
  const [c]=yield* rows(`INSERT INTO sobol_control_commits
    (branch,rev,generation,policy,recorded,principal,request,operation_id,digest,operation,subject,event_type)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,'coverage.changed') RETURNING seq`,scope.branchId,g.at,actual.activationGeneration,policyRevision,recordedAt,
    owner.principal,cmd.requestId,operationId,intentDigest,String(cmd.op),root);
  const commitSeq=Number(c!.seq);
  const receipt={schemaVersion:"sobol.office-mcp.v1",operationId,requestId:cmd.requestId,intentDigest,status:"succeeded",commitSeq,
    branchRevision:g.at,resultRef:{kind:"scope",id:scope.rootId??scope.branchId,scope,commitSeq,branchRevision:g.at,digest:null},
    error:null,nextAction:null,phase:null,audit:{actorRef:owner.principal,channel:"maintenance",causationRequestId:cmd.requestId,
    operation:null,expected:cmd.expected,actual,recordedAt}};
  yield* rows("UPDATE sobol_control_commits SET receipt=? WHERE seq=?",JSON.stringify(receipt),commitSeq);
  return {policyRevision,commitSeq,requestId:cmd.requestId,operationId};
}
