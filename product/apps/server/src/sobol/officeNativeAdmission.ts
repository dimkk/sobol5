import {advisorAfterSiblingChanges,unchangedNativeFences} from "./officeAdvisorGrant.ts";
import {officeRepairEvidence} from "./officeRepairEvidence.ts";
import {authorizeResume} from "./officeKeeperRepair.ts";
import {delegatedKeeperChild} from "./officeKeeperReview.ts";
import {designatedFinalizer,emptyNativeToolEscrow,reviewFinalizationPath} from "./officeReviewFinalizer.ts";
import { checkDelegatedOrder } from "./delegation.ts";
import { finishMeasuredInterruption, tokenCount } from "./officeInterruptedUsage.ts";
import { observeNativeOrder } from "./officeOrderHistory.ts";
import { assertOfficeHostCanRun } from "./officeHostAuthority.ts";
import { historicalOrgGraph, orgAdmissionProgram, officeFileKey, recordNativeOrderWorkspace } from "./orgTime.ts";
import { activationScope, type ActivationEvidence, assertReviewerCurrent, assertRepairCurrent, assertActivationAuthority, failPendingActivation, recordActivation } from "./officeActivation.ts";
import { authorize, fail, identify, OfficeFault, rows, type Actor, type Program } from "./officeAuthority.ts";
import { chargeOfficeAttempt } from "./officeBudget.ts";
import { nativeSelectionId } from "./nativeModelSelection.ts";
import { queuedAutomatic } from "./officeAutomatic.ts";
import type { SobolTurn } from "./intent.ts";

const tableInstalled = function*(): Program<boolean> {
  const [installed]=yield* rows("SELECT name FROM sqlite_schema WHERE type='table' AND name='sobol_control_native_orders'");
  return !!installed;
};

export function* admitOfficeNativeTurn(turn:SobolTurn,repairEvidence?:ActivationEvidence["repair"],reviewer?:ActivationEvidence["review"]):Program<boolean> {
  if (!(yield* tableInstalled())) return false;
  const [job]=yield* rows(`SELECT * FROM sobol_control_native_orders
    WHERE thread=? OR provider_thread=? OR (instance=? AND native_session=?) LIMIT 1`,
    turn.threadId,turn.providerThreadId,turn.providerInstanceId,turn.sessionID);
  if (!job) return false;
  const [a]=yield* rows("SELECT * FROM sobol_control_activations WHERE id=?",String(job.activation));
  if (!a || !/^[a-f0-9]{64}$/.test(turn.mcpFingerprint??"") || a.status!=="ready" || !job.prepared || job.attempt!==null || job.thread!==turn.threadId ||
      job.instance!==turn.providerInstanceId || job.model!==turn.model || job.message!==turn.nativeMessageId ||
      !turn.sessionID || !turn.mcpCredentialId || !turn.t3ProviderSessionId || !turn.catalogSelectionAvailable || !turn.physicalAdmissionSupported ||
      nativeSelectionId({instanceId:turn.providerInstanceId,model:turn.model!})!==job.model_id)
    fail("BINDING_STALE","This native turn has no current issued work-order grant.");
  const g=yield* historicalOrgGraph(String(a.branch));
  yield* assertRepairCurrent(g,job,repairEvidence);
  yield* assertReviewerCurrent(g,job,reviewer);
  const authority=yield* assertActivationAuthority(a,g);
  if(queuedAutomatic(g,job) && (!authority.actor.owner || authority.resume.marker))
    fail("MODEL_NOT_ALLOWED","The automatic choice has no active owner authority.");
  const member=yield* orgAdmissionProgram(String(job.order_id));
  if (!member.allowed || member.key!==job.order_key || (member.model && member.model!==job.model_id) ||
      Number(authority.branch.generation)!==Number(a.generation)+1)
    fail("BINDING_STALE","The authorized branch, model or activation generation changed.");
  if (!(yield* checkDelegatedOrder(g.branch,String(job.order_key),String(job.order_id))))
    fail("FORBIDDEN","The native delegation is no longer authorized.");
  if(authority.resume.marker && (job.repair_marker!==authority.resume.marker || job.model_id!==authority.resume.priorModel))
    fail("EVIDENCE_INVALID","The physical attempt differs from the keeper's authorized signed return.");
  // The issuer must still have authority for this precise model, including revocation.
  if (!authority.resume.marker && !(authority.actor.owner && authority.actor.principal===authority.branch.creator)) {
    const grants=yield* rows("SELECT root FROM sobol_control_grants WHERE principal=? AND branch=? AND epoch=? AND permission=?",
      authority.actor.principal,g.branch,authority.actor.epoch,"sobol:model:select:"+job.model_id);
    let key:string|null=String(job.order_key);
    const roots=new Set(grants.map(grant=>String(grant.root)));
    while(key!==null && !roots.has(key))key=g.nodes.get(key)?.parent??null;
    if(key===null&&!roots.has(""))fail("MODEL_NOT_ALLOWED","The model grant has expired.");
  }
  if ((yield* designatedFinalizer(String(job.order_id),job.prompt)) && !(yield* emptyNativeToolEscrow(String(job.order_id))))
    fail("FORBIDDEN","A review finalizer requires its own model escrow with no tool actions.");
  const bound=yield* rows(`UPDATE sobol_control_native_orders SET run=?,attempt=?,provider_thread=?,provider_session=?,native_session=?,credential_id=?,credential_digest=?,mcp_policy=?
    WHERE thread=? AND attempt IS NULL RETURNING thread`, turn.runId,turn.attemptId,turn.providerThreadId,turn.t3ProviderSessionId,
    turn.sessionID,turn.mcpCredentialId,turn.mcpFingerprint!,Number(a.policy),turn.threadId);
  if(!bound.length)fail("BINDING_STALE","The native work order was already admitted.");
  yield* recordNativeOrderWorkspace(yield* historicalOrgGraph(g.branch),String(job.order_key),String(job.workspace_key));
  yield* observeNativeOrder(turn.threadId,"running");
  const [pending]=yield* rows("SELECT 1 FROM sobol_control_native_orders WHERE activation=? AND attempt IS NULL LIMIT 1",String(a.id));
  if(!pending)yield* recordActivation(a,"running");
  return true;
}

// A standard T3 managed MCP credential is issued by its in-process registry.
// The registry ID, projected provider-session ID and strong engine session are
// independent identities. Only the final T3 writer records them together.
export function* nativeOfficeActor(thread:string,instance:string,credential:string,ownerProvision=false,pendingResume?:string):Program<Actor|undefined>{
  if(!(yield* tableInstalled()))return undefined;
  const [bound]=yield* rows(`SELECT j.thread,j.order_id,j.order_key,j.model_id,
    CASE WHEN json_valid(j.prompt) AND json_extract(j.prompt,'$.reviewInput.path')=? THEN j.prompt END AS finalizer_prompt,
    (b.generation=a.generation+2 AND a.root=j.order_key AND EXISTS (
        SELECT 1 FROM sobol_control_activations k JOIN sobol_control_native_orders repair ON repair.activation=k.id
        WHERE k.id=? AND k.branch=a.branch AND k.generation+1=b.generation AND k.extent='self'
          AND k.root=repair.order_key AND repair.repair_marker IS NOT NULL AND repair.previous_thread IS NOT NULL
          AND k.status IN ('ready','running') AND k.principal='native:'||j.thread
          AND json_extract(k.caller,'$.registryCredentialId')=j.credential_id)) AS keeper_continuation,
    CASE WHEN j.repair_marker IS NOT NULL AND j.previous_thread IS NOT NULL AND a.root=j.order_key
      AND a.extent='self' AND a.principal LIKE 'native:%' THEN j.order_key END AS repair_root,
    b.generation AS current_generation,a.id AS activation,a.generation,a.revision,a.branch,a.org,a.root,a.extent,a.caller,a.principal FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation AND a.status IN ('ready','running')
    JOIN sobol_control_branches b ON b.branch=a.branch AND b.generation>=a.generation+1
    JOIN sobol_control_authority k ON k.singleton=1 AND (?=1 OR k.policy=j.mcp_policy)
    JOIN orchestration_v2_projection_threads t ON t.thread_id=j.thread AND t.active_provider_thread_id=j.provider_thread
       AND t.deleted_at IS NULL AND t.archived_at IS NULL
    JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=t.thread_id AND r.status='running'
       AND json_extract(r.payload_json,'$.activeAttemptId')=j.attempt
    JOIN orchestration_v2_projection_run_attempts x ON x.attempt_id=j.attempt AND x.run_id=j.run AND x.thread_id=t.thread_id
       AND x.provider_thread_id=j.provider_thread AND x.status='running'
    JOIN orchestration_v2_projection_provider_threads p ON p.provider_thread_id=j.provider_thread AND p.thread_id=t.thread_id
       AND p.status='active' AND p.owner_node_id IS NULL AND p.provider_session_id=j.provider_session
       AND json_extract(p.payload_json,'$.providerInstanceId')=j.instance
       AND json_extract(p.payload_json,'$.nativeThreadRef.strength')='strong'
       AND json_extract(p.payload_json,'$.nativeThreadRef.nativeId')=j.native_session
    WHERE j.thread=? AND j.instance=? AND j.credential_id=?`,reviewFinalizationPath,pendingResume??null,ownerProvision?1:0,thread,instance,credential);
  if(!bound || !(yield* orgAdmissionProgram(String(bound.order_id))).allowed)return undefined;
  if (!(yield* checkDelegatedOrder(String(bound.branch),String(bound.order_key),String(bound.order_id))))return undefined;
  yield* assertOfficeHostCanRun(String(bound.branch));
  const actor:Actor={owner:false,write:true,principal:"native:"+String(bound.thread),epoch:Number(bound.generation)+1,workOrder:String(bound.order_id)};
  if(Number(bound.current_generation)===actor.epoch && !(yield* unchangedNativeFences(String(bound.branch),Number(bound.revision),
      bound.repair_root ? {activation:String(bound.activation),root:String(bound.repair_root)} : undefined)))return undefined;
  if(Number(bound.current_generation)!==actor.epoch && !bound.keeper_continuation){
    if(!(yield* advisorAfterSiblingChanges(actor)))return undefined;
  }else if(bound.keeper_continuation){
    // Allow only revalidation of the already queued repair that advanced this guardian's generation.
    if(!pendingResume)return undefined;
    const [target]=yield* rows("SELECT order_id FROM sobol_control_native_orders WHERE activation=?",pendingResume);
    const g=yield* historicalOrgGraph(String(bound.branch));
    const own={organizationId:String(bound.org),branchId:g.branch,rootId:String(bound.order_id),extent:"subtree" as const};
    if(!target || !(yield* delegatedKeeperChild(actor,g,own,String(target.order_id))))return undefined;
  }
  if(ownerProvision){
    // The owner may update this one still-live target after another policy
    // change. The original issuing authority must still cover this exact scope.
    const g=yield* historicalOrgGraph(String(bound.branch));
    const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=?",g.branch);
    const issuer=yield* identify(JSON.parse(String(bound.caller)),false,String(bound.activation));
    if(!branch||!issuer.write||issuer.principal!==bound.principal)return undefined;
    const authority=yield* authorizeResume(issuer,branch,activationScope(bound,g),g);
    if(authority.marker && authority.priorModel!==bound.model_id)return undefined;
    if(!issuer.owner)yield* authorize(issuer,branch,authority.marker?authority.grantScope:
      {...activationScope(bound,g),rootId:String(bound.order_id),extent:"self"},"sobol:model:select:"+String(bound.model_id),g);
  }
  const finalizing=yield* designatedFinalizer(String(bound.order_id),bound.finalizer_prompt);
  if(finalizing && !(yield* emptyNativeToolEscrow(String(bound.order_id))))return undefined;
  return {...actor,...(finalizing?{finalizationThread:String(bound.thread)}:{})};
}

// A physical model may receive the outcome of its own approved sibling repair once. The physical
// reservation writer consumes continuationID uniquely in the same transaction as that outbound POST.
export function* nativeOfficePhysicalActor(thread:string,instance:string,credential:string):Program<(Actor & {continuationID?:string})|undefined>{
  const current=yield* nativeOfficeActor(thread,instance,credential);
  if(!current && !(yield* tableInstalled()))return;
  const active=yield* rows(`SELECT a.id,a.org,a.branch,j.order_id,j.order_key,j.model_id,j.previous_thread,j.repair_marker
    FROM sobol_control_activations a JOIN sobol_control_branches b ON b.branch=a.branch
    JOIN sobol_control_native_orders j ON j.activation=a.id AND j.order_key=a.root
    JOIN sobol_control_native_orders issuer ON issuer.thread=? AND issuer.credential_id=?
    JOIN sobol_control_activations source ON source.id=issuer.activation AND source.branch=a.branch
      AND source.root=issuer.order_key AND source.generation+1=a.generation
    WHERE a.principal='native:'||issuer.thread AND a.extent='self'
      AND ((a.status='preparing' AND b.generation=a.generation) OR (a.status IN ('ready','running') AND b.generation=a.generation+1))
      AND json_extract(a.caller,'$.registryCredentialId')=issuer.credential_id AND j.previous_thread IS NOT NULL AND j.repair_marker IS NOT NULL`,thread,credential);
  if(!active.length)return current;
  if(active.length!==1)return;
  const target=active[0]!,operation=String(target.id);
  const issuer=current??(yield* nativeOfficeActor(thread,instance,credential,false,operation));
  if(!issuer?.workOrder || !(yield* emptyNativeToolEscrow(issuer.workOrder)))return;
  const graph=yield* historicalOrgGraph(String(target.branch));
  const [branch]=yield* rows("SELECT * FROM sobol_control_branches WHERE branch=?",graph.branch);
  const [prior]=yield* rows("SELECT 1 FROM sobol_control_native_orders WHERE thread=? AND order_id=? AND model_id=? AND settled=1 AND sealed_tree IS NOT NULL",
    String(target.previous_thread),String(target.order_id),String(target.model_id));
  if(!branch || !prior)return;
  const repair=yield* officeRepairEvidence(graph,String(target.order_key),String(target.previous_thread));
  if(!repair || repair.marker!==target.repair_marker)return;
  const own={organizationId:String(target.org),branchId:graph.branch,rootId:issuer.workOrder,extent:"subtree" as const};
  if(!(yield* delegatedKeeperChild(issuer,graph,own,String(target.order_id))))return;
  yield* authorize(issuer,branch,own,"sobol:control",graph);
  yield* authorize(issuer,branch,own,"sobol:model:select:"+String(target.model_id),graph);
  return {...issuer,continuationID:operation};
}

export function* nativeOwnerProvisioningActor(thread:string,instance:string,providerSession:string):Program<Actor|undefined>{
  if(!(yield* tableInstalled()))return undefined;
  const [job]=yield* rows("SELECT credential_id FROM sobol_control_native_orders WHERE thread=? AND instance=? AND provider_session=? AND credential_id IS NOT NULL",thread,instance,providerSession);
  return job ? yield* nativeOfficeActor(thread,instance,String(job.credential_id),true) : undefined;
}

export function* refreshNativeMcpPolicy(thread:string,instance:string,providerSession:string,recipient:Actor,newPolicy:number):Program<void>{
  if(recipient.principal!=="native:"+thread || !(yield* tableInstalled()))return;
  const live=yield* nativeOwnerProvisioningActor(thread,instance,providerSession);
  if(!live || live.workOrder!==recipient.workOrder || live.epoch!==recipient.epoch)fail("BINDING_STALE","The selected native grant target changed.");
  yield* rows("UPDATE sobol_control_native_orders SET mcp_policy=? WHERE thread=? AND instance=? AND provider_session=?",newPolicy,thread,instance,providerSession);
}

// Select only an unissued sibling of the just-settled turn. A paused or
// cancelled activation must never be revived by a late provider receipt.
export type NativeWake={operation:string;thread:string};
export function* nextNativeOrder(activation:string):Program<NativeWake|undefined>{
  const [next]=yield* rows(`SELECT j.thread FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation AND a.status='ready'
    WHERE j.activation=? AND j.settled=0 AND j.attempt IS NULL AND j.submitted=0
      AND NOT EXISTS(SELECT 1 FROM sobol_control_native_orders pending WHERE pending.activation=a.id
        AND pending.settled=0 AND (pending.attempt IS NOT NULL OR pending.submitted=1))
    ORDER BY j.thread LIMIT 1`,activation);
  return next ? {operation:activation,thread:String(next.thread)} : undefined;
}

export function* settleOfficeNativeUsage(thread:string):Program<NativeWake|undefined>{
  if(!(yield* tableInstalled()))return;
  const [owned]=yield* rows("SELECT activation,message,attempt FROM sobol_control_native_orders WHERE thread=? AND settled=0",thread);
  if(!owned)return;
  if(!owned.attempt){
    const [failure]=yield* rows(`SELECT r.status FROM orchestration_v2_projection_runs r WHERE r.thread_id=?
      AND json_extract(r.payload_json,'$.userMessageId')=? AND r.status IN ('failed','cancelled','interrupted','rolled_back') LIMIT 1`,thread,String(owned.message));
    const [a]=failure ? yield* rows("SELECT * FROM sobol_control_activations WHERE id=?",String(owned.activation)) : [];
    if(a)yield* failPendingActivation(a,"TEMPORARILY_UNAVAILABLE");
    return;
  }
  const [job]=yield* rows(`SELECT j.order_id,j.attempt,j.thread,r.status FROM sobol_control_native_orders j
    JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread AND r.status IN ('completed','failed','interrupted','cancelled')
    WHERE j.thread=? AND j.attempt IS NOT NULL AND j.settled=0`,thread);
  if(!job)return;
  if (job.status!=="completed" && (yield* finishMeasuredInterruption(thread,job.status==="failed"?"failed":"paused")))
    return yield* nextNativeOrder(String(owned.activation));
  const turns=yield* rows(`SELECT status,json_extract(payload_json,'$.turnTokenUsage') AS usage
    FROM orchestration_v2_projection_provider_turns WHERE run_attempt_id=? AND thread_id=?`,String(job.attempt),thread);
  // tokenUsage describes only the last context window/step. Billing must use
  // the driver's full native turn ledger, including tool-driven model steps.
  const state=job.status==="completed"?"completed":job.status==="failed"?"failed":"paused";
  let input=0,output=0;
  for(const turn of turns){
    const usage=typeof turn.usage==="string"?JSON.parse(turn.usage):null;
    const other=usage?.otherUsage;
    if(turn.status!=="completed" || usage?.usageStatus!=="complete" || usage.usageScope!=="main_agent" ||
       !tokenCount(usage.inputTokens) || !tokenCount(usage.outputTokens) ||
       (usage.localCommand!==undefined && typeof usage.localCommand!=="boolean") ||
       (other!==undefined && (!other || !tokenCount(other.inputTokens) || !tokenCount(other.outputTokens))) ||
       (usage.hasSubagents && !other)){
      yield* observeNativeOrder(thread,state);
      return;
    }
    if(!usage.localCommand){
      input+=usage.inputTokens;
      output+=usage.outputTokens;
    }
    input+=other?.inputTokens??0;
    output+=other?.outputTokens??0;
  }
  if(!turns.length){yield* observeNativeOrder(thread,state);return;}
  yield* rows("SAVEPOINT sobol_native_usage");
  try {
    const [hasGrants]=yield* rows("SELECT 1 FROM sqlite_schema WHERE name='sobol_control_native_grants'");
    const [physical]=hasGrants ? yield* rows("SELECT 1 FROM sobol_control_native_grants WHERE turn_attempt=?", String(job.attempt)) : [];
    if (physical) {
      const [totals]=yield* rows(`SELECT COUNT(*) AS attempts, COUNT(c.settlement) AS settled,
        SUM(json_extract(c.settlement,'$[0]')) AS input, SUM(json_extract(c.settlement,'$[1]')) AS output
        FROM sobol_control_native_physical p JOIN sobol_control_charges c ON c.attempt=p.attempt
        WHERE p.turn_attempt=?`,String(job.attempt));
      if (!totals || !totals.attempts || totals.settled!==totals.attempts ||
          totals.input!==input || totals.output!==output)
        fail("OUTCOME_UNKNOWN","Native usage does not reconcile with the physical wallet rows.");
    } else {
      yield* chargeOfficeAttempt(String(job.order_id),String(job.attempt),"settle",input,output);
    }
  }catch(error){
    if(!(error instanceof OfficeFault))throw error;
    yield* rows("ROLLBACK TO sobol_native_usage");
    yield* rows("RELEASE sobol_native_usage");
    // The provider is already terminal. Preserve its canonical runtime
    // evidence and the full reservation when observed usage cannot be settled.
    yield* rows("UPDATE sobol_control_native_orders SET usage_problem=? WHERE thread=?",error.code,thread);
    yield* observeNativeOrder(thread,state,input+output);
    return;
  }
  yield* rows("RELEASE sobol_native_usage");
  yield* observeNativeOrder(thread,state,input+output);
  yield* rows("UPDATE sobol_control_native_orders SET settled=1,usage_problem=NULL WHERE thread=? AND settled=0",thread);
  return yield* nextNativeOrder(String(owned.activation));
}

export function* terminalWorkspace(thread:string):Program<{branch:string;order:string;workspace:string;tree:string|null}|undefined>{
  if(!(yield* tableInstalled()))return undefined;
  const [job]=yield* rows("SELECT * FROM sobol_control_native_orders WHERE thread=? AND attempt IS NOT NULL AND sealed_tree IS NULL",thread);
  if(!job)return undefined;
  const [completed]=yield* rows(`SELECT j.order_key,j.workspace_key,j.tree_oid,a.branch FROM sobol_control_native_orders j
    JOIN sobol_control_activations a ON a.id=j.activation
    JOIN orchestration_v2_projection_runs r ON r.run_id=j.run AND r.thread_id=j.thread
    JOIN orchestration_v2_projection_run_attempts t ON t.run_id=j.run AND t.attempt_id=j.attempt AND t.thread_id=j.thread
    WHERE j.thread=? AND r.status IN ('completed','failed','interrupted','cancelled','rolled_back')
    AND t.status IN ('completed','failed','interrupted','cancelled')`,thread);
  return completed?{branch:String(completed.branch),order:String(completed.order_key),workspace:String(completed.workspace_key),
    tree:completed.tree_oid===null?null:String(completed.tree_oid)}:undefined;
}
export function* attachNativeWorkspace(thread:string,snapshot:{tree:string;results:{name:string;oid:string}[]}):Program<void>{
  const current=yield* terminalWorkspace(thread);
  if(!current)return;
  const g=yield* historicalOrgGraph(current.branch);
  yield* recordNativeOrderWorkspace(g,current.order,current.workspace,snapshot.tree,snapshot.results);
  for(const item of snapshot.results)yield* rows("INSERT INTO sobol_control_native_results(thread,artifact_key,path,oid) VALUES(?,?,?,?)",
    thread,officeFileKey(current.order,item.name,item.oid),item.name,item.oid);
  yield* rows("UPDATE sobol_control_native_orders SET sealed_tree=? WHERE thread=? AND sealed_tree IS NULL",snapshot.tree,thread);
}
