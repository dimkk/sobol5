// An inactive receiver has no grants. Its new owner may countersign precisely
// one witnessed settlement for delivery through an authenticated MCP session.
// A namespaced UUID uses the existing immutable single-use approval journal.
// No row is inserted into the branch grants table.
import { canonicalSobolIntent, parseSobolInput, type SobolInput } from "@t3tools/contracts/sobol-office";
// @effect-diagnostics-next-line nodeBuiltinImport:off
import { createHash } from "node:crypto";
import { boundPermission, fail, hash, identify, rows, type Actor, type OfficeCaller, type Program } from "./officeAuthority.ts";
import { prepareExternalObservation } from "./officeEffectEvidence.ts";
import { hostFenceReason } from "./officeHostGuard.ts";
import { publishNative } from "./officeNativeHistory.ts";
import { historicalOrgGraph, instanceId, type Graph, type OrgRow } from "./orgTime.ts";

type Decision=SobolInput<"decision.record">;
const prefix="effect:";
const denied=():never=>fail("FORBIDDEN","No live owner approval for this witnessed settlement.");
const digest=(intent:Decision)=>"sha256:"+createHash("sha256").update(canonicalSobolIntent("decision.record",intent)).digest("hex");
function* recipient(session:string){
  const [row]=yield* rows(`SELECT 1 FROM auth_sessions WHERE session_id=? AND subject='mcp-client'
    AND revoked_at IS NULL AND julianday(expires_at)>julianday('now')
    AND EXISTS(SELECT 1 FROM json_each(scopes) WHERE value='orchestration:operate')`,session);
  if(!row)denied();
  return "session:"+hash(session);
}

// Require the locally registered Ed25519 observation. A portable review, a
// different signed outcome, a generic decision or an unverified ref cannot qualify.
function* checkWitness(g:Graph,intent:Decision,local:string){
  if(![...g.fences.values()].some(f=>f.root===null && f.scope==="subtree"))return denied();
  const {args,scope}=intent;
  const ref=args.evidenceRefs[0];
  if(scope.rootId!==null || scope.extent!=="subtree" || args.decision!=="approved" ||
      args.deferUntil!==null || !ref || args.evidenceRefs.length!==1)return denied();
  const knowledge=[...g.nodes.values()].find(e=>instanceId(g.namespace,e.key)===ref.id);
  const effect=knowledge?.parent?g.nodes.get(knowledge.parent):undefined;
  if(!knowledge || knowledge.kind!=="knowledge" || knowledge.state!=="verified" || !knowledge.key.startsWith("n.") ||
      "sha256:"+hash(knowledge)!==ref.digest || !effect || effect.kind!=="effect" || effect.state!=="reconcile")return denied();
  const request="sobol.effectEvidence:"+hash([g.namespace,effect.origin,"sha256:"+hash(effect)]);
  const [stored]=yield* rows("SELECT reply FROM sobol_org_receipts WHERE request=?",request);
  if(!stored)return denied();
  const record=JSON.parse(String(stored.reply));
  if(record.format!=="sobol.local-effect-evidence.v1" || record.namespace!==g.namespace ||
      record.branch!==g.branch || record.version!==hash(knowledge))return denied();
  const {body,signature}=record.verified;
  const registered=yield* prepareExternalObservation(g.branch,g.namespace,local,{body,signature});
  if(registered.request!==request || body.outcome!=="applied" ||
      registered.prior?.decisionRequestId!==args.decisionRequestId ||
      registered.prior.evidenceRef.id!==ref.id || registered.prior.evidenceRef.digest!==ref.digest)return denied();
}

export function* provisionEffectPermit(session:string,cmd:Record<string,unknown>):Program<unknown>{
  if(!["control.approveEffectDecision","control.revokeEffectDecision"].includes(String(cmd.op)) ||
      Object.keys(cmd).sort().join(",")!=="input,op,targetSessionId" ||
      typeof cmd.targetSessionId!=="string" || !cmd.targetSessionId || cmd.targetSessionId.length>192)return denied();
  const intent=parseSobolInput("decision.record",cmd.input);
  const {scope,expected}=intent;
  const key=prefix+intent.requestId, stamp=digest(intent), principal="session:"+hash(cmd.targetSessionId);
  yield* rows("UPDATE sobol_control_authority SET policy=policy WHERE singleton=1");
  const owner=yield* identify({channel:"office",sessionId:session});
  if(!owner.owner)return denied();
  const [prior]=yield* rows("SELECT * FROM sobol_control_bootstrap_permits WHERE request=?",key);
  if(prior && (prior.digest!==stamp || prior.recipient!==principal || prior.issuer!==owner.principal))
    fail("IDEMPOTENCY_CONFLICT","This request already has a different approved settlement.");
  if(cmd.op==="control.revokeEffectDecision"){
    if(!prior)return denied();
    yield* rows("UPDATE sobol_control_bootstrap_permits SET revoked=1 WHERE request=?",key);
  }else if(!prior){
    yield* recipient(cmd.targetSessionId);
    if((yield* hostFenceReason(scope.branchId))!=="restore-not-activated")return denied();
    const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=? AND org=? AND creator=?",
      scope.branchId,scope.organizationId,owner.principal);
    if(!branch)return denied();
    yield* publishNative(scope.branchId);
    const g=yield* historicalOrgGraph(scope.branchId);
    const [local]=yield* rows("SELECT id,policy FROM sobol_control_authority WHERE singleton=1");
    if(!local || local.policy!==expected.policyRevision || branch.generation!==expected.activationGeneration || g.at!==expected.branchRevision)
      fail("BINDING_STALE","The restored decision coordinates changed.");
    yield* checkWitness(g,intent,String(local.id));
    if((yield* rows("SELECT 1 FROM sobol_control_commits WHERE principal IN (?,?) AND request=?",principal,owner.principal,intent.requestId)).length)
      fail("IDEMPOTENCY_CONFLICT","This request has already executed.");
    yield* rows("INSERT INTO sobol_control_bootstrap_permits(request,digest,recipient,issuer,expires_at) VALUES(?,?,?,?,unixepoch()+600)",
      key,stamp,principal,owner.principal);
  }
  const [state]=yield* rows(`SELECT digest,recipient,revoked,operation,expires_at>unixepoch() AS live
    FROM sobol_control_bootstrap_permits WHERE request=?`,key);
  return {...state,request:intent.requestId};
}

export function* effectPermit(actor:Actor,caller:OfficeCaller,branch:OrgRow,g:Graph,
    op:"decision.record"|"operation.get",input:unknown,permission:string){
  if(actor.owner || caller.channel!=="mcp" || !("sessionId" in caller) ||
      (yield* hostFenceReason(g.branch))!=="restore-not-activated")return null;
  if(!actor.write || actor.workOrder || actor.finalizationThread || (yield* recipient(caller.sessionId))!==actor.principal)
    return denied();
  if(permission!==(op==="decision.record"?"sobol:decision:record":"sobol:read"))return denied();
  const decision=op==="decision.record"?parseSobolInput("decision.record",input):null;
  const lookup=op==="operation.get"?parseSobolInput("operation.get",input):null;
  const request=decision?.requestId ?? (lookup && "requestId" in lookup.args ? lookup.args.requestId : null);
  const scope=decision?.scope??lookup?.scope;
  if(!scope || scope.rootId!==null || scope.extent!=="subtree" || scope.organizationId!==branch.org ||
      scope.branchId!==g.branch || !request || (lookup && (lookup.readPoint.mode!=="live" || lookup.args.operationId!==undefined)))return denied();
  yield* boundPermission(actor,permission,scope,g);
  const key=prefix+request;
  const [row]=yield* rows(`SELECT p.digest,p.operation,c.operation AS kind,c.principal,c.request,c.branch,c.digest AS recorded,a.id AS authority
    FROM sobol_control_bootstrap_permits p JOIN sobol_control_authority a ON a.singleton=1
    LEFT JOIN sobol_control_commits c ON c.operation_id=p.operation
    WHERE p.request=? AND p.recipient=? AND p.issuer=? AND p.revoked=0 AND p.expires_at>unixepoch()`,key,actor.principal,String(branch.creator));
  if(!row)return denied();
  if(decision && digest(decision)!==row.digest)fail("IDEMPOTENCY_CONFLICT","Different intent from the approved decision.");
  if(row.operation){
    if(row.kind!=="decision.record" || row.principal!==actor.principal || row.request!==request ||
       row.branch!==g.branch || row.recorded!==row.digest)return denied();
  }else{
    if(!decision)return denied();
    yield* checkWitness(g,decision,String(row.authority));
  }
  return key;
}
